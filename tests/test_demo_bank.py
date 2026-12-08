from backend.demo_bank import _customer_receipt


def test_customer_failure_receipt_reports_reason_without_account_balances():
    from backend.demo_bank import _customer_receipt

    rejected = {
        "status": "rejected", "resolved": True, "expiration_reason": None, "finality_ms": None,
        "attempts": [{"before": {"sender": {"balance_minor": 123}}}],
        "transaction": {"failure_reason": "insufficient_balance"},
    }
    expired = {
        "status": "expired", "resolved": True, "expiration_reason": "age_limit", "finality_ms": None,
        "attempts": [], "transaction": {"failure_reason": "none"},
    }
    receipt = _customer_receipt({
        "id": 1, "sender": 0, "receiver": 1, "amount_minor": 10000, "fee_minor": 1000,
        "sides": {"traditional": rejected, "trustchain": expired},
    })
    assert receipt["sides"]["traditional"]["failure_reason"] == "insufficient_balance"
    assert receipt["sides"]["trustchain"]["expiration_reason"] == "age_limit"
    assert receipt["sides"]["trustchain"]["failure_reason"] is None
    for side in receipt["sides"].values():
        assert side["sender_debit_minor"] == side["receiver_credit_minor"] == 0
        assert side["finality_ms"] is None
        assert "attempts" not in side and "transaction" not in side
