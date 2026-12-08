from time import monotonic, sleep

from backend.session_manager import SimulationSessionManager


def test_automatic_warmup_keeps_real_paired_renderer_frames():
    manager = SimulationSessionManager(n_requests=400)
    manager.start()
    try:
        end = monotonic() + 10
        snap = manager.get_snapshot()
        while snap["latest_slot"] is None and monotonic() < end:
            sleep(.025)
            snap = manager.get_snapshot()
        frame = snap["latest_slot"]
        assert frame is not None
        assert frame["is_warmup"] and snap["warmup_progress"]["attempts"] < 12000
        assert frame["traditional"]["validator_states"]["codes"]
        assert frame["trustchain"]["validator_states"]["codes"]
        manager.pause()
        assert manager.get_snapshot()["latest_slot"] is not None
    finally:
        manager.dispose()
