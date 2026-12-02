import pytest
from rest_framework.test import APIClient

from users.models import User


@pytest.mark.django_db
def test_shift_reconciliation_includes_paid_in_and_paid_out():
    cashier = User.objects.create_user(
        "cashier@example.com",
        "StrongPass123!",
        full_name="Cashier",
        role=User.Role.CASHIER,
    )
    client = APIClient()
    client.force_authenticate(cashier)

    opened = client.post("/api/v1/shifts/open", {"opening_float": 10000}, format="json")
    assert opened.status_code == 201, opened.data
    shift_id = opened.data["id"]

    paid_in = client.post(
        f"/api/v1/shifts/{shift_id}/cash-movements",
        {"kind": "PAID_IN", "amount": 2000, "reason": "Additional float"},
        format="json",
    )
    assert paid_in.status_code == 201, paid_in.data

    current = client.get("/api/v1/shifts/current")
    assert current.status_code == 200
    assert current.data["expected_cash_now"] == 12000

    paid_out = client.post(
        f"/api/v1/shifts/{shift_id}/cash-movements",
        {"kind": "PAID_OUT", "amount": 500, "reason": "Supplier change"},
        format="json",
    )
    assert paid_out.status_code == 201, paid_out.data

    closed = client.post(
        f"/api/v1/shifts/{shift_id}/close",
        {"counted_cash": 11500, "note": "Reconciled"},
        format="json",
    )
    assert closed.status_code == 200, closed.data
    assert closed.data["expected_cash"] == 11500
    assert closed.data["counted_cash"] == 11500
    assert closed.data["variance"] == 0
    assert closed.data["status"] == "CLOSED"
