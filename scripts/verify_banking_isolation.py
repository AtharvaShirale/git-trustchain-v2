"""Compare a restored Banking schema and verify that its old login is denied."""

import argparse
import os
import re

import certifi
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from backend.banking_store import PostgresJournal


TABLES = ("network", "events", "owners", "receipts", "engine_checkpoints", "payment_keys", "archived_transactions")


class IsolationCheckFailed(RuntimeError):
    pass


def identity(variable):
    parsed = conninfo_to_dict(os.environ[variable])
    host = parsed["host"]
    if not re.fullmatch(r"ep-[a-z0-9-]+\.[a-z0-9.-]+\.neon\.tech", host):
        raise IsolationCheckFailed("Use an explicit Neon compute hostname.")
    endpoint, domain = host.split(".", 1)
    direct = endpoint.removesuffix("-pooler") + "." + domain
    return {"host": direct, "port": parsed.get("port", "5432"), "dbname": parsed["dbname"],
            "user": parsed["user"], "password": parsed["password"]}


def connect(settings):
    return psycopg.connect(make_conninfo(**settings), sslmode="verify-full", sslrootcert=certifi.where(),
                           connect_timeout=8, channel_binding="require")


def snapshot(settings, schema, *, denied_role=None):
    with connect(settings) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        if not conn.pgconn.ssl_in_use:
            raise IsolationCheckFailed("The required TLS verification is unavailable.")
        if denied_role is not None and conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (denied_role,)).fetchone():
            raise IsolationCheckFailed("The destination still contains the exposed role name.")
        query = sql.SQL("""
            SELECT count(*), encode(sha256(convert_to(coalesce(string_agg(h, '' ORDER BY h), ''), 'UTF8')), 'hex')
            FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text, 'UTF8')), 'hex') AS h FROM {} t) row_hashes
        """)
        return {name: conn.execute(query.format(sql.Identifier(schema, name))).fetchone() for name in TABLES}


def require_login_rejected(settings):
    try:
        with connect(settings):
            pass
    except psycopg.OperationalError as exc:
        reason = str(exc).lower()
        if getattr(exc, "sqlstate", None) in {"28P01", "28000"} or "password authentication failed" in reason:
            return
        if "role" in reason and "does not exist" in reason:
            return
        raise IsolationCheckFailed("Authentication denial could not be distinguished from a network or TLS failure.") from None
    raise IsolationCheckFailed("The exposed login still authenticates on the destination.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", default="trustchain_bank")
    args = parser.parse_args()
    schema = args.schema
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", schema):
        parser.error("Invalid Banking schema name.")
    try:
        source = identity("TRUSTCHAIN_ISOLATION_SOURCE_URL")
        admin = identity("TRUSTCHAIN_ISOLATION_TARGET_ADMIN_URL")
        runtime = identity("TRUSTCHAIN_ISOLATION_RUNTIME_URL")
        if source["host"] == admin["host"] or any(admin[key] != runtime[key] for key in ("host", "port", "dbname")):
            raise IsolationCheckFailed("Use an isolated destination and matching destination admin and runtime endpoints.")
        if len({source["user"], admin["user"], runtime["user"]}) != 3:
            raise IsolationCheckFailed("Use distinct source, destination administrator and runtime login names.")
        if snapshot(source, schema) != snapshot(admin, schema, denied_role=source["user"]):
            raise IsolationCheckFailed("Protected table contents differ between the source and destination.")
        old_login = {**admin, "user": source["user"], "password": source["password"]}
        require_login_rejected(old_login)
        endpoint, domain = admin["host"].split(".", 1)
        pooled_host = endpoint + "-pooler." + domain
        require_login_rejected({**old_login, "host": pooled_host})
        journal = PostgresJournal(make_conninfo(**{**runtime, "host": pooled_host}), schema, migrate=False)
        try:
            journal.require_runtime_role()
            if journal.probe() != "checkpoint_present":
                raise IsolationCheckFailed("The restricted runtime cannot read the restored checkpoint.")
        finally:
            journal.close()
    except IsolationCheckFailed as exc:
        parser.exit(1, f"Isolation verification stopped: {exc}\n")
    except Exception as exc:
        parser.exit(1, f"Isolation verification could not finish ({type(exc).__name__}).\n")
    print("Seven Banking tables match. The exposed login was denied at both destination endpoints.")
    print("The restricted runtime can read the restored checkpoint over verified TLS.")


if __name__ == "__main__":
    main()
