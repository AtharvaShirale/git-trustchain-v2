"""Versioned PostgreSQL journal. Each engine operation and its digest commit together."""
from contextlib import contextmanager
import logging
import hashlib
from itertools import islice
import os
import re
from uuid import uuid4
import certifi

_pool_logger = logging.getLogger("psycopg.pool")

class BankingUnavailable(RuntimeError):
    """The database has not proved a safe state for this operation."""

class RejectedOperation(ValueError):
    """An engine command failed validation before changing state."""

class PostgresJournal:
    def __init__(self, dsn, schema="trustchain_bank", *, root_certificate=None, migrate=True):
        from psycopg import sql
        from psycopg_pool import ConnectionPool

        if not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", schema):
            raise BankingUnavailable("Invalid Banking database schema.")
        self.network = sql.Identifier(schema, "network")
        self.events = sql.Identifier(schema, "events")
        self.owners = sql.Identifier(schema, "owners")
        self.receipts = sql.Identifier(schema, "receipts")
        self.checkpoints = sql.Identifier(schema, "engine_checkpoints")
        self.keys = sql.Identifier(schema, "payment_keys")
        self.archived = sql.Identifier(schema, "archived_transactions")
        self.schema = sql.Identifier(schema)
        self.schema_name = schema
        # Pool connection warnings can include network coordinates from the DSN.
        _pool_logger.setLevel(logging.ERROR)
        self.pool = ConnectionPool(
            dsn, kwargs={"sslmode": "verify-full", "sslrootcert": root_certificate or certifi.where(), "connect_timeout": 8,
                         "prepare_threshold": None},
            min_size=0, max_size=2, max_idle=30, timeout=20, reconnect_timeout=15, open=False,
        )
        self.pool.open()
        if not migrate:
            return
        try:
            self.migrate()
        except Exception:
            self.close()
            raise BankingUnavailable("Banking database setup is unavailable.") from None

    @contextmanager
    def connection(self, *, read_only=False):
        with self.pool.connection() as conn:
            with conn.transaction():
                if read_only:
                    conn.execute("SET TRANSACTION READ ONLY")
                conn.execute("SET LOCAL statement_timeout = '15s'; SET LOCAL lock_timeout = '5s'",
                             prepare=False)
                yield conn

    def probe(self):
        from psycopg import Error, sql

        with self.connection(read_only=True) as conn:
            if not conn.pgconn.ssl_in_use or conn.execute("SELECT 1").fetchone() != (1,):
                return "unavailable"
            try:
                with conn.transaction():
                    present = conn.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {} n JOIN {} c USING(generation) "
                                                  "WHERE n.singleton AND c.revision <= n.revision)")
                                           .format(self.network, self.checkpoints)).fetchone()[0]
            except Error:
                return "connected"
            return "checkpoint_present" if present else "connected"

    def require_runtime_role(self):
        """Reject administrative, ownership and schema-creation paths for hosted access."""
        with self.connection(read_only=True) as conn:
            restricted = conn.execute("""
                WITH reachable AS (
                    SELECT oid, rolname, rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls
                    FROM pg_roles WHERE rolname = current_user OR pg_has_role(oid, 'MEMBER')
                ), protected AS (
                    SELECT oid, nspowner FROM pg_namespace WHERE nspname = %s
                )
                SELECT EXISTS (SELECT 1 FROM protected WHERE has_schema_privilege(oid, 'USAGE'))
                    AND NOT EXISTS (SELECT 1 FROM protected WHERE has_schema_privilege(oid, 'CREATE'))
                    AND NOT EXISTS (
                        SELECT 1 FROM reachable
                        WHERE rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls
                           OR rolname IN ('neon_superuser', 'pg_read_all_data', 'pg_write_all_data',
                                          'pg_read_server_files', 'pg_write_server_files', 'pg_execute_server_program')
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM pg_database d JOIN reachable r ON r.oid = d.datdba
                        WHERE d.datname = current_database()
                    )
                    AND NOT EXISTS (SELECT 1 FROM protected p JOIN reachable r ON r.oid = p.nspowner)
                    AND NOT EXISTS (
                        SELECT 1 FROM protected p JOIN pg_class c ON c.relnamespace = p.oid
                        JOIN reachable r ON r.oid = c.relowner
                    )
            """, (self.schema_name,)).fetchone()
            if not conn.pgconn.ssl_in_use or restricted != (True,):
                raise BankingUnavailable("Hosted Banking requires a restricted database role.")

    def close(self):
        self.pool.close()

    def migrate(self):
        from psycopg import sql

        with self.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(880194221)")
            conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(self.schema))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                generation uuid NOT NULL UNIQUE, revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
                format integer NOT NULL CHECK (format = 1), fingerprint text NOT NULL
            )""").format(self.network))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                generation uuid NOT NULL REFERENCES {}(generation),
                revision integer NOT NULL CHECK (revision > 0), operation uuid NOT NULL UNIQUE,
                command jsonb NOT NULL CHECK (jsonb_typeof(command) = 'array'),
                digest text NOT NULL CHECK (length(digest) = 64),
                recorded_at timestamptz NOT NULL DEFAULT current_timestamp,
                PRIMARY KEY(generation, revision)
            )""").format(self.events, self.network))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                generation uuid NOT NULL REFERENCES {}(generation),
                account integer NOT NULL CHECK (account >= 0),
                name text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
                verifier text CHECK (verifier IS NULL OR length(verifier) = 64),
                PRIMARY KEY (generation, account)
            )""").format(self.owners, self.network))
            conn.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS finance jsonb").format(self.network))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                generation uuid NOT NULL REFERENCES {}(generation),
                payment_id integer NOT NULL CHECK (payment_id >= 0),
                receipt jsonb NOT NULL CHECK (jsonb_typeof(receipt) = 'object'),
                PRIMARY KEY (generation, payment_id)
            )""").format(self.receipts, self.network))
            conn.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS detail jsonb, ADD COLUMN IF NOT EXISTS votes bytea")
                         .format(self.receipts))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                generation uuid PRIMARY KEY REFERENCES {}(generation), revision integer NOT NULL,
                version integer NOT NULL, payload bytea NOT NULL, checksum text NOT NULL, digest text NOT NULL,
                legacy_through integer NOT NULL
            )""").format(self.checkpoints, self.network))
            conn.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS legacy_through integer NOT NULL DEFAULT 0")
                         .format(self.checkpoints))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                generation uuid NOT NULL REFERENCES {}(generation), key text NOT NULL, payment_id integer NOT NULL,
                sender integer NOT NULL, receiver integer NOT NULL, amount bigint NOT NULL,
                PRIMARY KEY (generation,key), UNIQUE (generation,payment_id)
            )""").format(self.keys, self.network))
            for party in ("sender", "receiver"):
                conn.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (generation, {}, payment_id DESC)")
                             .format(sql.Identifier(f"payment_keys_{party}_history"), self.keys, sql.Identifier(party)))
            conn.execute(sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                generation uuid NOT NULL REFERENCES {}(generation), side text NOT NULL, tx_id integer NOT NULL,
                row jsonb NOT NULL, PRIMARY KEY (generation, side, tx_id)
            )""").format(self.archived, self.network))

    def verifier(self, account):
        from psycopg import sql

        with self.connection() as conn:
            row = conn.execute(sql.SQL("SELECT o.verifier FROM {} o JOIN {} n USING(generation) "
                                       "WHERE n.singleton AND o.account=%s").format(self.owners, self.network),
                               (account,)).fetchone()
        return row[0] if row else None

    def load(self, fingerprint):
        from psycopg import sql

        with self.connection() as conn:
            conn.execute(sql.SQL("INSERT INTO {} (generation, format, fingerprint) VALUES (%s, 1, %s) "
                                 "ON CONFLICT (singleton) DO NOTHING").format(self.network), (uuid4(), fingerprint))
            generation, revision, version, saved = conn.execute(sql.SQL(
                "SELECT generation, revision, format, fingerprint FROM {} WHERE singleton FOR SHARE"
            ).format(self.network)).fetchone()
            if version != 1 or fingerprint != saved:
                raise BankingUnavailable("Saved Banking data requires the original engine and runtime assets.")
            conn.execute("SET LOCAL statement_timeout = '120s'")
            checkpoint = conn.execute(sql.SQL("SELECT revision,version,payload,checksum,digest FROM {} WHERE generation=%s")
                                      .format(self.checkpoints), (generation,), binary=True).fetchone()
            base = checkpoint[0] if checkpoint else 0
            rows = conn.execute(sql.SQL("SELECT revision, command, digest FROM {} WHERE generation=%s AND revision>%s ORDER BY revision")
                                .format(self.events), (generation, base)).fetchall()
        if len(rows) != revision - base or any(row[0] != i for i, row in enumerate(rows, base + 1)):
            raise BankingUnavailable("Saved Banking history is incomplete.")
        return str(generation), revision, [(command, digest) for _, command, digest in rows], checkpoint

    def save_checkpoint(self, generation, revision, version, payload, digest, keys, receipts, transactions):
        from psycopg import sql
        from psycopg.types.json import Jsonb

        checksum = hashlib.sha256(payload).hexdigest()
        with self.connection() as conn:
            # This transaction can transfer a large legacy archive and a binary checkpoint.
            # Leave the normal payment and connection deadlines in place elsewhere.
            conn.execute("SET LOCAL statement_timeout = '120s'")
            current = conn.execute(sql.SQL("SELECT revision FROM {} WHERE generation=%s FOR UPDATE").format(self.network),
                                   (generation,)).fetchone()
            if current != (revision,):
                raise BankingUnavailable("Another process advanced the protected network.")
            if keys:
                with conn.cursor() as cursor:
                    cursor.executemany(sql.SQL("INSERT INTO {} VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING")
                                       .format(self.keys), [(generation, *key) for key in keys])
            if receipts:
                with conn.cursor() as cursor:
                    cursor.executemany(sql.SQL("UPDATE {} SET detail=%s,votes=%s WHERE generation=%s AND payment_id=%s")
                                       .format(self.receipts), [(Jsonb(detail), votes, generation, pid) for pid, detail, votes in receipts])
                    if cursor.rowcount != len(receipts):
                        raise BankingUnavailable("A finalized Banking payment has no durable receipt.")
            for side, items in transactions.items():
                while batch := list(islice(items, 1500)):
                    fields = list(batch[0])
                    packed = [[item[field] for field in fields] for item in batch]
                    conn.execute(sql.SQL("""INSERT INTO {} (generation,side,tx_id,row)
                                 SELECT %s,%s,(entry->>0)::integer, restored.row
                                 FROM jsonb_array_elements(%s) AS batch(entry)
                                 CROSS JOIN LATERAL (
                                     SELECT jsonb_object_agg(field, entry -> (position::int - 1)) AS row
                                     FROM unnest(%s::text[]) WITH ORDINALITY AS spec(field,position)
                                 ) AS restored
                                 ON CONFLICT DO NOTHING""").format(self.archived),
                                 (generation, side, Jsonb(packed), fields))
            prior = conn.execute(sql.SQL("SELECT revision,legacy_through FROM {} WHERE generation=%s")
                                 .format(self.checkpoints), (generation,)).fetchone()
            if prior:
                previous_revision, legacy_through = prior
                conn.execute(sql.SQL("DELETE FROM {} WHERE generation=%s AND revision>%s AND revision<=%s")
                             .format(self.events), (generation, legacy_through, previous_revision))
            else:
                legacy_through = revision
            conn.execute(sql.SQL("""INSERT INTO {} (generation,revision,version,payload,checksum,digest,legacy_through)
                         VALUES (%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (generation) DO UPDATE SET revision=EXCLUDED.revision, version=EXCLUDED.version,
                         payload=EXCLUDED.payload, checksum=EXCLUDED.checksum, digest=EXCLUDED.digest""")
                         .format(self.checkpoints), (generation, revision, version, payload, checksum, digest, legacy_through))

    def payment_key(self, generation, key):
        from psycopg import sql

        with self.connection() as conn:
            return conn.execute(sql.SQL("SELECT payment_id,sender,receiver,amount FROM {} WHERE generation=%s AND key=%s")
                                .format(self.keys), (generation, key)).fetchone()

    def receipt(self, generation, payment_id, field):
        from psycopg import sql

        with self.connection() as conn:
            row = conn.execute(sql.SQL("SELECT {} FROM {} WHERE generation=%s AND payment_id=%s")
                               .format(sql.Identifier(field), self.receipts), (generation, payment_id)).fetchone()
        return row[0] if row else None

    def account_history(self, generation, account, before, limit):
        from psycopg import sql

        with self.connection() as conn:
            return conn.execute(sql.SQL("""SELECT r.receipt FROM {} k JOIN {} r USING(generation,payment_id)
                                WHERE k.generation=%s AND (k.sender=%s OR k.receiver=%s)
                                AND k.payment_id<%s ORDER BY k.payment_id DESC LIMIT %s""")
                                .format(self.keys, self.receipts), (generation, account, account, before, limit)).fetchall()

    def transactions(self, generation, side, status, search, offset, limit, *, tx_id=None):
        from psycopg import sql

        with self.connection() as conn:
            where = sql.SQL(" FROM {} WHERE generation=%s AND side=%s").format(self.archived)
            args = (generation, side)
            if tx_id is not None:
                match = conn.execute(sql.SQL("SELECT row") + where + sql.SQL(" AND tx_id=%s"), (*args, tx_id)).fetchone()
                return match[0] if match else None
            if status != 'all':
                where += sql.SQL(" AND row->>'status'=%s")
                args += (status,)
            if search:
                where += sql.SQL(" AND (strpos(tx_id::text,%s)>0 OR strpos(lpad(row->>'sender',3,'0'),%s)>0"
                                 " OR strpos(lpad(row->>'receiver',3,'0'),%s)>0)")
                args += (search, search, search)
            count = conn.execute(sql.SQL("SELECT count(*)") + where, args).fetchone()[0]
            items = conn.execute(sql.SQL("SELECT row") + where + sql.SQL(" ORDER BY tx_id DESC OFFSET %s LIMIT %s"),
                                 (*args, offset, limit)).fetchall() if limit else []
        return count, [row for row, in items]

    def current(self, generation, revision):
        from psycopg import sql

        with self.connection() as conn:
            row = conn.execute(sql.SQL("SELECT revision FROM {} WHERE generation=%s").format(self.network),
                               (generation,)).fetchone()
        return row == (revision,)

    def commit(self, generation, revision, command, advance):
        from psycopg import sql
        from psycopg.types.json import Jsonb

        operation = uuid4()
        try:
            with self.connection() as conn:
                row = conn.execute(sql.SQL("SELECT revision FROM {} WHERE generation=%s FOR UPDATE").format(self.network),
                                   (generation,)).fetchone()
                if row != (revision,):
                    raise BankingUnavailable("Another process advanced the protected network.")
                result, digest, observed, finance = advance()
                conn.execute(sql.SQL("INSERT INTO {} (generation,revision,operation,command,digest) VALUES (%s,%s,%s,%s,%s)")
                             .format(self.events), (generation, revision + 1, operation, Jsonb([*command, observed]), digest))
                if command[0] == "payment_v2":
                    _, key, sender, receiver, amount, payment_id = command
                    if payment_id != result:
                        raise BankingUnavailable("The allocated payment identity changed.")
                    conn.execute(sql.SQL("INSERT INTO {} VALUES (%s,%s,%s,%s,%s,%s)").format(self.keys),
                                 (generation, key, result, sender, receiver, amount))
                if command[0] == "owner":
                    _, account, profile = command
                    conn.execute(sql.SQL("INSERT INTO {} (generation,account,name,verifier) VALUES (%s,%s,%s,%s) "
                                         "ON CONFLICT (generation,account) DO UPDATE SET verifier=EXCLUDED.verifier")
                                 .format(self.owners), (generation, account, profile["name"], profile["verifier"]))
                if finance is None:
                    conn.execute(sql.SQL("UPDATE {} SET revision=%s WHERE generation=%s").format(self.network),
                                 (revision + 1, generation))
                else:
                    conn.execute(sql.SQL("UPDATE {} SET revision=%s, finance=%s WHERE generation=%s").format(self.network),
                                 (revision + 1, Jsonb(finance), generation))
                for receipt in (observed or {}).get("receipts", ()):
                    conn.execute(sql.SQL("INSERT INTO {} (generation,payment_id,receipt) VALUES (%s,%s,%s)")
                                 .format(self.receipts), (generation, receipt["id"], Jsonb(receipt)))
            return result
        except (BankingUnavailable, RejectedOperation):
            raise
        except Exception:
            try:
                with self.connection() as conn:
                    confirmed = conn.execute(sql.SQL("SELECT digest FROM {} WHERE operation=%s").format(self.events),
                                             (operation,)).fetchone()
                if confirmed is not None and confirmed == (digest,):
                    return result
            except Exception:
                pass
            raise BankingUnavailable("The Banking write could not be confirmed. Reopen the saved network.") from None


def configured_journal(*, migrate=True):
    dsn = os.environ.get("TRUSTCHAIN_DATABASE_URL", "").strip()
    if not dsn:
        raise BankingUnavailable("The protected Banking database is not configured.")
    return PostgresJournal(dsn, os.environ.get("TRUSTCHAIN_DATABASE_SCHEMA", "trustchain_bank"),
                           root_certificate=os.environ.get("TRUSTCHAIN_DATABASE_CA_FILE"), migrate=migrate)


def configured_hosted_journal():
    journal = configured_journal(migrate=False)
    try:
        journal.require_runtime_role()
    except Exception:
        journal.close()
        raise
    return journal
