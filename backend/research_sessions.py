"""Capacity and lifetime management for isolated paired networks."""

from collections import deque
from dataclasses import dataclass
from threading import RLock, Thread
from time import monotonic

from fastapi import HTTPException

from backend.banking_store import BankingUnavailable
from backend.session_manager import SimulationSessionManager


@dataclass
class ResearchSession:
    manager: SimulationSessionManager
    touched: float
    requests: int = 0


class ResearchSessions:
    def __init__(self, manager_factory, capacity=1, idle_seconds=300, clock=monotonic, bank_factory=None):
        self.create_manager = manager_factory
        self.create_bank = bank_factory or manager_factory
        self.capacity = capacity
        self.idle_seconds = idle_seconds
        self.clock = clock
        self.lock = RLock()
        self.research = {}
        self.bank = None
        self.bank_opening = False
        self.bank_progress = "Opening the saved Banking network."
        self.bank_failure = None
        self.bank_worker = None
        self._closed = False
        self.bank_requests = 0
        self.created = deque()

    def reap(self):
        with self.lock:
            now = self.clock()
            for token, entry in list(self.research.items()):
                if not entry.requests and now - entry.touched >= self.idle_seconds:
                    self.research.pop(token).manager.dispose()
            if self.bank is not None and not self.bank_requests and self.bank.idle_for() >= 900:
                self.bank.dispose()
                self.bank = None

    def require_capacity(self):
        if len(self.research) + (self.bank is not None or self.bank_opening) >= self.capacity:
            raise HTTPException(503, "All simulation slots are in use. Try again shortly.",
                                headers={"Retry-After": "15"})

    def claim(self, prior=""):
        with self.lock:
            self.reap()
            if prior in self.research:
                self.research[prior].touched = self.clock()
                return prior
            self.require_capacity()
            now = self.clock()
            while self.created and now - self.created[0] >= 60:
                self.created.popleft()
            if len(self.created) >= 8:
                raise HTTPException(429, "Too many sessions were started. Try again in a minute.",
                                    headers={"Retry-After": "60"})
            self.created.append(now)
            manager = self.create_manager()
            token = manager.claim("")
            self.research[token] = ResearchSession(manager, now)
            return token

    def _opening_response(self):
        return HTTPException(503, {"code": "bank_recovering", "message": self.bank_progress},
                             headers={"Cache-Control": "no-store", "Retry-After": "5"})

    def report_bank_progress(self, message):
        with self.lock:
            self.bank_progress = message

    def _open_bank(self, background):
        try:
            manager = self.create_bank()
            with self.lock:
                if self._closed:
                    manager.dispose()
                    return None
                self.bank = manager
                return manager
        except BankingUnavailable as exc:
            if not background:
                raise
            with self.lock:
                self.bank_failure = str(exc)
        finally:
            with self.lock:
                self.bank_opening = False
                self.bank_worker = None

    def protected_manager(self, *, create=False, defer=False):
        with self.lock:
            self.reap()
            if self.bank is not None or not create:
                return self.bank
            if self.bank_opening:
                raise self._opening_response()
            if self.bank_failure:
                failure, self.bank_failure = self.bank_failure, None
                raise BankingUnavailable(failure)
            self.require_capacity()
            self.bank_opening = True
            self.bank_progress = "Opening the saved Banking network."
            if defer:
                self.bank_worker = Thread(target=self._open_bank, args=(True,), daemon=True)
                self.bank_worker.start()
                raise self._opening_response()
        return self._open_bank(False)

    def lookup(self, token, *, pin=False, activity=False):
        with self.lock:
            self.reap()
            entry = self.research.get(token)
            if entry is None:
                return None
            if activity:
                entry.touched = self.clock()
            if pin:
                if entry.requests >= 6:
                    raise HTTPException(503, "This simulation is busy. Try again shortly.",
                                        headers={"Retry-After": "2"})
                entry.requests += 1
                entry.touched = self.clock()
            return entry.manager

    def unpin(self, token):
        with self.lock:
            entry = self.research.get(token)
            if entry:
                entry.requests -= 1
                entry.touched = self.clock()

    def release(self, token):
        with self.lock:
            entry = self.research.get(token)
            if entry is None:
                return
            if entry.requests:
                raise HTTPException(409, "Wait for the current operation to finish.")
            self.research.pop(token).manager.dispose()

    def release_bank(self, manager):
        with self.lock:
            if self.bank is manager:
                if self.bank_requests:
                    raise HTTPException(409, "Wait for the protected network operation to finish.")
                self.bank = None
                manager.dispose()

    def pin_bank(self, manager):
        with self.lock:
            if self.bank is not manager:
                raise HTTPException(401, "The protected Banking session ended.")
            if self.bank_requests >= 6:
                raise HTTPException(503, "The protected network is busy. Try again shortly.",
                                    headers={"Retry-After": "2"})
            self.bank_requests += 1

    def unpin_bank(self):
        with self.lock:
            self.bank_requests -= 1

    def clear(self):
        with self.lock:
            self._closed = True
            for entry in self.research.values():
                entry.manager.dispose()
            self.research.clear()
            if self.bank:
                self.bank.dispose()
                self.bank = None
            self.created.clear()

    def resume(self):
        with self.lock:
            self._closed = False
