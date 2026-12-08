import numpy as np

from scripts.rolling_trust_shadow import RollingShadow
from trustchain.config import V2Config
from trustchain.features.observation import ObservationTrackerV2


def test_packed_offset_reconstruction_and_empty_evidence():
    config = V2Config()
    recorder = RollingShadow(config, 4, limit=1000)
    rng = np.random.default_rng(2026)
    for slot in range(11):
        args = {
            "slot_idx": slot, "votes_matrix": rng.integers(0, 2, (4, 100), dtype=bool),
            "bundle_reply_ms": np.array([100.0, 180.0, 300.0, 900.0]),
            "on_time_mask": np.array([True, True, True, False]), "active_mask": np.ones(4, dtype=bool),
            "outcomes": rng.integers(-1, 2, 100), "senders": np.zeros(100, dtype=int),
            "receivers": np.ones(100, dtype=int), "validator_ids": np.arange(4),
        }
        if slot < 10:
            recorder.record(args, [], None)
        else:
            last = RollingShadow(config, 4, limit=1000)
            last.record(args, [], None)

    offset = 17
    tracker = ObservationTrackerV2(4, config)
    split = ObservationTrackerV2(4, config)
    for i, block in enumerate([*recorder.blocks, *last.blocks]):
        skip = offset if i == 0 else 0
        closed = block.replay(tracker, skip)
        full = np.unpackbits(block.votes, axis=1, count=100).astype(bool)
        pieces = []
        for part in (slice(skip, 53), slice(53, 100)):
            pieces.extend(split.record_block_attempts(
                **block.context, votes_matrix=full[:, part], outcomes=block.outcomes[part],
                senders=block.senders[part], receivers=block.receivers[part],
            ))
        assert [row.window_idx for row in closed] == [row.window_idx for row in pieces]
        for first, second in zip(closed, pieces):
            assert first.df.equals(second.df)
            np.testing.assert_array_equal(first.peer_bias_max, second.peer_bias_max)
            np.testing.assert_array_equal(first.hist_bias_max, second.hist_bias_max)
    assert tracker.current_window_idx == 1 and tracker.attempts_in_window == 83
    before = tracker.N_recent.copy()
    assert last.blocks[0].replay(tracker, 100) == []
    assert tracker.current_window_idx == 1 and tracker.attempts_in_window == 83
    np.testing.assert_array_equal(tracker.N_recent, before)

def test_payment_shadow_pins_newcomer_and_excludes_inactive_stake():
    from scripts.payment_trust_shadow import propose_shadow_update

    base = np.array([.01, .513, 1., .8])
    active = np.array([True, True, False, True])
    pinned = np.array([False, True, False, False])
    prediction = np.array([1., .99, .2, .3])
    smooth, effective, chance, gain = propose_shadow_update(
        base, prediction, 3, V2Config(), active, pinned,
        np.array([.05, .513, 1., .8]), np.array([30., 20., 1_000_000., 50.]),
    )
    assert smooth[0] < .05 and effective[0] == .05
    assert effective[1] == .513 and smooth[1] == .513
    assert chance[2] == 0 and np.isclose(chance.sum(), 1)
    assert np.isclose(smooth[3], .8 + gain * (.7 - .8))


def test_low_coverage_and_changing_company_bias_preserve_observation_policy():
    config = V2Config()
    observer = ObservationTrackerV2(8, config)
    records = []
    for slot in range(20):
        votes = np.ones((8, 100), dtype=bool)
        visible = np.ones(8, dtype=bool)
        if slot >= 10:
            votes[1, :50] = False
            visible[2] = False
        records.extend(observer.record_block_attempts(
            slot_idx=slot, votes_matrix=votes, bundle_reply_ms=np.arange(100.,108.),
            on_time_mask=visible, active_mask=np.ones(8, dtype=bool), outcomes=np.ones(100),
            senders=np.r_[np.full(50,7), np.full(50,9)], receivers=np.full(100,10), validator_ids=np.arange(8),
        ))
    first, second = records
    assert second.df.loc[2, "uptime"] == 0
    assert second.df.loc[2, "approve_rate"] == first.df.loc[2, "approve_rate"]
    assert second.df.loc[2, "latency_rel_mean"] == first.df.loc[2, "latency_rel_mean"]
    assert second.peer_bias_max[1] > first.peer_bias_max[1]
    assert second.hist_bias_max[1] > first.hist_bias_max[1]
    assert second.df.loc[1, "disagree_rate"] == .5
    assert observer.N_hist[1,7] == 1000
    np.testing.assert_allclose(observer.N_recent[1,7], (500 * .9 + 500) * .9)
