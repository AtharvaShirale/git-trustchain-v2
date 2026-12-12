"""Run or resume the post-warmup Version 4 research batch (phase='research')."""
from __future__ import annotations

import argparse
import json
import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
import numpy as np

from core.engine import BankState
from core.retraining import training_inputs
from warmup import generated_payment


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1_000_000, help="Number of research rounds after warm-up")
    parser.add_argument("--account-seven-percent", type=float, default=5.0)
    parser.add_argument("--seed", type=int, default=20260206)
    parser.add_argument("--database", help="Defaults to EDI_DATABASE or data/experiment.sqlite3")
    parser.add_argument("--progress-every", type=int, default=1000)
    args = parser.parse_args()

    if args.rounds <= 0 or not 0 <= args.account_seven_percent <= 100 or args.seed < 0:
        parser.error("Provide positive --rounds, nonnegative --seed, and --account-seven-percent between 0 and 100.")
    if args.progress_every <= 0:
        parser.error("--progress-every must be positive.")

    bank = BankState(database=args.database)
    try:
        bank.initialize()
        bank.db.execute("BEGIN IMMEDIATE")
        try:
            bank._sync()
            if bank.at < 10_000:
                raise ValueError("Complete the 10,000-round warm-up before starting the research phase.")
            prior = bank.db.execute("SELECT value FROM settings WHERE key='research'").fetchone()
            if prior:
                meta = json.loads(prior[0])
                if (
                    meta["seed"] != args.seed
                    or meta["percent"] != args.account_seven_percent
                    or meta["rounds"] != args.rounds
                ):
                    raise ValueError("The saved research run uses different settings.")
                start_round = int(meta["start_round"])
            else:
                start_round = bank.at
                meta = {
                    "seed": args.seed,
                    "percent": args.account_seven_percent,
                    "rounds": args.rounds,
                    "start_round": start_round,
                }
                training_inputs()
                bank.db.execute("INSERT INTO settings VALUES('research', ?)", (json.dumps(meta, sort_keys=True),))
            bank.db.commit()
        except BaseException:
            bank.db.rollback()
            raise

        target_end = start_round + args.rounds
        if bank.at >= target_end:
            print("The research run already completed for these settings.")
            return

        target_rounds = np.zeros(args.rounds, dtype=bool)
        rng = np.random.default_rng(args.seed)
        target_rounds[rng.choice(args.rounds, round(args.rounds * args.account_seven_percent / 100), replace=False)] = True

        for round_idx in range(bank.at, target_end):
            local_index = round_idx - start_round
            sender, receiver, amount, seed, valid = generated_payment(
                local_index, target_rounds, args.seed, bank.bank_cfg
            )
            bank.run_transaction(
                sender,
                receiver,
                amount,
                seed,
                proposal_valid=valid,
                phase="research",
                expected_round=round_idx + 1,
                details=False,
            )
            completed = bank.at - start_round
            if completed % args.progress_every == 0 or bank.at == target_end:
                print(f"{completed}/{args.rounds} (global round {bank.at})", flush=True)

        outcomes = bank.db.execute(
            """SELECT json_extract(summary,'$.traditional.outcome_label'),
                      json_extract(summary,'$.trustchain.outcome_label'),
                      COUNT(*)
               FROM rounds WHERE phase='research' GROUP BY 1, 2"""
        ).fetchall()
        models_count = bank.db.execute("SELECT COUNT(*) FROM models").fetchone()[0]
        print(
            json.dumps(
                {
                    "phase": "research",
                    "start_round": start_round,
                    "end_round": bank.at,
                    "rounds_completed": bank.at - start_round,
                    "seed": args.seed,
                    "models_count": models_count,
                    "outcomes": outcomes,
                }
            )
        )
    finally:
        bank.close()


if __name__ == "__main__":
    main()
