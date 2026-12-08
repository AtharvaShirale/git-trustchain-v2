"""Create the first Banking checkpoint in an operator-controlled maintenance window."""

import argparse

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Open and migrate the configured Banking schema")
    if not parser.parse_args().apply:
        parser.error("Use --apply after taking a backup and stopping other Banking writers.")
    from backend.banking_store import BankingUnavailable, configured_journal
    from backend.durable_banking import DurableBanking
    from backend.main import runtime_assets

    try:
        assets = runtime_assets()
        bank = DurableBanking(configured_journal(), assets, progress=lambda message: print(message, flush=True))
    except BankingUnavailable as exc:
        parser.exit(1, f"{exc}\n")
    except OSError:
        parser.exit(1, "The approved Banking runtime assets could not be loaded.\n")
    try:
        print(f"Banking checkpoint verified at revision {bank.revision}.")
    finally:
        bank.dispose()


if __name__ == "__main__":
    main()
