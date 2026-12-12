"""Version 4 banking experiment and append-only, restartable round journal."""
from dataclasses import replace
import hashlib
import io
import json
import os
import sqlite3
import threading
import time
import zlib
from pathlib import Path

import numpy as np

from .observations import Observations
from .retraining import FEATURES, SNAPSHOT_INTERVAL, fit_reliability, training_inputs


def pack_arrays(**values):
    buf = io.BytesIO()
    np.savez(buf, **values)
    return zlib.compress(buf.getvalue(), 1)


def unpack_arrays(blob):
    with np.load(io.BytesIO(zlib.decompress(blob)), allow_pickle=False) as archive:
        return {key: archive[key] for key in archive.files}


def tally(ballots, weights):
    yes = float(weights[ballots == 1].sum())
    no = float(weights[ballots == -1].sum())
    total = yes + no
    return dict(outcome_label='accepted' if total > 0 and yes >= 2 * no else 'rejected',
                yes_weight=yes, no_weight=no, decided_weight=total,
                yes_share=yes / total if total else 0, no_share=no / total if total else 0,
                yes_votes=int((ballots == 1).sum()), no_votes=int((ballots == -1).sum()),
                null_votes=int((ballots == 0).sum()), threshold=2/3)


class BankState:
    def __init__(self, *, database=None, bank_cfg=None, cfg=None):
        from .engine import BankConfig, V2Config, _DATA_DIR, _PROP_PATH, _MODEL_PATH, TrustModel
        self.explicit_balance = bank_cfg is not None
        self.bank_cfg = self.bank_config = bank_cfg or BankConfig()
        self.cfg = self.config = cfg or V2Config()
        self.database = Path(database or os.environ.get('EDI_DATABASE', _DATA_DIR / 'experiment.sqlite3'))
        self.workbook = _PROP_PATH
        self.model_file = _MODEL_PATH
        self.trust_model = TrustModel(self.cfg, self.bank_cfg)
        self.lock = threading.RLock()
        self.db = None
        self.at = 0

    def initialize(self):
        from .engine import ValidatorStore
        with self.lock:
            if self.db is not None:
                self._sync()
                return
            store = ValidatorStore(self.workbook)
            self.ids = np.arange(self.cfg.n_validators)
            rows = [store.get(int(i)) for i in self.ids]
            self.roles = np.array([r['behavior_type'] for r in rows])
            role_counts = {'honest':760, 'biased':100, 'always_yes':50, 'always_no':50,
                           'honest_unreliable_slow':20, 'honest_unreliable_offline':20}
            if any((self.roles == k).sum() != v for k,v in role_counts.items()):
                raise ValueError('Expected the agreed 1,000 sealed validator roles')
            original = np.array([r['stake'] for r in rows])
            biased = self.roles == 'biased'
            self.stake = original.copy()
            for mask, share in ((biased, .667), (~biased, .333)):
                self.stake[mask] *= original.sum() * share / original[mask].sum()
            self.delay = np.array([r['base_latency_ms']*r['latency_multiplier'] for r in rows])
            db = sqlite3.connect(self.database, timeout=60, check_same_thread=False, isolation_level=None)
            try:
                db.execute('PRAGMA journal_mode=WAL')
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS rounds(id INTEGER PRIMARY KEY, sender INTEGER, receiver INTEGER,
                       summary TEXT NOT NULL, ballots BLOB NOT NULL, phase TEXT NOT NULL);
                    CREATE INDEX IF NOT EXISTS sender_idx ON rounds(sender,id);
                    CREATE INDEX IF NOT EXISTS receiver_idx ON rounds(receiver,id);
                    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS models(id INTEGER PRIMARY KEY, bundle BLOB NOT NULL);
                    CREATE TABLE IF NOT EXISTS training_windows(id INTEGER PRIMARY KEY, features BLOB NOT NULL);
                    CREATE TABLE IF NOT EXISTS checkpoint(slot INTEGER PRIMARY KEY,id INTEGER,state BLOB);
                """)
                existing = db.execute("SELECT value FROM settings WHERE key='setup'").fetchone()
                legacy = self.model_file.with_name("trustchain_histgb_v2.joblib")
                if existing and legacy.is_file() and json.loads(existing[0])['model'] == hashlib.sha256(legacy.read_bytes()).hexdigest():
                    self.model_file = legacy
                self.trust_model.model_file = self.model_file
                if existing and not self.explicit_balance:
                    self.bank_cfg = self.bank_config = replace(self.bank_cfg,initial_balance=json.loads(existing[0])['balance'])
                self._empty()
                setup = json.dumps(dict(schema=1, balance=self.bank_cfg.initial_balance,
                    roles=hashlib.sha256(self.workbook.read_bytes()).hexdigest(),
                    model=hashlib.sha256(self.model_file.read_bytes()).hexdigest(),
                    bank=vars(self.bank_cfg), simulation=vars(self.cfg)),sort_keys=True)
                db.execute("INSERT OR IGNORE INTO settings VALUES('setup',?)",(setup,))
                if db.execute("SELECT value FROM settings WHERE key='setup'").fetchone()[0] != setup:
                    raise ValueError('Experiment settings differ from the saved database.')
                self.db = db
                self._sync()
            except Exception:
                db.close()
                self.db = None
                raise

    def _empty(self):
        n = self.cfg.n_validators
        self.at = 0
        self.active_model_round = -1
        self.balances = np.full(self.bank_cfg.n_companies,float(self.bank_cfg.initial_balance))
        self.bank_counts = np.zeros(len(self.balances), dtype=np.int64)
        self.trust = np.full(n,.7)
        self.scored = np.zeros(n,dtype=np.int64)
        self.obs = Observations(n,len(self.balances))

    def _sync(self):
        row = self.db.execute('SELECT id FROM checkpoint WHERE slot=1 AND id>?',(self.at,)).fetchone()
        if row:
            snapshot = unpack_arrays(self.db.execute('SELECT state FROM checkpoint WHERE slot=1').fetchone()[0])
            # Earlier snapshots lack the disputed-payment history. Replay their
            # recorded ballots and original predictions to rebuild that history.
            if 'disputed_scores' in snapshot:
                self.at = int(snapshot.pop('position'))
                for key in ('trust','scored','balances','bank_counts'):
                    setattr(self,key,snapshot.pop(key))
                vars(self.obs).update(snapshot)
        for summary,blob in self.db.execute('SELECT summary,ballots FROM rounds WHERE id>? ORDER BY id',(self.at,)):
            entry = json.loads(summary)
            arrays = unpack_arrays(blob)
            self._observe(entry,arrays)
            self._apply(entry,arrays['prediction'])

        latest = self.db.execute('SELECT max(id) FROM models').fetchone()[0] or 0
        if latest != self.active_model_round:
            if latest:
                import joblib
                from .ml_bundle import install_offline_module_aliases
                install_offline_module_aliases()
                blob = self.db.execute('SELECT bundle FROM models WHERE id=?',(latest,)).fetchone()[0]
                tm = self.trust_model
                tm._ml_bundle = joblib.load(io.BytesIO(blob))
                tm._ml_version = tm._ml_bundle.model_version
            else:
                self.trust_model._ml_bundle = None
                self.trust_model._ml_tried = False
            self.active_model_round = latest

    def training_observations(self, names):
        observations = Observations(len(self.ids),len(self.balances))
        for summary, blob in self.db.execute('SELECT summary,ballots FROM rounds ORDER BY id'):
            entry = json.loads(summary)
            arrays = unpack_arrays(blob)
            observations.observe(entry['sender'],entry['receiver'],arrays['vote'],arrays['latency'],
                                 entry['settled'],entry['overdraft'],self.cfg.bias_flag_threshold)
            yield entry['tx_id'], self.ids.copy(), observations.matrix(names,self.cfg.base_features)

    def _retrain(self):
        import joblib
        data,train = training_inputs()
        tm = self.trust_model
        if not tm._ensure_ml():
            raise ValueError(tm._ml_error)
        names = tm._ml_bundle.feature_names
        if train is fit_reliability:
            windows = self._labeled_windows()
        else:
            windows = self.training_observations(names)
        bundle = train(data,windows,tm._ml_bundle,self.at)
        if tuple(bundle.feature_names) != tuple(names):
            raise ValueError('Retrained model has a different feature schema.')
        probe = np.asarray(bundle.predict_p_bad(self.obs.matrix(names,self.cfg.base_features)))
        if probe.shape != self.trust.shape or not np.all(np.isfinite(probe) & (probe>=0) & (probe<=1)):
            raise ValueError('Retrained model failed its prediction check.')
        buffer = io.BytesIO()
        joblib.dump(bundle,buffer)
        self.db.execute('INSERT INTO models VALUES(?,?)',(self.at,buffer.getvalue()))
        tm._ml_bundle = bundle
        tm._ml_version = bundle.model_version
        self.active_model_round = self.at

    def _labeled_windows(self):
        # Truth is available to the offline simulation trainer only. The prediction
        # matrix contains exclusively the fields built by Observations.
        labels = (self.roles != "honest").astype(np.uint8)
        calibration = np.zeros(len(labels), dtype=bool)
        rng = np.random.default_rng(42)
        for role in np.unique(self.roles):
            ids = rng.permutation(np.flatnonzero(self.roles == role))
            calibration[ids[::5]] = True
        # Backfill missing training snapshots when opening a pre-upgrade journal.
        window_ids = set(row[0] for row in self.db.execute('SELECT id FROM training_windows'))
        missing = set(range(SNAPSHOT_INTERVAL, self.at+1, SNAPSHOT_INTERVAL)) - window_ids
        if missing:
            for tx_id, _, matrix in self.training_observations(FEATURES):
                if tx_id in missing:
                    self.db.execute('INSERT INTO training_windows VALUES(?,?)',
                                    (tx_id,pack_arrays(x=matrix.astype(np.float32))))
        for (blob,) in self.db.execute('SELECT features FROM training_windows ORDER BY id'):
            yield unpack_arrays(blob)['x'], labels, calibration

    def _observe(self,entry,arrays):
        self.obs.observe(entry['sender'],entry['receiver'],arrays['vote'],arrays['latency'],
                         entry['settled'],entry['overdraft'],self.cfg.bias_flag_threshold)

    def _apply(self,entry,prediction):
        mask = np.isfinite(prediction)
        n = self.scored[mask]
        self.trust[mask] = np.maximum(self.cfg.trust_floor,(self.trust[mask]*n+prediction[mask])/(n+1))
        self.scored[mask] += 1
        sender, receiver = entry['sender'], entry['receiver']
        self.balances[sender] = entry['sender_balance']
        self.balances[receiver] = entry['receiver_balance']
        self.bank_counts[[sender,receiver]] += 1
        self.at = entry['tx_id']

    def _votes(self,sender,receiver,valid,seed):
        rng = np.random.default_rng(seed % 2**64)
        latency = self.delay.copy()
        slow = self.roles == 'honest_unreliable_slow'
        sigma = self.cfg.latency_noise_sigma
        latency[slow] *= rng.lognormal(-sigma*sigma/2,sigma,int(slow.sum()))
        latency[self.roles == 'honest_unreliable_offline'] = np.nan
        vote = np.full(len(self.ids),1 if valid else -1,dtype=np.int8)
        vote[self.roles == 'always_yes'] = 1
        vote[self.roles == 'always_no'] = -1
        if self.bank_cfg.target_company_id in (sender,receiver):
            vote[self.roles == 'biased'] = 1
        vote[~np.isfinite(latency) | (slow & (latency > self.cfg.voting_deadline_ms))] = 0
        return vote,latency

    def _predict(self):
        tm = self.trust_model
        result = np.full(len(self.ids),np.nan)
        if tm._ensure_ml():
            try:
                matrix = self.obs.matrix(tm._ml_bundle.feature_names,self.cfg.base_features)
                p = np.asarray(tm._ml_bundle.predict_p_bad(matrix))
                if p.shape != result.shape:
                    raise ValueError('Unexpected number of ML predictions')
                good = np.isfinite(p) & (p>=0) & (p<=1)
                result[good] = 1-p[good]
                tm._ml_error = None if good.all() else 'Missing or invalid predictions'
            except Exception as exc:
                tm._ml_error = str(exc)
        return result

    def run_transaction(self,sender,receiver,amount,seed,*,proposal_valid=True,phase='manual',expected_round=None,
                        details=True):
        with self.lock:
            self.initialize()
            if not (0 <= sender < len(self.balances) and 0 <= receiver < len(self.balances) and sender != receiver):
                return {'error':'Select two different bank accounts in the range 0–299'}
            if not self.bank_cfg.min_amount <= amount <= self.bank_cfg.max_amount:
                return {'error':'Amount outside the experiment limits'}
            self.db.execute('BEGIN IMMEDIATE')
            try:
                self._sync()
                warmup = self.db.execute("SELECT value FROM settings WHERE key='warmup'").fetchone()
                if warmup and self.at < 10000 and phase != 'warmup':
                    raise ValueError('The one-time warm-up is in progress.')
                if expected_round is not None and expected_round != self.at+1:
                    raise ValueError('The experiment advanced in another session.')
                entry,arrays = self._run(sender,receiver,float(amount),seed,proposal_valid)
                self.db.execute('INSERT INTO rounds VALUES(?,?,?,?,?,?)',
                                (self.at,sender,receiver,json.dumps(entry,allow_nan=False),pack_arrays(**arrays),phase))
                if self.at % SNAPSHOT_INTERVAL == 0:
                    matrix = self.obs.matrix(FEATURES,self.cfg.base_features)
                    self.db.execute('INSERT INTO training_windows VALUES(?,?)',
                                    (self.at,pack_arrays(x=matrix.astype(np.float32))))
                if self.at % self.cfg.window_size == 0:
                    self._retrain()
                if self.at % 100 == 0:
                    snapshot = pack_arrays(position=self.at,balances=self.balances,bank_counts=self.bank_counts,
                                           trust=self.trust,scored=self.scored,**vars(self.obs))
                    self.db.execute('INSERT OR REPLACE INTO checkpoint VALUES(1,?,?)',(self.at,snapshot))
                self.db.commit()
            except BaseException:
                self.db.rollback()
                self._empty()
                self._sync()
                raise
            return self._details(entry,arrays) if details else entry

    def _run(self,sender,receiver,amount,seed,proposal_valid):
        cost = amount + self.bank_cfg.transfer_fee
        valid = bool(proposal_valid and self.balances[sender] >= cost)
        vote,latency = self._votes(sender,receiver,valid,seed)
        # For an unscored validator, use the agreed percentile of stored trust.
        prior = self.trust.copy()
        missing = self.scored == 0
        if missing.any() and not missing.all():
            saved = np.sort(prior[~missing])[::-1]
            prior[missing] = max(.7,saved[int(self.cfg.cold_start_percentile/100*(len(saved)-1))])
        trad = tally(vote,self.stake)
        tc = tally(vote,self.stake*prior)
        settled = tc['outcome_label']=='accepted'
        tx_id = self.at+1
        after = float(self.balances[sender] - (cost if settled else 0))
        entry = dict(tx_id=tx_id,seed=seed,sender=sender,receiver=receiver,amount=amount,timestamp=time.time(),
                     sender_name=f'Company_{sender}',receiver_name=f'Company_{receiver}',
                     validity=valid,settled=settled,settlement_system='trustchain',
                     overdraft=bool(settled and after<0), sender_balance=after,
                     receiver_balance=float(self.balances[receiver]+(amount if settled else 0)),
                     sender_tx_count=int(self.bank_counts[sender]+1), receiver_tx_count=int(self.bank_counts[receiver]+1),
                     sender_trust=None,receiver_trust=None,participants_count=len(vote),
                     traditional=trad,trustchain=tc)
        for side,decides in ((trad,False),(tc,True)):
            side.update(proposer_id=sender,proposer_name=entry['sender_name'],proposer_raw_stake=None,
                        role='settlement' if decides else 'comparison',committed=settled and decides,gating=decides)
        tc['proposer_effective_trust'] = None
        arrays = dict(vote=vote,latency=latency,prior=prior)
        self._observe(entry,arrays)
        prediction = self._predict()
        arrays['prediction'] = prediction
        count = int(np.isfinite(prediction).sum())
        entry['ml_scored_voters'] = tc['ml_scored_voters'] = count
        entry['ml_error'] = self.trust_model._ml_error
        entry['model_version'] = self.trust_model._ml_version
        self._apply(entry,prediction)
        return entry,arrays

    def _details(self,entry,arrays):
        ballots = []
        for i in self.ids:
            latency = arrays['latency'][i]
            code = arrays['vote'][i]
            ballots.append(dict(v_id=int(i),raw_stake=float(self.stake[i]),trust=float(arrays['prior'][i]),
                                latency_ms=float(latency) if np.isfinite(latency) else None,
                                vote={1:'yes',0:'Null',-1:'no'}[code]))
        entry['traditional']['votes'] = ballots
        entry['trustchain']['votes'] = [dict(b,new_stake=b['raw_stake']*b['trust']) for b in ballots]
        return entry

    def transaction(self,tx_id=None):
        with self.lock:
            self.initialize()
            row = self.db.execute('SELECT summary,ballots FROM rounds WHERE id=?',(self.at if tx_id is None else tx_id,)).fetchone()
            return self._details(json.loads(row[0]),unpack_arrays(row[1])) if row else None

    def history(self,account=None,limit=100,offset=0,order='desc'):
        direction = 'ASC' if str(order).lower() == 'asc' else 'DESC'
        with self.lock:
            self.initialize()
            where,params = ('',()) if account is None else (' WHERE sender=? OR receiver=?',(account,account))
            count = self.db.execute('SELECT COUNT(*) FROM rounds'+where,params).fetchone()[0]
            rows = self.db.execute(f'SELECT summary FROM rounds{where} ORDER BY id {direction} LIMIT ? OFFSET ?',
                                   (*params,limit,offset))
            return count,[json.loads(row[0]) for row in rows]

    def get_all_accounts(self):
        with self.lock:
            self.initialize()
            return [dict(id=i,name=f'Company_{i}',balance=float(b),trust=None,tx_count=int(self.bank_counts[i]))
                    for i,b in enumerate(self.balances)]

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None

    def get_simulator(self):
        return self
