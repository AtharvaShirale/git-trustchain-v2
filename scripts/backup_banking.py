"""Create a private PostgreSQL dump without putting the connection URL on the command line."""

import argparse
import os
from pathlib import Path
import re
import subprocess

import certifi
from psycopg.conninfo import conninfo_to_dict


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("destination", type=Path)
    cli.add_argument("--pg-dump", default="pg_dump")
    args = cli.parse_args()
    schema = os.environ.get("TRUSTCHAIN_DATABASE_SCHEMA", "trustchain_bank")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", schema) or args.destination.exists():
        cli.error("Use a valid schema and a new private backup path.")
    try:
        settings = conninfo_to_dict(os.environ["TRUSTCHAIN_DATABASE_URL"])
        env = dict(os.environ)
        for key, variable in {
            "host":"PGHOST","port":"PGPORT","user":"PGUSER","password":"PGPASSWORD",
            "dbname":"PGDATABASE","channel_binding":"PGCHANNELBINDING",
        }.items():
            if key in settings:
                env[variable] = settings[key]
        env.update(PGSSLMODE="verify-full", PGSSLROOTCERT=env.get("TRUSTCHAIN_DATABASE_CA_FILE") or certifi.where(),
                   PGCONNECT_TIMEOUT="8")
        result = subprocess.run([args.pg_dump, "--format=custom", "--no-owner", "--no-privileges",
                                 "--schema", schema, "--file", str(args.destination)],
                                env=env, capture_output=True)
        if result.returncode:
            raise RuntimeError
    except Exception:
        cli.exit(1, "Backup failed. Check the private direct database configuration and pg_dump version.\n")
    print("Private Banking backup created.")


if __name__ == "__main__":
    main()
