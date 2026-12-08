"""Versioned data-only encoding of a paused paired engine at a slot boundary."""

from collections import OrderedDict, deque
from dataclasses import fields
from enum import Enum
import gzip
import io
import json
import math

import numpy as np

from trustchain.bank.ledger import AccountState
from trustchain.bank.models import CheckFailureReason, ExogenousRequest, TxStatus, V2Transaction
from trustchain.features.observation import ObservationTrackerV2
from trustchain.ml.payment_adaptive import AttemptBlock
from trustchain.ml.scorer import IncrementalHistoryTracker
from trustchain.simulation.payment import PaymentAttempt
from trustchain.trust.trust_engine import TrustSnapshot


VERSION = 2
MAX_LINE = 16 * 1024 * 1024
MAX_PAYLOAD = 24 * 1024 * 1024
MAX_ARRAY_BYTES = 48 * 1024 * 1024
_TYPES = {cls.__name__: cls for cls in (
    AccountState, CheckFailureReason, ExogenousRequest, TxStatus, V2Transaction,
    AttemptBlock, PaymentAttempt, TrustSnapshot,
)}
_MANAGER = ('lab_mode', '_manual_accounts', '_prepared_at_slot', '_payments', '_payment_trust', 'owners',
            '_latest_bundle_payload', '_latest_window_metrics', '_previous_trust')
_SIM = ('_auto_clock_ms', '_bank_day_origin', '_slot_idx', '_arrived_count', '_total_attempts', '_wrongly_accepted_invalid',
        '_wrongly_rejected_valid', '_manual_queue', 'payment_attempts', 'slot_totals')
_LEDGER = ('accounts', 'current_day', 'initial_supply_minor', 'total_income_issued_minor',
           'total_fees_collected_minor', 'total_committed_volume_minor', 'committed_count')
_MEMPOOL = ('_waiting_requests', '_req_admitted_slot', '_unsettled', 'expired_count', 'rejected_count')
_WORLD = ('first_slot', 'chain_online', 'outage_remaining', 'bad_day_remaining',
          'congestion_remaining', 'current_congestion_mult')
_RNG = ('rng_avail', 'rng_outage', 'rng_badday', 'rng_congestion')
_TRUST = ('trust_version', 'latest_completed_window', 'p_bad', 'raw_trust', 'smoothed_trust',
          'effective_trust', 'is_prior', '_joined_obs_windows', '_was_active_prev')
_OBS = ('c', 'N_recent', 'D_recent', 'N_hist', 'D_hist', '_win_N', '_win_D', 'attempts_in_window',
        'current_window_idx', 'active_attempts', 'votes_cast', 'approvals', 'votes_cast_accepted',
        'approvals_accepted', 'votes_cast_rejected', 'rejections_rejected', 'disagreements',
        '_lat_buf', 'prev_factors_2_to_7')
_HISTORY = ('_ring', '_cum_sum', '_count')
_ADAPTIVE = ('end', 'last_vote', 'last_inference', 'canonical_closed_at_slot', 'snapshot', 'status')


def _default(value):
    if isinstance(value, np.generic):
        return value.item()
    if type(value).__name__ in _TYPES:
        return {'@': type(value).__name__, **{f.name: getattr(value, f.name) for f in fields(value)}}
    raise TypeError(f'Unsupported checkpoint value {type(value).__name__}')


def _object(record, arrays):
    tag = record.pop('@', None)
    if tag == 'array':
        return arrays[record['index']]
    if tag == 'labels':
        return np.array(record['values'], dtype=object)
    if tag:
        cls = _TYPES[tag]
        if cls is V2Transaction:
            for field in ('injected_fault', 'failure_reason'):
                record[field] = CheckFailureReason(record[field])
            record['status'] = TxStatus(record['status'])
        if cls is ExogenousRequest:
            record['fault_kind'] = CheckFailureReason(record['fault_kind'])
        return cls(**record)
    return {int(key) if key.isdecimal() else key: value for key, value in record.items()}


def _line(stream):
    line = stream.readline(MAX_LINE + 1)
    if not line.endswith(b'\n') or len(line) > MAX_LINE:
        raise ValueError('Invalid Banking checkpoint record')
    return line


def _read(stream):
    arrays = []
    total = 0
    for dtype, shape in json.loads(_line(stream)):
        dtype = np.dtype(dtype)
        if dtype.kind not in 'bfiu' or len(shape) > 3 or any(n < 0 for n in shape):
            raise ValueError('Invalid checkpoint array')
        total += math.prod(shape) * dtype.itemsize
        if total > MAX_ARRAY_BYTES:
            raise ValueError('Banking checkpoint arrays exceed their size limit')
        array = np.empty(shape, dtype=dtype)
        if array.size:
            raw = memoryview(array.reshape(-1)).cast('B')
            for offset in range(0, len(raw), 256 * 1024):
                part = raw[offset:offset + 256 * 1024]
                if stream.readinto(part) != len(part):
                    raise ValueError('Incomplete Banking checkpoint array')
        arrays.append(array)
    return json.loads(_line(stream), object_hook=lambda record: _object(record, arrays))


def _write(stream, value):
    arrays = []

    def encode_value(item):
        if not isinstance(item, np.ndarray):
            return _default(item)
        if item.dtype.hasobject:
            return {'@': 'labels', 'values': item.tolist()}
        index = len(arrays)
        arrays.append(np.ascontiguousarray(item))
        return {'@': 'array', 'index': index}

    data = json.dumps(value, default=encode_value, separators=(',', ':')).encode()
    if len(data) >= MAX_LINE:
        raise ValueError('Banking checkpoint record exceeds its size limit')
    if sum(array.nbytes for array in arrays) > MAX_ARRAY_BYTES:
        raise ValueError('Banking checkpoint arrays exceed their size limit')
    descriptors = [(array.dtype.str, array.shape) for array in arrays]
    stream.write(json.dumps(descriptors, separators=(',', ':')).encode() + b'\n')
    for array in arrays:
        if array.size:
            raw = memoryview(array.reshape(-1)).cast('B')
            for offset in range(0, len(raw), 256 * 1024):
                stream.write(raw[offset:offset + 256 * 1024])
    stream.write(data + b'\n')


def encode_votes(attempts):
    result = io.BytesIO()
    with gzip.GzipFile(fileobj=result, mode='wb', compresslevel=1, mtime=0) as stream:
        _write(stream, attempts)
    return result.getvalue()


def decode_votes(payload):
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
        return _read(stream)


def _state(obj, names):
    return [getattr(obj, name) for name in names]


def _apply(obj, names, values):
    for name, value in zip(names, values, strict=True):
        setattr(obj, name, value)


def encode(manager):
    result = io.BytesIO()
    with gzip.GzipFile(fileobj=result, mode='wb', compresslevel=1, mtime=0) as stream:
        _write(stream, [VERSION, manager._next_payment_id, _state(manager, _MANAGER),
                        list(manager._payment_keys.items()), list(manager._manual_account_keys.items()),
                        list(manager._adaptive_history_ids), list(manager._slot_history)])
        for i in range(manager._public_table.n_validators):
            _write(stream, manager._validator_trust_history[i])
        for sim in (manager._trad_sim, manager._tc_sim):
            _write(stream, _state(sim, _SIM))
            _write(stream, _state(sim.ledger, _LEDGER))
            _write(stream, [list(sim.mempool._waiting_requests.items()), sim.mempool._req_admitted_slot,
                            list(sim.mempool._unsettled.items()), sim.mempool.expired_count, sim.mempool.rejected_count])
            _write(stream, [[getattr(sim.world, rng).bit_generator.state for rng in _RNG], _state(sim.world, _WORLD)])
            _write(stream, _state(sim.trust_engine, _TRUST))
            _write(stream, _state(sim.history_tracker, _HISTORY))
            for value in _state(sim.observer, _OBS):
                _write(stream, value)
            _write(stream, [tx for tx_id, tx in sim.all_txs.items() if tx_id in manager._payments
                            and tx_id not in sim.mempool._unsettled])
            adaptive = sim.payment_adaptive
            if adaptive is not None:
                if adaptive.boundaries:
                    raise ValueError('Cannot checkpoint an unfinished observation boundary')
                _write(stream, _state(adaptive, _ADAPTIVE))
                _write(stream, list(adaptive.blocks))
                _write(stream, [(end, _state(observer, _OBS), _state(history, _HISTORY))
                                for end, observer, history in adaptive.anchors])
    if result.tell() > MAX_PAYLOAD:
        raise ValueError('Banking checkpoint exceeds its size limit')
    return result.getvalue()


def restore(manager, payload):
    if len(payload) > MAX_PAYLOAD:
        raise ValueError('Banking checkpoint exceeds its size limit')
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
        version, manager._next_payment_id, state, keys, accounts, adaptive_ids, slots = _read(stream)
        if version != VERSION:
            raise ValueError('Unsupported Banking checkpoint version')
        _apply(manager, _MANAGER, state)
        manager._payment_keys, manager._manual_account_keys = dict(keys), dict(accounts)
        manager._adaptive_history_ids.extend(adaptive_ids)
        manager._slot_history.extend(slots)
        for i in range(manager._public_table.n_validators):
            manager._validator_trust_history[i] = _read(stream)
        for sim in (manager._trad_sim, manager._tc_sim):
            # These constructor buffers are superseded by the saved arrays.
            for name in _OBS:
                if isinstance(getattr(sim.observer, name), np.ndarray):
                    setattr(sim.observer, name, None)
            adaptive = sim.payment_adaptive
            if adaptive is not None:
                adaptive.anchors.clear()
            _apply(sim, _SIM, _read(stream))
            _apply(sim.ledger, _LEDGER, _read(stream))
            _apply(sim.mempool, _MEMPOOL, _read(stream))
            pool = sim.mempool
            pool._waiting_requests = OrderedDict(pool._waiting_requests)
            pool._unsettled = OrderedDict(pool._unsettled)
            pool._unsettled_senders = {tx.sender for tx in pool._unsettled.values()}
            rng_states, world = _read(stream)
            for name, state in zip(_RNG, rng_states, strict=True):
                getattr(sim.world, name).bit_generator.state = state
            _apply(sim.world, _WORLD, world)
            _apply(sim.trust_engine, _TRUST, _read(stream))
            _apply(sim.history_tracker, _HISTORY, _read(stream))
            _apply(sim.observer, _OBS, (_read(stream) for _ in _OBS))
            sim.all_txs = {**pool._unsettled, **{tx.tx_id: tx for tx in _read(stream)}}
            sim.ledger.committed_tx_ids = {tx_id for tx_id, tx in sim.all_txs.items() if tx.committed}
            if adaptive is not None:
                _apply(adaptive, _ADAPTIVE, _read(stream))
                adaptive.blocks = deque(_read(stream))
                for end, obs_state, history_state in _read(stream):
                    observer = ObservationTrackerV2(sim.observer.n, sim.config, checkpoint=True)
                    history = IncrementalHistoryTracker(sim.observer.n, sim.config)
                    _apply(observer, _OBS, obs_state)
                    _apply(history, _HISTORY, history_state)
                    adaptive.anchors.append((end, observer, history))
            if sim.ledger.verify_conservation() != (True, 0):
                raise ValueError('Banking ledger conservation check failed')
        if stream.read(1):
            raise ValueError('Unexpected Banking checkpoint data')
