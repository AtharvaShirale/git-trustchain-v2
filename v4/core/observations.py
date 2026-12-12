"""Live detector. Inputs are public ballots, response times and settled overdrafts."""
import numpy as np


class Observations:
    def __init__(self, validators, accounts):
        shape = (accounts, validators)
        self.party_yes = np.zeros(shape, dtype=np.int32)
        self.party_decided = np.zeros(shape, dtype=np.int32)
        self.overdraft_yes = np.zeros(shape, dtype=np.int32)
        self.disputed_yes = np.zeros(shape, dtype=np.int32)
        self.disputed_decided = np.zeros(shape, dtype=np.int32)
        self.disputed_totals = np.zeros((2, validators), dtype=np.int32)
        self.disputed_scores = np.zeros(shape, dtype=np.float32)
        self.counts = np.zeros((8, validators), dtype=np.int64)
        self.recent = np.zeros((3, validators, 9))
        self.sums = np.zeros((validators, 9))
        self.rounds = np.zeros(1, dtype=np.int64)

    def bias_scores(self):
        # Compare the validator's approval rate for each account with its rate
        # on all other payments. Every round involves two distinct accounts.
        yes, no = self.counts[:2]
        outside = yes + no - self.party_decided
        outside_yes = yes - self.party_yes
        inside_n = np.maximum(self.party_decided, 1)
        outside_n = np.maximum(outside, 1)
        pooled = (yes + 0.5) / (yes + no + 1)
        error = np.sqrt(pooled * (1 - pooled) * (1 / inside_n + 1 / outside_n))
        difference = self.party_yes / inside_n - outside_yes / outside_n
        ordinary = np.where((self.party_decided > 0) & (outside > 0),
                            np.maximum(difference / error, 0), 0)
        return np.maximum(ordinary, self.disputed_scores)

    def _observe_dispute(self, sender, receiver, yes, no):
        """Within majority-no ballots, test whether approvals concentrate on a party.

        The head count defines an observable cohort, not payment validity. Compare
        each voter with its own votes elsewhere, without using stake, role, or target.
        """
        if no.sum() <= yes.sum():
            return
        self.disputed_totals += np.stack((yes, yes | no))
        self.disputed_yes[[sender, receiver]] += yes
        self.disputed_decided[[sender, receiver]] += yes | no
        total_yes, total_n = self.disputed_totals
        inside_n = self.disputed_decided
        outside_n = total_n - inside_n
        outside_yes = total_yes - self.disputed_yes
        pooled = (total_yes + .5) / (total_n + 1)
        ni, no_ = np.maximum(inside_n, 1), np.maximum(outside_n, 1)
        difference = self.disputed_yes / ni - outside_yes / no_
        error = np.sqrt(pooled * (1-pooled) * (1/ni + 1/no_))
        self.disputed_scores[:] = np.where((inside_n >= 3) & (outside_n >= 3),
                                          np.maximum(difference / error, 0), 0)

    def observe(self, sender, receiver, votes, latency, accepted, overdraft, threshold):
        yes, no = votes == 1, votes == -1
        responded = np.isfinite(latency)
        self.counts += np.stack((yes, no, responded, yes & accepted, no & (not accepted),
                                 (yes & (not accepted)) | (no & accepted),
                                 np.ones_like(yes), ~responded))
        self.party_yes[[sender, receiver]] += yes
        self.party_decided[[sender, receiver]] += yes | no
        self._observe_dispute(sender, receiver, yes, no)
        if overdraft:
            self.overdraft_yes[sender] += yes
        y, n, online, agree_y, agree_n, disagree, total, _ = self.counts
        scores = self.bias_scores()
        # Recent relative latency samples are retained independently of voting deadlines.
        ref = max(float(np.median(latency[responded])), 1.0) if responded.any() else 1.0
        if not hasattr(self, 'delay_samples'):
            self.delay_samples = np.full((32, len(y)), np.nan)
        index = int(self.rounds[0])
        self.delay_samples[index % len(self.delay_samples)] = latency / ref
        # Offline validators have no latency observation. Use a neutral latency
        # for these columns; their measured uptime remains zero.
        active = np.isfinite(self.delay_samples).any(axis=0)
        mean = np.ones(len(y))
        p95 = np.ones(len(y))
        if active.any():
            samples = np.sort(self.delay_samples[:, active], axis=0)
            counts = np.isfinite(samples).sum(axis=0)
            mean[active] = np.nansum(samples, axis=0) / counts
            p95[active] = samples[np.ceil(0.95 * counts).astype(int)-1, np.arange(len(counts))]
        prior = 25
        features = np.column_stack((online / total, mean, p95, (y + .938*prior)/(y+n+prior),
                                    (agree_y+.995*prior)/(y+prior), (agree_n+.996*prior)/(n+prior),
                                    (disagree+.005*prior)/(y+n+prior), np.minimum(50,scores.max(axis=0)),
                                    (scores > threshold).sum(axis=0)))
        self.recent[index % 3] = features
        self.sums += features
        self.rounds[0] += 1

    def matrix(self, feature_names, base_names):
        n = int(self.rounds[0])
        current = self.recent[(n-1) % 3]
        rolling = self.recent[:min(n,3)].mean(axis=0)
        expanding = self.sums / n
        columns = {}
        for i, name in enumerate(base_names):
            columns[name] = current[:,i]
            columns[name + '_roll3'] = rolling[:,i]
            columns[name + '_expmean'] = expanding[:,i]
        return np.column_stack([columns[name] for name in feature_names])

    def evidence(self, threshold):
        score = self.bias_scores()
        pairs = np.argwhere((score > threshold) | (self.overdraft_yes > 0))
        return [dict(account=int(a), validator=int(v), yes=int(self.party_yes[a,v]),
                     decided=int(self.party_decided[a,v]), excess_approval_score=float(score[a,v]),
                     disputed_yes=int(self.disputed_yes[a,v]), disputed_decided=int(self.disputed_decided[a,v]),
                     overdraft_approvals=int(self.overdraft_yes[a,v])) for a,v in pairs]
