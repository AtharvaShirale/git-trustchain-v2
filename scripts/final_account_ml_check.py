"""One paired new-account ML-window check, with a frozen matched synthetic control."""
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from backend.session_manager import SimulationSessionManager
from scripts.final_predictive_evaluation import NAMES, cohort, json_safe, stats


def working_set():
    import os
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (key, ctypes.c_size_t) for key in ("peak", "current", "peak_paged", "paged",
                                              "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
        ]
    info = Counters()
    info.cb = ctypes.sizeof(info)
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    read = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    read.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    read.restype = wintypes.BOOL
    if not read(kernel.GetCurrentProcess(), ctypes.byref(info), info.cb):
        return None
    return {"rss_bytes": info.current, "peak_working_set_bytes": info.peak}


def run(manager, reg, use_new):
    manager._base_registry = reg
    manager.reset(seed=61031)
    session = manager.set_lab_mode("individual")["session_id"]
    tc = manager._tc_sim
    observer = tc.observer
    original_score = manager.scorer.score_feature_matrix
    original_observe = observer.record_block_attempts
    inferred = []
    closed = []
    window_progress = {}
    def score(matrix):
        begin = perf_counter()
        predictions = original_score(matrix)
        inferred.append({"inference_ms": (perf_counter()-begin)*1000,
                         "shape":list(matrix.shape),"finite":bool(np.isfinite(predictions).all())})
        return predictions
    def observe(**data):
        start = tc._total_attempts - len(data["outcomes"])
        # The engine increments the cumulative count before calling the observer.
        first = start // 1000
        last = (start + len(data["outcomes"])-1) // 1000
        for index in range(first,last+1):
            window_progress.setdefault(index,[tc._arrived_count,tc._arrived_count])[1]=tc._arrived_count
        begin=perf_counter()
        records = original_observe(**data)
        if records:
            closed.append({"window":records[0].window_idx,"observer_ms_including_close":(perf_counter()-begin)*1000})
        return records
    observer.record_block_attempts = observe
    manager.scorer.score_feature_matrix = score
    def slots_until(condition, target, maximum):
        manager._run_target = target
        try:
            for _ in range(maximum):
                if condition():
                    return
                manager._execute_one_paired_slot(capture_detail=False)
        finally:
            manager._run_target=None
        assert condition()
    try:
        slots_until(lambda: tc.trust_engine.trust_version == 1, ("prepare",0), 260)
        prepared = tc._total_attempts
        initial_clock = tc._arrived_count
        memory = {"prepared":working_set()}
        ids = [manager.create_manual_account(session, f"create-{i}") for i in range(2)] if use_new else [298,299]
        a,b=ids
        transactions=[]
        for idx,(sender,receiver,minor) in enumerate(((0,a,80000),(0,b,40000),(a,b,10000),(b,1,10000))):
            pid=manager.submit_payment(session,f"manual-{idx}",sender,receiver,minor)
            slots_until(lambda: all(manager._payment_resolved(sim,pid) for sim in (manager._trad_sim,tc)),
                        ("payment",pid), 62)
            receipt=manager.get_payment(pid)
            assert all(side["status"]=="committed" for side in receipt["sides"].values())
            assert tc._arrived_count == initial_clock
            transactions.append({"sender":sender,"receiver":receiver,
                                 "sides":{k:{"status":v["status"],"proposer":v["attempts"][-1]["proposer_id"],
                                             "draw_trust_version":v["attempts"][-1]["trust_version"],
                                             "finality_ms":v["finality_ms"]} for k,v in receipt["sides"].items()}})
        memory["after_four_payments"]=working_set()
        exposures_open = {i:float(observer._win_N[:,i].sum()) for i in ids}
        assert all(x > 0 for x in exposures_open.values())
        before=tc.trust_engine.current_snapshot()
        previous_window=before.completed_obs_window
        before_weight=manager.get_validator_detail(0)["selection_probability"]
        slots_until(lambda: tc.trust_engine.trust_version > before.trust_version, ("trust",before.trust_version), 45)
        after=tc.trust_engine.current_snapshot()
        assert after.completed_obs_window == previous_window+1
        applied=tc._slot_idx
        after_weight=manager.get_validator_detail(0)["selection_probability"]
        exposures_closed = {i:float(observer.N_hist[:,i].sum()) for i in ids}
        assert all(exposures_closed[i]>=exposures_open[i] for i in ids)
        low,high=window_progress[after.completed_obs_window]
        late=reg.turn_fraction > 0
        threshold=reg.turn_fraction*tc.total_requests
        target=np.where(late,tc._arrived_count>=threshold,reg.is_bad_240).astype(int)
        eligible=~after.is_prior & ~(late & (low<threshold) & (high>=threshold))
        metrics=stats(target[eligible],after.p_bad[eligible],np.ones(int(eligible.sum())))
        memory["after_scoring"]=working_set()

        # No scheduled admissions while verifying the very next paid selection.
        pid=manager.submit_payment(session,"next-causal-payment",a,1,10000)
        candidate_slot=tc._slot_idx
        found=None
        for _ in range(62):
            manager._execute_one_paired_slot(capture_detail=True)
            result=manager.get_payment(pid)
            if found is None and result["sides"]["trustchain"]["attempts"]:
                found=result["sides"]["trustchain"]["attempts"][0]
            if all(side["resolved"] for side in result["sides"].values()):
                break
        assert found is not None and found["trust_version"]==after.trust_version and found["slot"]>=applied
        assert all(sim.ledger.verify_conservation()==(True,0) for sim in (manager._trad_sim,tc))
        return {"new_accounts":use_new,"prepared_attempts":prepared,
                "transactions":transactions,"voting_exposures_open":exposures_open,"voting_exposures_closed":exposures_closed,
                "version_at_previous_draw":before.trust_version,"updated_version":after.trust_version,
                "applied_from_slot":applied,"next_request_slot":candidate_slot,"next_voting_slot":found["slot"],
                "next_proposer":found["proposer_id"],"next_proposer_probability":found["proposer_probability"],
                "validator_000":{"prior_prediction":float(before.p_bad[0]),"updated_prediction":float(after.p_bad[0]),
                                 "prior_effective":float(before.effective_trust[0]),"updated_effective":float(after.effective_trust[0]),
                                 "prior_probability":before_weight,"updated_probability":after_weight},
                "eligible_predictions":int(eligible.sum()),"metrics":dict(zip(NAMES,metrics.tolist())),
                "measured_update":{**inferred[-1],**closed[-1]},"memory":memory}
    finally:
        manager.scorer.score_feature_matrix = original_score


if __name__=="__main__":
    manager=SimulationSessionManager(n_requests=48000)
    reg=cohort(manager._base_registry,52997)
    result={"control":run(manager,reg,False),"new_account":run(manager,reg,True)}
    Path("outputs/final-backend/new-account-window.json").write_text(json.dumps(json_safe(result),indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps(result),flush=True)
