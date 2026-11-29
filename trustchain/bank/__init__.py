"""Compatibility export exposing the decoupled V2 bank/ledger and legacy V1 Bank."""

from .models import CheckFailureReason, ExogenousRequest, TxStatus, V2Transaction
from .demand import ExogenousDemandGenerator
from .ledger import AccountState, Ledger, LedgerOverlay
from .mempool import Mempool

# Legacy 5-field compatibility API preserved explicitly for regression tests only
from trustchain.legacy.bank_v1 import Bank as LegacyBank, Transaction as LegacyTransaction

__all__ = [
    "CheckFailureReason",
    "ExogenousRequest",
    "TxStatus",
    "V2Transaction",
    "ExogenousDemandGenerator",
    "AccountState",
    "Ledger",
    "LedgerOverlay",
    "Mempool",
    "LegacyBank",
    "LegacyTransaction",
]
