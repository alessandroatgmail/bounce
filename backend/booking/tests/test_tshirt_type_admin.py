"""
Admin CRUD for TShirtType — a dedicated endpoint so staff never have to touch
the generic /extra-items/ endpoint to set up a t-shirt: one request creates
the billable ExtraItem (name/value) and the TShirtType extension
(size/gender/color) together. Mirrors the AccommodationType admin endpoint.
"""
import pytest
from rest_framework import status

from booking.models import ExtraItem, TShirtType

LIST_URL = "/api/booking/tshirt-types/"


def detail_url(pk):
    return f"{LIST_URL}{pk}/"


def make_payload(**overrides):
    payload = {
        "extra_item": {
            "name": "Festival Tee",
            "name_it": "Maglietta Festival",
            "name_en": "Festival Tee",
            "value": "20.00",
            "expiration_date": "2027-06-30T00:00:00Z",
        },
        "size": "M",
        "gender": "unisex",
        "color": "Black",
    }
    payload.update(overrides)
    return payload


def make_tshirt_type(**overrides):
    extra_item = ExtraItem.objects.create(
        name="Festival Tee Old", name_it="Maglietta Vecchia", name_en="Festival Tee Old", value=18,
    )
    defaults = dict(extra_item=extra_item, size="L", gender="M", color="White")
    defaults.update(overrides)
    return TShirtType.objects.create(**defaults)


# ── Permissions ────────────────────────────────────────────────────────────

class TestTShirtTypePermissions:
    def test_unauthenticated_request_returns_401(self, client):
        response = client.get(LIST_URL)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_student_cannot_list(self, student_client):
        response = student_client.get(LIST_URL)
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_student_cannot_create(self, student_client):
        response = student_client.post(LIST_URL, make_payload(), format="json")
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_student_cannot_update(self, student_client):
        tshirt_type = make_tshirt_type()
        response = student_client.patch(detail_url(tshirt_type.pk), {"color": "Red"}, format="json")
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_student_cannot_delete(self, student_client):
        tshirt_type = make_tshirt_type()
        response = student_client.delete(detail_url(tshirt_type.pk))
        assert response.status_code == status.HTTP_403_FORBIDDEN


# ── List ───────────────────────────────────────────────────────────────────

class TestTShirtTypeList:
    def test_admin_can_list(self, admin_client):
        make_tshirt_type()
        response = admin_client.get(LIST_URL)
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1

    def test_list_includes_nested_extra_item(self, admin_client):
        tshirt_type = make_tshirt_type()
        response = admin_client.get(LIST_URL)
        entry = response.data[0]
        assert entry["extra_item"]["name"] == tshirt_type.extra_item.name
        assert entry["extra_item"]["value"] == "18.00"
        assert entry["size"] == "L"
        assert entry["gender"] == "M"
        assert entry["color"] == "White"


# ── Create ─────────────────────────────────────────────────────────────────

class TestTShirtTypeCreate:
    def test_admin_can_create(self, admin_client):
        response = admin_client.post(LIST_URL, make_payload(), format="json")
        assert response.status_code == status.HTTP_201_CREATED

    def test_create_persists_extra_item_and_tshirt_type(self, admin_client):
        admin_client.post(LIST_URL, make_payload(), format="json")
        assert ExtraItem.objects.filter(name="Festival Tee").exists()
        tshirt_type = TShirtType.objects.get(extra_item__name="Festival Tee")
        assert tshirt_type.size == "M"
        assert tshirt_type.gender == "unisex"
        assert tshirt_type.color == "Black"

    def test_create_returns_nested_data(self, admin_client):
        response = admin_client.post(LIST_URL, make_payload(), format="json")
        assert response.data["extra_item"]["name"] == "Festival Tee"
        assert response.data["extra_item"]["expiration_date"][:10] == "2027-06-30"
        assert response.data["size"] == "M"
        assert response.data["gender"] == "unisex"
        assert response.data["color"] == "Black"

    def test_create_missing_extra_item_returns_400(self, admin_client):
        payload = make_payload()
        del payload["extra_item"]
        response = admin_client.post(LIST_URL, payload, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_create_missing_extra_item_name_returns_400(self, admin_client):
        payload = make_payload()
        del payload["extra_item"]["name"]
        response = admin_client.post(LIST_URL, payload, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_create_with_invalid_gender_returns_400(self, admin_client):
        payload = make_payload(gender="other")
        response = admin_client.post(LIST_URL, payload, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST


# ── Retrieve ───────────────────────────────────────────────────────────────

class TestTShirtTypeRetrieve:
    def test_admin_can_retrieve(self, admin_client):
        tshirt_type = make_tshirt_type()
        response = admin_client.get(detail_url(tshirt_type.pk))
        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == tshirt_type.pk

    def test_retrieve_nonexistent_returns_404(self, admin_client):
        response = admin_client.get(detail_url(9999))
        assert response.status_code == status.HTTP_404_NOT_FOUND


# ── Update (PUT) ───────────────────────────────────────────────────────────

class TestTShirtTypeUpdate:
    def test_full_update_changes_tshirt_and_extra_item_fields(self, admin_client):
        tshirt_type = make_tshirt_type()
        new_payload = make_payload(color="Navy")
        response = admin_client.put(detail_url(tshirt_type.pk), new_payload, format="json")
        assert response.status_code == status.HTTP_200_OK

        tshirt_type.refresh_from_db()
        tshirt_type.extra_item.refresh_from_db()
        assert tshirt_type.color == "Navy"
        assert tshirt_type.extra_item.name == "Festival Tee"


# ── Partial update (PATCH) ────────────────────────────────────────────────

class TestTShirtTypePartialUpdate:
    def test_partial_update_changes_only_provided_field(self, admin_client):
        tshirt_type = make_tshirt_type()
        original_extra_item_name = tshirt_type.extra_item.name

        response = admin_client.patch(detail_url(tshirt_type.pk), {"color": "Red"}, format="json")
        assert response.status_code == status.HTTP_200_OK

        tshirt_type.refresh_from_db()
        assert tshirt_type.color == "Red"
        assert tshirt_type.size == "L"
        assert tshirt_type.extra_item.name == original_extra_item_name

    def test_partial_update_can_change_nested_extra_item_value(self, admin_client):
        tshirt_type = make_tshirt_type()
        response = admin_client.patch(
            detail_url(tshirt_type.pk), {"extra_item": {"value": "25.00"}}, format="json",
        )
        assert response.status_code == status.HTTP_200_OK

        tshirt_type.extra_item.refresh_from_db()
        assert str(tshirt_type.extra_item.value) == "25.00"


# ── Delete ─────────────────────────────────────────────────────────────────

class TestTShirtTypeDelete:
    def test_admin_can_delete(self, admin_client):
        tshirt_type = make_tshirt_type()
        response = admin_client.delete(detail_url(tshirt_type.pk))
        assert response.status_code == status.HTTP_204_NO_CONTENT

    def test_delete_also_removes_linked_extra_item(self, admin_client):
        tshirt_type = make_tshirt_type()
        extra_item_id = tshirt_type.extra_item_id
        admin_client.delete(detail_url(tshirt_type.pk))
        assert not ExtraItem.objects.filter(pk=extra_item_id).exists()

    def test_delete_nonexistent_returns_404(self, admin_client):
        response = admin_client.delete(detail_url(9999))
        assert response.status_code == status.HTTP_404_NOT_FOUND
