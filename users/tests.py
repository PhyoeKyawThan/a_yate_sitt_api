import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from users.models import CustomerProfile, User


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_customer_registration_verification_and_login():
    client = APIClient()
    response = client.post("/api/v1/auth/register", {
        "email": "customer@example.com",
        "password": "StrongPass123!",
        "full_name": "Test Customer",
        "phone": "+9509000000000",
    }, format="json")
    assert response.status_code == 201
    token = response.data["verification_token"]
    from django.core import mail
    assert f"/register?token={token}" in mail.outbox[-1].body
    assert User.objects.get(email="customer@example.com").customer_profile.approval_status == CustomerProfile.ApprovalStatus.PENDING

    verified = client.post("/api/v1/auth/verify-email", {"token": token}, format="json")
    assert verified.status_code == 200
    assert verified.data["user"]["email_verified"] is True

    login = client.post("/api/v1/auth/login", {"email": "customer@example.com", "password": "StrongPass123!"}, format="json")
    assert login.status_code == 200
    assert login.data["user"]["role"] == User.Role.CUSTOMER
    assert login.data["access"]
    assert login.data["refresh"]


@pytest.mark.django_db
def test_guest_session_token_is_accepted_but_cannot_access_profile():
    client = APIClient()
    created = client.post("/api/v1/auth/guest-sessions", {}, format="json")
    assert created.status_code == 201
    token = created.data["token"]

    client.credentials(HTTP_X_GUEST_TOKEN=token)
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.data["code"] == "AUTH_REQUIRED"


@pytest.mark.django_db
def test_delivery_approval_requires_verified_email():
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN, is_staff=True)
    customer = User.objects.create_user("delivery@example.com", "StrongPass123!", full_name="Delivery", role=User.Role.CUSTOMER, phone="+9509000000000")
    profile = CustomerProfile.objects.create(user=customer)
    client = APIClient()
    client.force_authenticate(admin)

    listed = client.get("/api/v1/admin/customer-approvals", {"status": "PENDING"})
    assert listed.status_code == 200, listed.data
    assert [entry["id"] for entry in listed.data] == [profile.pk]

    rejected = client.post(f"/api/v1/admin/customers/{profile.pk}/approve", {}, format="json")
    assert rejected.status_code == 400
    assert rejected.data["code"] == "EMAIL_NOT_VERIFIED"

    customer.email_verified = True
    customer.save(update_fields=("email_verified",))
    approved = client.post(f"/api/v1/admin/customers/{profile.pk}/approve", {}, format="json")
    assert approved.status_code == 200
    profile.refresh_from_db()
    assert profile.approval_status == CustomerProfile.ApprovalStatus.APPROVED
    assert profile.can_order_delivery is True


@pytest.mark.django_db
def test_admin_can_create_and_deactivate_operational_staff():
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)

    created = client.post(
        "/api/v1/admin/staff",
        {
            "email": "cashier@example.com",
            "password": "R8!mZ6#kP3vQ",
            "full_name": "New Cashier",
            "phone": "+959123456789",
            "role": "CASHIER",
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    staff = User.objects.get(email="cashier@example.com")
    assert staff.role == User.Role.CASHIER
    assert staff.check_password("R8!mZ6#kP3vQ")
    assert created.data["is_active"] is True

    listed = client.get("/api/v1/admin/staff")
    assert listed.status_code == 200
    assert [entry["id"] for entry in listed.data] == [staff.pk]

    updated = client.patch(f"/api/v1/admin/staff/{staff.pk}", {"is_active": False}, format="json")
    assert updated.status_code == 200, updated.data
    assert updated.data["is_active"] is False


@pytest.mark.django_db
def test_admin_staff_creation_rejects_customer_and_duplicate_accounts():
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    User.objects.create_user("cashier@example.com", "CashierPass123!", full_name="Cashier", role=User.Role.CASHIER)
    client = APIClient()
    client.force_authenticate(admin)
    payload = {
        "email": "customer@example.com",
        "password": "CustomerPass123!",
        "full_name": "Customer",
        "role": "CUSTOMER",
    }

    unsupported_role = client.post("/api/v1/admin/staff", payload, format="json")
    assert unsupported_role.status_code == 400
    assert "role" in unsupported_role.data["details"]

    payload["email"] = "cashier@example.com"
    duplicate = client.post("/api/v1/admin/staff", payload | {"role": "KITCHEN"}, format="json")
    assert duplicate.status_code == 400
    assert "email" in duplicate.data["details"]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_password_reset_replaces_the_password():
    client = APIClient()
    User.objects.create_user("reset@example.com", "StrongPass123!", full_name="Reset", role=User.Role.CUSTOMER)
    requested = client.post("/api/v1/auth/password-reset", {"email": "reset@example.com"}, format="json")
    assert requested.status_code == 200
    token = requested.data["reset_token"]
    unknown = client.post("/api/v1/auth/password-reset", {"email": "missing@example.com"}, format="json")
    assert unknown.status_code == 200
    assert "reset_token" not in unknown.data

    confirmed = client.post("/api/v1/auth/password-reset/confirm", {"token": token, "password": "NewPass123!"}, format="json")
    assert confirmed.status_code == 200
    login = client.post("/api/v1/auth/login", {"email": "reset@example.com", "password": "NewPass123!"}, format="json")
    assert login.status_code == 200
    reused = client.post("/api/v1/auth/password-reset/confirm", {"token": token, "password": "AnotherPass123!"}, format="json")
    assert reused.status_code == 400
    assert reused.data["code"] == "RESET_INVALID"
