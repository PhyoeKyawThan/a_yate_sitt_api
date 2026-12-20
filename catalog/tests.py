from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APIClient

from catalog.models import Category, MenuItem
from users.models import User


@pytest.mark.django_db
def test_guest_menu_exposes_active_items_and_customization():
    category = Category.objects.create(name="Rice", name_mm="ထမင်း")
    item = MenuItem.objects.create(
        category=category,
        name="Chicken Rice",
        name_mm="ကြက်သားထမင်း",
        base_price=5000,
        available_channels=["DINE_IN_QR", "PICKUP", "DELIVERY"],
    )
    MenuItem.objects.create(
        category=category,
        name="Hidden item",
        base_price=1000,
        is_active=False,
        available_channels=["PICKUP"],
    )
    guest = APIClient().post("/api/v1/auth/guest-sessions", {}, format="json").data["token"]
    client = APIClient()
    client.credentials(HTTP_X_GUEST_TOKEN=guest)

    response = client.get("/api/v1/menu")

    assert response.status_code == 200, response.data
    assert [entry["name"] for entry in response.data["categories"][0]["items"]] == [item.name]
    public_item = response.data["categories"][0]["items"][0]
    assert public_item["name_mm"] == "ကြက်သားထမင်း"
    assert public_item["image_url"] is None
    assert public_item["variant_groups"] == []
    assert public_item["modifier_groups"] == []


@pytest.mark.django_db
def test_admin_can_upload_menu_image_and_guests_can_view_it(tmp_path):
    category = Category.objects.create(name="Rice")
    item = MenuItem.objects.create(category=category, name="Chicken Rice", base_price=5000)
    admin = User.objects.create_user("catalog-admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)

    image_bytes = BytesIO()
    Image.new("RGB", (2, 2), color="red").save(image_bytes, format="PNG")
    image_bytes.seek(0)
    with override_settings(MEDIA_ROOT=tmp_path):
        upload_response = client.post(
            f"/api/v1/admin/menu/items/{item.pk}/image",
            {"image": SimpleUploadedFile("menu.png", image_bytes.read(), content_type="image/png")},
            format="multipart",
        )

        assert upload_response.status_code == 200, upload_response.data
        assert upload_response.data["image_url"].endswith(f"/api/v1/menu/items/{item.pk}/image")

        image_response = APIClient().get(f"/api/v1/menu/items/{item.pk}/image")
        assert image_response.status_code == 200
        assert image_response["Content-Type"] == "image/png"
        assert b"".join(image_response.streaming_content).startswith(b"\x89PNG")


@pytest.mark.django_db
def test_admin_can_save_variant_and_modifier_groups_as_structured_data():
    category = Category.objects.create(name="Rice")
    admin = User.objects.create_user("catalog-admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)

    response = client.post(
        "/api/v1/admin/menu/items",
        {
            "category": category.pk,
            "name": "Chicken Rice",
            "base_price": 5000,
            "available_channels": ["PICKUP"],
            "variant_groups": [{
                "name": "Size",
                "required": True,
                "options": [
                    {"name": "Regular", "price_delta": 0},
                    {"name": "Large", "price_delta": 1000},
                ],
            }],
            "modifier_groups": [{
                "name": "Extras",
                "required": False,
                "min_selections": 0,
                "max_selections": 2,
                "options": [{"name": "Egg", "price_delta": 500}],
            }],
        },
        format="json",
    )

    assert response.status_code == 201, response.data
    assert [option["name"] for option in response.data["variant_groups"][0]["options"]] == ["Regular", "Large"]
    assert response.data["modifier_groups"][0]["options"][0]["price_delta"] == 500


@pytest.mark.django_db
def test_admin_can_manage_categories_and_deactivation_preserves_items():
    admin = User.objects.create_user("catalog-admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)

    created = client.post(
        "/api/v1/admin/menu/categories",
        {
            "name": "Rice",
            "name_mm": "ထမင်း",
            "description": "Rice dishes",
            "description_mm": "",
            "display_order": 2,
            "is_active": True,
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    category_id = created.data["id"]
    item = MenuItem.objects.create(category_id=category_id, name="Chicken Rice", base_price=5000)
    assert created.data["item_count"] == 0

    updated = client.patch(
        f"/api/v1/admin/menu/categories/{category_id}",
        {"name": "Rice bowls", "display_order": 1},
        format="json",
    )
    assert updated.status_code == 200, updated.data
    assert updated.data["name"] == "Rice bowls"
    assert updated.data["item_count"] == 1

    deactivated = client.delete(f"/api/v1/admin/menu/categories/{category_id}")
    assert deactivated.status_code == 204
    item.refresh_from_db()
    assert item.category.is_active is False
    assert client.get("/api/v1/admin/menu/categories").data[0]["is_active"] is False


@pytest.mark.django_db
def test_admin_menu_exposes_inactive_state():
    category = Category.objects.create(name="Rice", name_mm="ထမင်း")
    item = MenuItem.objects.create(
        category=category,
        name="Retired item",
        base_price=1000,
        is_active=False,
        is_available=False,
        available_channels=["PICKUP"],
    )
    admin = User.objects.create_user("catalog-admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)

    response = client.get("/api/v1/admin/menu/items")

    assert response.status_code == 200, response.data
    assert response.data[0]["id"] == item.pk
    assert response.data[0]["is_active"] is False


def test_web_preflight_allows_guest_and_idempotency_headers():
    client = APIClient()
    response = client.options(
        "/api/v1/menu",
        HTTP_ORIGIN="http://localhost:8081",
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="x-guest-token,idempotency-key",
    )

    assert response.status_code == 200
    assert response["Access-Control-Allow-Origin"] == "http://localhost:8081"
    allowed_headers = {header.strip().lower() for header in response["Access-Control-Allow-Headers"].split(",")}
    assert {"x-guest-token", "idempotency-key"} <= allowed_headers


@pytest.mark.django_db
def test_catalog_partial_update_and_stock_validation():
    admin = User.objects.create_user("editor@example.com", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)
    item = MenuItem.objects.create(category=Category.objects.create(name="Tea"), name="Tea", base_price=700,
                                   available_channels=["PICKUP"], stock_quantity=4)
    group = item.modifier_groups.create(name="Extras", max_selections=1)
    group.options.create(name="Milk")
    url = f"/api/v1/admin/menu/items/{item.pk}"
    changed = client.patch(url, {"variant_groups": [{"name": "Size", "options": [{"name": "Small"}]}]}, format="json")
    assert changed.status_code == 200, changed.data
    assert changed.data["modifier_groups"][0]["id"] == group.pk
    assert changed.data["variant_groups"][0]["name"] == "Size"
    for channels in [[], ["BAD"], ["PICKUP", "PICKUP"]]:
        assert client.patch(url, {"available_channels": channels}, format="json").status_code == 400
    for value in [-1, "abc", 1.5]:
        assert client.post(url + "/stock-status", {"stock_quantity": value}, format="json").status_code == 400
    assert client.post(url + "/stock-status", {"is_available": "false"}, format="json").status_code == 200
    item.refresh_from_db()
    assert not item.is_available and item.stock_quantity == 4
