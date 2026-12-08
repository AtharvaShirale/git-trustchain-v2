"""Replay affected baseline sides with the original consensus shortcut."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.bank import ExogenousDemandGenerator
from trustchain.config import PathConfig, V2Config
from trustchain.experiments.metrics import compute_run_metrics
from trustchain.simulation import SlotSimulatorV2, slot_engine
from trustchain.validators import load_world_registry


COUNTERS = (
    "total_attempts", "total_committed", "total_rejected", "total_expired",
    "m7_wrongly_accepted_invalid", "m7_wrongly_rejected_valid",
)


def replay(job: tuple[str, str, int, int]) -> dict:
    policy, variant, seed, n_requests = job
    config = V2Config()
    registry = load_world_registry(config=config)
    requests = ExogenousDemandGenerator(seed=seed, sim_config=config).generate_requests(n_requests)
    mode = "stake_only" if policy == "traditional" else "no_ml"
    simulator = SlotSimulatorV2(
        registry, registry.to_public(), requests, policy=policy, seed=seed, scorer_mode=mode, config=config,
    )
    original = slot_engine.evaluate_block_consensus
    masked = 0
    shortcut_attempts = 0

    def legacy(*args, **kwargs):
        nonlocal masked, shortcut_attempts
        result = original(*args, **kwargs)
        if 3 * result.on_time_stake_int >= 2 * result.total_active_stake_int:
            return result
        shortcut_attempts += len(result.tx_results)
        masked += sum(tx.outcome == 0 for tx in result.tx_results)
        decisions = [
            replace(
                tx, outcome=-1, decision_ms=kwargs["deadline_ms"],
                yes_stake_int=0, no_stake_int=0, yes_share=0.0, no_share=0.0,
                deciding_validator_id=None, timeline=None,
            )
            for tx in result.tx_results
        ]
        return replace(result, tx_results=decisions)

    slot_engine.evaluate_block_consensus = legacy
    try:
        run = simulator.run_all()
    finally:
        slot_engine.evaluate_block_consensus = original
    metrics = compute_run_metrics(run, registry, config=config, include_hidden_eval=False)
    return {
        "policy": policy, "variant": variant, "seed": seed,
        "shortcut_attempts": shortcut_attempts, "masked_rejections": masked,
        "conservation_ok": run.conservation_ok,
        "metrics": {key: metrics[key] for key in COUNTERS},
    }


def main() -> None:
    paths = PathConfig()
    legacy = paths.root / "data/public/analytics/analytics_bundle.json"
    output = paths.outputs_dir / "research_consensus_v2.1"

    def index(path: Path) -> dict:
        rows = json.loads(path.read_bytes())["seed_metrics"]
        return {(r["scenario"], r["variant"], r["seed"], r["policy"]): r for r in rows}

    before, after = index(legacy), index(output / "analytics_bundle.json")
    assert before.keys() == after.keys()
    changed = [
        k for k, v in before.items()
        if any(v[metric] != after[k][metric] for metric in COUNTERS)
    ]
    jobs = []
    for scenario, variant, seed, policy in changed:
        if scenario != "baseline" or (policy != "traditional" and variant != "no_ml"):
            raise ValueError("Unexpected replay case requires explicit policy configuration.")
        jobs.append((policy, variant, seed, after[(scenario, variant, seed, policy)]["total_requests"]))
    with (output / "legacy_shortcut_replays.json").open("x", encoding="utf-8") as stream:
        results = []
        with ProcessPoolExecutor(max_workers=4) as workers:
            for replayed, key in zip(workers.map(replay, jobs), changed, strict=True):
                replayed["historical_match"] = all(before[key][m] == replayed["metrics"][m] for m in COUNTERS)
                print(json.dumps(replayed), flush=True)
                results.append(replayed)
        json.dump(results, stream, indent=2)


if __name__ == "__main__":
    main()
