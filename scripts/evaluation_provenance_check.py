"""Check the historical split's identity boundaries without reading outcome columns."""
import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd


def inspect_split(train_path, withheld_path, public_path):
    train = pd.read_csv(train_path, usecols=["validator_id"])["validator_id"]
    withheld = pd.read_csv(withheld_path, usecols=["validator_id"])["validator_id"]
    public = set(pd.read_csv(public_path, usecols=["validator_id"])["validator_id"])
    trained, held = set(train), set(withheld)
    return {
        "training_id_count": len(trained), "historical_withheld_id_count": len(held),
        "training_duplicates": int(len(train) - len(trained)),
        "historical_withheld_duplicates": int(len(withheld) - len(held)),
        "overlap_count": len(trained & held), "known_outside_historical_split": len(public - trained - held),
        "training_id_digest": digest(trained), "historical_withheld_id_digest": digest(held),
        "outcome_columns_read": 0,
    }


def digest(ids):
    membership = "\n".join(str(i) for i in sorted(ids)).encode("ascii")
    return hashlib.sha256(membership).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training_membership", type=Path)
    parser.add_argument("historical_membership", type=Path)
    parser.add_argument("operational_population", type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect_split(args.training_membership, args.historical_membership, args.operational_population)))
