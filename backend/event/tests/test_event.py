import pytest
from datetime import timedelta
from django.utils import timezone
from rest_framework import status as http_status

from booking.models import AccommodationType, ExtraItem, TShirtType
from event.models import Event, EventType, Location, Status, PartnerRole
from membership.models import Membership, MembershipRule, MembershipType
from utils.mock_event import make_event_payload, make_event_payloads
from utils.mock_location import make_location_payload
from utils.mock_membership import make_membership_payload

LIST_URL = "/api/events/events/"


def detail_url(pk):
    return f"{LIST_URL}{pk}/"


def create_membership(**overrides):
    return Membership.objects.create(**make_membership_payload(**overrides))


def create_extra_item(**overrides):
    defaults = dict(name="Airone Triple", name_it="Airone Tripla", name_en="Airone Triple", value=120)
    defaults.update(overrides)
    return ExtraItem.objects.create(**defaults)


def create_event(**overrides):
    payload = make_event_payload(**overrides)
    return Event.objects.create(
        name=payload["name"],
        status=payload["status"],
        event_type_id=payload["event_type_id"],
        type=payload["type"],
        level_id=payload["level_id"],
        room_id=payload["room_id"],
        start_date=payload["start_date"],
        end_date=payload["end_date"],
        duration=payload["duration"],
        capacity=payload["capacity"],
        multi_events=payload.get("multi_events", False),
    )


# ── Authentication ────────────────────────────────────────────────────────────

class TestEventAuthentication:

    def test_unauthenticated_list_returns_200(self, client, world_data):
        response = client.get(LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK

    def test_unauthenticated_list_empty_when_no_published(self, client, world_data):
        create_event(status=Status.DRAFT)
        response = client.get(LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        assert response.json()['results'] == []

    def test_unauthenticated_retrieve_returns_200_for_published(self, client, world_data):
        event = create_event(status=Status.PUBLISHED)
        response = client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK

    def test_unauthenticated_create_returns_401(self, client, world_data):
        response = client.post(LIST_URL, make_event_payload(), format="json")
        assert response.status_code == http_status.HTTP_401_UNAUTHORIZED


# ── Student permissions ───────────────────────────────────────────────────────

class TestEventStudentPermissions:

    def test_student_cannot_create_event(self, student_client, world_data):
        response = student_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.status_code == http_status.HTTP_403_FORBIDDEN

    def test_student_cannot_update_event(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        response = student_client.put(detail_url(event.pk), make_event_payload(), format="json")
        assert response.status_code == http_status.HTTP_403_FORBIDDEN

    def test_student_cannot_partial_update_event(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        response = student_client.patch(detail_url(event.pk), {"name": "hacked"}, format="json")
        assert response.status_code == http_status.HTTP_403_FORBIDDEN

    def test_student_cannot_delete_event(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        response = student_client.delete(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_403_FORBIDDEN


# ── Student visibility ────────────────────────────────────────────────────────

class TestEventStudentVisibility:

    def test_student_can_list_published_events(self, student_client, world_data):
        create_event(status=Status.PUBLISHED)
        response = student_client.get(LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        assert len(response.data['results']) == 1

    def test_student_cannot_see_draft_events_in_list(self, student_client, world_data):
        create_event(status=Status.DRAFT)
        response = student_client.get(LIST_URL)
        assert response.data['results'] == []

    def test_student_cannot_see_confirmed_events_in_list(self, student_client, world_data):
        create_event(status=Status.CONFIRMED)
        response = student_client.get(LIST_URL)
        assert response.data['results'] == []

    def test_student_list_returns_only_published_among_mixed(self, student_client, world_data):
        create_event(status=Status.DRAFT)
        create_event(status=Status.CONFIRMED)
        create_event(status=Status.PUBLISHED)
        create_event(status=Status.PUBLISHED)

        response = student_client.get(LIST_URL)
        assert len(response.data['results']) == 2

    def test_student_can_retrieve_published_event(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK

    def test_student_cannot_retrieve_draft_event(self, student_client, world_data):
        event = create_event(status=Status.DRAFT)
        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_404_NOT_FOUND

    def test_student_cannot_retrieve_confirmed_event(self, student_client, world_data):
        event = create_event(status=Status.CONFIRMED)
        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_404_NOT_FOUND


# ── active vs upcoming filter (recurring series visibility) ──────────────────

class TestEventActiveVsUpcomingFilter:
    """A weekly recurring class's own start_date is only its first
    occurrence — filtering by `upcoming` (start_date >= now) drops the
    whole series after week 1, even though it keeps running for months via
    its children. `active` (end_date >= now) is what student-facing lists
    (Home, Events) use instead, precisely to keep an in-progress series
    visible."""

    def test_active_includes_an_event_that_already_started_but_not_ended(self, student_client, world_data):
        event = create_event(
            status=Status.PUBLISHED,
            start_date=(timezone.now() - timedelta(days=30)).isoformat(),
            end_date=(timezone.now() + timedelta(days=60)).isoformat(),
        )
        response = student_client.get(LIST_URL, {"active": "true"})
        assert [e["id"] for e in response.data["results"]] == [event.id]

    def test_upcoming_excludes_the_same_event(self, student_client, world_data):
        create_event(
            status=Status.PUBLISHED,
            start_date=(timezone.now() - timedelta(days=30)).isoformat(),
            end_date=(timezone.now() + timedelta(days=60)).isoformat(),
        )
        response = student_client.get(LIST_URL, {"upcoming": "true"})
        assert response.data["results"] == []

    def test_active_excludes_an_event_that_already_ended(self, student_client, world_data):
        create_event(
            status=Status.PUBLISHED,
            start_date=(timezone.now() - timedelta(days=60)).isoformat(),
            end_date=(timezone.now() - timedelta(days=1)).isoformat(),
        )
        response = student_client.get(LIST_URL, {"active": "true"})
        assert response.data["results"] == []


# ── List ordering ─────────────────────────────────────────────────────────────

class TestEventListOrdering:
    """Free-choice festivals (multi_events=True, free=True) are the
    headline item on the public events list — sorted ahead of every
    other event regardless of date, not just wherever date order alone
    would place them."""

    def test_free_festival_is_sorted_before_an_earlier_regular_event(self, student_client, world_data):
        regular = create_event(
            status=Status.PUBLISHED,
            start_date=(timezone.now() + timedelta(days=1)).isoformat(),
            end_date=(timezone.now() + timedelta(days=2)).isoformat(),
        )
        festival = create_event(
            status=Status.PUBLISHED,
            start_date=(timezone.now() + timedelta(days=30)).isoformat(),
            end_date=(timezone.now() + timedelta(days=32)).isoformat(),
            multi_events=True,
        )
        festival.free = True
        festival.save()

        response = student_client.get(LIST_URL, {"active": "true"})
        assert [e["id"] for e in response.data["results"]] == [festival.id, regular.id]


# ── Staff list ────────────────────────────────────────────────────────────────

class TestEventStaffList:

    def test_staff_can_list_all_events(self, staff_client, world_data):
        create_event(status=Status.DRAFT)
        create_event(status=Status.CONFIRMED)
        create_event(status=Status.PUBLISHED)

        response = staff_client.get(LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        assert len(response.data['results']) == 3

    def test_list_returns_correct_fields(self, staff_client, world_data):
        create_event()
        response = staff_client.get(LIST_URL)
        expected = {
            "already_booked",
            "id", "name", "name_it", "name_en", "status",
            "event_type", "type", "level",
            "start_date", "end_date", "duration",
            "room", "capacity",
            "styles", "genres", "artists", "events", "info", "info_it", "info_en", "color",
            "image", "effective_image", "booked_by", "available_spot",
            "accepted_roles", "warning_threshold", "extras", "payment_days",
            "multi_events", "free", "block_payment", "from_email",
            "children_levels",
            "accommodation_assignment",
            "required_acsi_extra_item",
            "memberships",
            "available_extra_items",
            "next_membership_opens_at",
        }
        assert set(response.data['results'][0].keys()) == expected

    def test_empty_list_returns_empty_array(self, staff_client, world_data):
        response = staff_client.get(LIST_URL)
        assert response.data['results'] == []


# ── Staff create ──────────────────────────────────────────────────────────────

class TestEventCreate:

    def test_staff_can_create_event(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

    def test_create_persists_to_db(self, staff_client, world_data):
        payload = make_event_payload()
        staff_client.post(LIST_URL, payload, format="json")
        assert Event.objects.filter(name=payload["name"]).exists()

    def test_create_default_status_is_draft(self, staff_client, world_data):
        payload = make_event_payload()
        del payload["status"]
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.data["status"] == Status.DRAFT

    def test_create_returns_nested_event_type(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert set(response.data["event_type"].keys()) == {"id", "name", "frequency", "partners", "partner_roles"}

    def test_create_returns_type_as_string(self, staff_client, world_data):
        payload = make_event_payload()
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.data["type"] == payload["type"]

    def test_create_returns_nested_level(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert set(response.data["level"].keys()) == {"id", "name"}

    def test_create_returns_nested_room_with_location(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        room = response.data["room"]
        assert set(room.keys()) == {"id", "name", "capacity", "location"}
        assert set(room["location"].keys()) == {"id", "name", "address", "city"}
        assert set(room["location"]["city"].keys()) == {"id", "name", "country"}

    def test_create_returns_nested_styles(self, staff_client, world_data):
        payload = make_event_payload()
        response = staff_client.post(LIST_URL, payload, format="json")
        assert len(response.data["styles"]) == len(payload["style_ids"])

    def test_create_returns_nested_genres(self, staff_client, world_data):
        payload = make_event_payload()
        response = staff_client.post(LIST_URL, payload, format="json")
        assert len(response.data["genres"]) == len(payload["genre_ids"])

    def test_create_returns_nested_artists(self, staff_client, world_data):
        payload = make_event_payload()
        response = staff_client.post(LIST_URL, payload, format="json")
        assert len(response.data["artists"]) == len(payload["artist_ids"])
        assert "full_name" in response.data["artists"][0]

    @pytest.mark.parametrize("field", ["name", "event_type_id", "room_id",
                                        "start_date", "end_date", "duration", "capacity"])
    def test_create_missing_required_field_returns_400(self, staff_client, world_data, field):
        payload = make_event_payload()
        del payload[field]
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_create_end_before_start_returns_400(self, staff_client, world_data):
        payload = make_event_payload()
        payload["start_date"], payload["end_date"] = payload["end_date"], payload["start_date"]
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST

# ── Staff retrieve ────────────────────────────────────────────────────────────

class TestEventRetrieve:

    def test_staff_can_retrieve_any_status(self, staff_client, world_data):
        for s in (Status.DRAFT, Status.CONFIRMED, Status.PUBLISHED):
            event = create_event(status=s)
            response = staff_client.get(detail_url(event.pk))
            assert response.status_code == http_status.HTTP_200_OK

    def test_retrieve_nonexistent_returns_404(self, staff_client, world_data):
        response = staff_client.get(detail_url(9999))
        assert response.status_code == http_status.HTTP_404_NOT_FOUND


# ── Staff update ──────────────────────────────────────────────────────────────

class TestEventUpdate:

    def test_staff_can_full_update_event(self, staff_client, world_data):
        event = create_event()
        response = staff_client.put(detail_url(event.pk), make_event_payload(), format="json")
        assert response.status_code == http_status.HTTP_200_OK

    def test_full_update_changes_fields(self, staff_client, world_data):
        event = create_event()
        new_payload = make_event_payload(name="Updated Event", capacity=999)
        staff_client.put(detail_url(event.pk), new_payload, format="json")
        event.refresh_from_db()
        assert event.name == "Updated Event"
        assert event.capacity == 999

    def test_staff_can_publish_event(self, staff_client, world_data):
        event = create_event(status=Status.DRAFT)
        payload = make_event_payload(status=Status.PUBLISHED)
        staff_client.put(detail_url(event.pk), payload, format="json")
        event.refresh_from_db()
        assert event.status == Status.PUBLISHED

    def test_put_end_before_start_returns_400(self, staff_client, world_data):
        event = create_event()
        payload = make_event_payload()
        payload["start_date"], payload["end_date"] = payload["end_date"], payload["start_date"]
        response = staff_client.put(detail_url(event.pk), payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST


# ── Staff partial update ──────────────────────────────────────────────────────

class TestEventPartialUpdate:

    def test_staff_can_patch_event(self, staff_client, world_data):
        event = create_event()
        response = staff_client.patch(detail_url(event.pk), {"name": "Patched"}, format="json")
        assert response.status_code == http_status.HTTP_200_OK

    def test_patch_changes_only_provided_fields(self, staff_client, world_data):
        event = create_event(capacity=50)
        staff_client.patch(detail_url(event.pk), {"name": "Patched Name"}, format="json")
        event.refresh_from_db()
        assert event.name == "Patched Name"
        assert event.capacity == 50

    def test_patch_status_to_published(self, staff_client, world_data):
        event = create_event(status=Status.DRAFT)
        staff_client.patch(detail_url(event.pk), {"status": Status.PUBLISHED}, format="json")
        event.refresh_from_db()
        assert event.status == Status.PUBLISHED


# ── Staff delete ──────────────────────────────────────────────────────────────

class TestEventDelete:

    def test_staff_can_delete_event(self, staff_client, world_data):
        event = create_event()
        response = staff_client.delete(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_204_NO_CONTENT

    def test_delete_removes_from_db(self, staff_client, world_data):
        event = create_event()
        pk = event.pk
        staff_client.delete(detail_url(pk))
        assert not Event.objects.filter(pk=pk).exists()

    def test_delete_nonexistent_returns_404(self, staff_client, world_data):
        response = staff_client.delete(detail_url(9999))
        assert response.status_code == http_status.HTTP_404_NOT_FOUND

    def test_delete_blocked_when_event_has_contribution(self, staff_client, world_data, student_user):
        from booking.models import Contribution
        event = create_event()
        c = Contribution.objects.create(user=student_user, amount=10)
        c.events.add(event)
        response = staff_client.delete(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Event.objects.filter(pk=event.pk).exists()

    def test_delete_blocked_when_event_has_booking(self, staff_client, world_data, student_user):
        from booking.models import Booking
        event = create_event()
        Booking.objects.create(user=student_user, event=event)
        response = staff_client.delete(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Event.objects.filter(pk=event.pk).exists()

    def test_delete_parent_also_deletes_children(self, staff_client, world_data):
        parent = create_event()
        child1 = create_event()
        child2 = create_event()
        parent.events.set([child1, child2])
        response = staff_client.delete(detail_url(parent.pk))
        assert response.status_code == http_status.HTTP_204_NO_CONTENT
        assert not Event.objects.filter(pk=child1.pk).exists()
        assert not Event.objects.filter(pk=child2.pk).exists()

    def test_delete_parent_blocked_when_child_has_contribution(self, staff_client, world_data, student_user):
        from booking.models import Contribution
        parent = create_event()
        child = create_event()
        parent.events.set([child])
        c = Contribution.objects.create(user=student_user, amount=10)
        c.events.add(child)
        response = staff_client.delete(detail_url(parent.pk))
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Event.objects.filter(pk=parent.pk).exists()
        assert Event.objects.filter(pk=child.pk).exists()


# ── accepted_roles automation ─────────────────────────────────────────────────

def _make_event_type_with_roles(*role_names):
    """Create an EventType whose partner_roles are the given named PartnerRoles."""
    roles = [PartnerRole.objects.get_or_create(name=n)[0] for n in role_names]
    et = EventType.objects.create(name=f"Type-{'-'.join(role_names)}", frequency="single", partners=len(roles))
    et.partner_roles.set(roles)
    return et, roles


class TestEventAcceptedRolesAutomation:

    def test_accepted_roles_set_from_event_type_on_create(self, staff_client, world_data, roles):
        et, partner_roles = _make_event_type_with_roles("Leader", "Follower")
        payload = make_event_payload(event_type_id=et.pk)
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        event = Event.objects.get(pk=response.data["id"])
        role_names = set(event.accepted_roles.values_list("name", flat=True))
        assert role_names == {"Leader", "Follower"}

    def test_accepted_roles_in_response_on_create(self, staff_client, world_data, roles):
        et, _ = _make_event_type_with_roles("Leader", "Follower")
        payload = make_event_payload(event_type_id=et.pk)
        response = staff_client.post(LIST_URL, payload, format="json")
        returned_names = {r["name"] for r in response.data["accepted_roles"]}
        assert returned_names == {"Leader", "Follower"}

    def test_accepted_roles_empty_when_event_type_has_no_roles(self, staff_client, world_data):
        et = EventType.objects.create(name="Solo", frequency="single", partners=0)
        payload = make_event_payload(event_type_id=et.pk)
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.data["accepted_roles"] == []

    def test_accepted_roles_reset_when_event_type_changes(self, staff_client, world_data, roles):
        et1, _ = _make_event_type_with_roles("Leader", "Follower")
        et2, _ = _make_event_type_with_roles("Both")
        event = create_event(event_type_id=et1.pk)
        # Verify initial sync
        assert set(event.accepted_roles.values_list("name", flat=True)) == {"Leader", "Follower"}
        # Update event_type
        payload = make_event_payload(event_type_id=et2.pk)
        staff_client.put(detail_url(event.pk), payload, format="json")
        event.refresh_from_db()
        assert set(event.accepted_roles.values_list("name", flat=True)) == {"Both"}

    def test_accepted_roles_unchanged_when_event_type_not_changed(self, staff_client, world_data, roles):
        et, _ = _make_event_type_with_roles("Leader", "Follower")
        event = create_event(event_type_id=et.pk)
        original_role_ids = set(event.accepted_roles.values_list("id", flat=True))
        # Patch something unrelated
        staff_client.patch(detail_url(event.pk), {"name": "Renamed"}, format="json")
        event.refresh_from_db()
        assert set(event.accepted_roles.values_list("id", flat=True)) == original_role_ids


# ── new scalar fields ─────────────────────────────────────────────────────────

class TestEventNewFields:

    def test_warning_threshold_default_is_5(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.data["warning_threshold"] == 5

    def test_payment_days_default_is_7(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.data["payment_days"] == 7

    def test_extras_default_is_zero(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.data["extras"] is 0

    def test_can_set_warning_threshold(self, staff_client, world_data):
        payload = make_event_payload(warning_threshold=10)
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.data["warning_threshold"] == 10

    def test_can_set_payment_days(self, staff_client, world_data):
        payload = make_event_payload(payment_days=14)
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.data["payment_days"] == 14

    def test_can_set_extras(self, staff_client, world_data):
        payload = make_event_payload(extras=5)
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.data["extras"] == 5

    def test_patch_warning_threshold(self, staff_client, world_data):
        event = create_event()
        staff_client.patch(detail_url(event.pk), {"warning_threshold": 3}, format="json")
        event.refresh_from_db()
        assert event.warning_threshold == 3

    def test_patch_extras(self, staff_client, world_data):
        event = create_event()
        staff_client.patch(detail_url(event.pk), {"extras": 6}, format="json")
        event.refresh_from_db()
        assert event.extras == 6


# ── name_it / name_en ─────────────────────────────────────────────────────────

class TestEventLocalizedName:
    """`name` is the legacy/fallback field — every event already in
    production only has it set, in Italian. name_it/name_en are the new,
    optional localized variants; the frontend falls back to `name` when
    either one is blank, so neither requires a backfill."""

    def test_name_it_and_name_en_default_to_blank(self, staff_client, world_data):
        payload = make_event_payload()
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert response.data["name_it"] == ""
        assert response.data["name_en"] == ""

    def test_can_set_name_it_and_name_en_on_create(self, staff_client, world_data):
        payload = make_event_payload(name_it="Festival Estivo", name_en="Summer Festival")
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert response.data["name_it"] == "Festival Estivo"
        assert response.data["name_en"] == "Summer Festival"

    def test_patch_name_it(self, staff_client, world_data):
        event = create_event()
        response = staff_client.patch(detail_url(event.pk), {"name_it": "Festival Estivo"}, format="json")
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert event.name_it == "Festival Estivo"

    def test_patch_name_en(self, staff_client, world_data):
        event = create_event()
        response = staff_client.patch(detail_url(event.pk), {"name_en": "Summer Festival"}, format="json")
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert event.name_en == "Summer Festival"

    def test_existing_event_has_blank_localized_names(self, staff_client, world_data):
        event = create_event()
        response = staff_client.get(detail_url(event.pk))
        assert response.data["name_it"] == ""
        assert response.data["name_en"] == ""
        assert response.data["name"] == event.name


# ── info_it / info_en ──────────────────────────────────────────────────────────

class TestEventLocalizedInfo:
    """Same fallback pattern as name/name_it/name_en, but nullable (unlike
    name_it/name_en) — info/info_it/info_en are all optional free text, so
    there's no empty-string default to fall back on; None means unset."""

    def test_info_it_and_info_en_default_to_null(self, staff_client, world_data):
        payload = make_event_payload()
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert response.data["info_it"] is None
        assert response.data["info_en"] is None

    def test_can_set_info_it_and_info_en_on_create(self, staff_client, world_data):
        payload = make_event_payload(info_it="Festival estivo di danza", info_en="Summer dance festival")
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert response.data["info_it"] == "Festival estivo di danza"
        assert response.data["info_en"] == "Summer dance festival"

    def test_patch_info_it(self, staff_client, world_data):
        event = create_event()
        response = staff_client.patch(detail_url(event.pk), {"info_it": "Festival estivo di danza"}, format="json")
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert event.info_it == "Festival estivo di danza"

    def test_patch_info_en(self, staff_client, world_data):
        event = create_event()
        response = staff_client.patch(detail_url(event.pk), {"info_en": "Summer dance festival"}, format="json")
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert event.info_en == "Summer dance festival"

    def test_patch_info_it_to_null(self, staff_client, world_data):
        event = create_event()
        event.info_it = "Festival estivo di danza"
        event.save()
        response = staff_client.patch(detail_url(event.pk), {"info_it": None}, format="json")
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert event.info_it is None

    def test_existing_event_has_null_localized_info(self, staff_client, world_data):
        event = create_event()
        response = staff_client.get(detail_url(event.pk))
        assert response.data["info_it"] is None
        assert response.data["info_en"] is None
        assert response.data["info"] == event.info


# ── memberships ───────────────────────────────────────────────────────────────

class TestEventMemberships:

    def test_memberships_default_empty_on_create(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert response.data["memberships"] == []

    def test_admin_can_set_memberships_on_create(self, staff_client, world_data):
        m = create_membership()
        payload = make_event_payload(membership_ids=[m.pk])
        payload.update({"multi_events": True})
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert len(response.data["memberships"]) == 1
        assert response.data["memberships"][0]["id"] == m.pk

    def test_memberships_response_shape(self, staff_client, world_data):
        m = create_membership()
        payload = make_event_payload(membership_ids=[m.pk])
        payload.update({"multi_events": True})
        response = staff_client.post(LIST_URL, payload, format="json")
        assert set(response.data["memberships"][0].keys()) == {
            "id", "name", "type", "contribution", "color", "max_events", "duration", "rules",
            "start_date", "end_date", "fix_events", "only_cash", "couple", "events_only", "max_packs",
            "pack_group", "unlocks_after_pack_group",
        }

    def test_admin_can_replace_memberships_via_put(self, staff_client, world_data):
        m1 = create_membership()
        m2 = create_membership()
        event = create_event()
        event.memberships.set([m1])
        payload = make_event_payload(membership_ids=[m2.pk])
        staff_client.put(detail_url(event.pk), payload, format="json")
        event.refresh_from_db()
        assert list(event.memberships.values_list("id", flat=True)) == [m2.pk]

    def test_admin_can_patch_memberships(self, staff_client, world_data):
        m = create_membership()
        event = create_event()
        staff_client.patch(detail_url(event.pk), {"membership_ids": [m.pk]}, format="json")
        event.refresh_from_db()
        assert list(event.memberships.values_list("id", flat=True)) == [m.pk]

    def test_admin_can_clear_memberships(self, staff_client, world_data):
        m = create_membership()
        event = create_event()
        event.memberships.set([m])
        staff_client.patch(detail_url(event.pk), {"membership_ids": []}, format="json")
        event.refresh_from_db()
        assert event.memberships.count() == 0

    def test_admin_can_clear_memberships_via_put_on_published_event(self, staff_client, world_data):
        """
        Regression: the admin dashboard edits an event through a full PUT (not
        PATCH) that always includes membership_ids, even when empty. Removing
        the last membership chip sends membership_ids=[], which must detach
        it from a published event, not just from a draft one.
        """
        m = create_membership()
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])

        payload = make_event_payload(status=Status.PUBLISHED, multi_events=True, membership_ids=[])
        response = staff_client.put(detail_url(event.pk), payload, format="json")
        assert response.status_code == http_status.HTTP_200_OK, response.data
        assert response.data["memberships"] == []
        response = staff_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK, response.data
        assert response.data["memberships"] == []
        event.refresh_from_db()
        assert event.memberships.count() == 0


class TestEventMembershipAssociation:
    """
    Memberships are attached to an event explicitly, via membership_ids —
    for regular events exactly as for multi_events ones. A MembershipRule
    only governs booking quotas; it no longer implies an event "has" a
    membership for display purposes.
    """

    def test_admin_can_add_and_remove_memberships_on_a_regular_event(self, staff_client, world_data):
        m = create_membership()
        event = create_event(status=Status.PUBLISHED, multi_events=False)

        response = staff_client.patch(detail_url(event.pk), {"membership_ids": [m.pk]}, format="json")
        assert response.status_code == http_status.HTTP_200_OK, response.data
        assert [x["id"] for x in response.data["memberships"]] == [m.pk]

        response = staff_client.patch(detail_url(event.pk), {"membership_ids": []}, format="json")
        assert response.status_code == http_status.HTTP_200_OK, response.data
        assert response.data["memberships"] == []

    def test_student_sees_only_memberships_associated_with_the_event(self, student_client, world_data):
        associated = create_membership()
        unrelated = create_membership()
        event = create_event(status=Status.PUBLISHED, multi_events=False)
        # `unrelated` has a rule for this event_type but was never attached — must not show.
        MembershipRule.objects.create(event_type=event.event_type, membership=unrelated)
        event.memberships.set([associated])

        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK
        assert [x["id"] for x in response.data["memberships"]] == [associated.pk]

    def test_student_can_book_the_event_with_its_associated_membership(self, student_client, world_data):
        membership = create_membership()
        event = create_event(status=Status.PUBLISHED, multi_events=False)
        event.memberships.set([membership])

        response = student_client.post(
            "/api/booking/my-memberships/",
            {"event_id": event.pk, "membership_id": membership.pk},
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED, response.data


class TestEventMembershipsStudentAccess:

    def test_student_sees_memberships_on_multi_events_festival(self, student_client, world_data):
        m = create_membership()
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK
        assert len(response.data["memberships"]) == 1
        assert response.data["memberships"][0]["id"] == m.pk

    def test_student_sees_memberships_on_non_multi_events(self, student_client, world_data):
        m = create_membership()
        event = create_event(status=Status.PUBLISHED, multi_events=False)
        MembershipRule.objects.create(
            event_type=event.event_type,
            membership=m
        )
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK
        assert len(response.data["memberships"]) == 1
        assert response.data["memberships"][0]["id"] == m.pk


class TestEventMembershipWindowVisibility:
    """Out-of-window memberships must not be offered to students as booking options."""

    def _window(self, start=None, end=None):
        from datetime import timedelta
        from django.utils import timezone
        now = timezone.now()
        return {
            "start_date": now + timedelta(days=start) if start is not None else None,
            "end_date": now + timedelta(days=end) if end is not None else None,
        }

    def test_student_does_not_see_expired_membership_on_festival(self, student_client, world_data):
        m = create_membership(**self._window(end=-1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.data["memberships"] == []

    def test_student_does_not_see_future_membership_on_festival(self, student_client, world_data):
        m = create_membership(**self._window(start=1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.data["memberships"] == []

    def test_student_sees_in_window_membership_on_festival(self, student_client, world_data):
        m = create_membership(**self._window(start=-1, end=1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert len(response.data["memberships"]) == 1
        assert response.data["memberships"][0]["id"] == m.pk

    def test_staff_still_sees_out_of_window_membership_on_festival(self, staff_client, world_data):
        m = create_membership(**self._window(end=-1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = staff_client.get(detail_url(event.pk))
        assert len(response.data["memberships"]) == 1

    # ── list endpoint (what the booking UI consumes) ──────────────────────────

    def _list_memberships(self, client, event_pk):
        response = client.get(LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        results = response.json()["results"]
        return next(e["memberships"] for e in results if e["id"] == event_pk)

    def test_student_list_does_not_include_expired_membership_on_festival(self, student_client, world_data):
        m = create_membership(**self._window(end=-1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        assert self._list_memberships(student_client, event.pk) == []


class TestEventNextMembershipOpensAt:
    """
    next_membership_opens_at surfaces the earliest future start_date among
    an event's attached memberships, for the frontend to show while none
    are bookable yet (e.g. "opens on <date>" instead of a dead Join button).
    It's reported to everyone, independent of is_available/is_staff.
    """

    def _window(self, start=None, end=None):
        now = timezone.now()
        return {
            "start_date": now + timedelta(days=start) if start is not None else None,
            "end_date": now + timedelta(days=end) if end is not None else None,
        }

    def test_null_when_a_membership_is_already_available(self, student_client, world_data):
        m = create_membership(**self._window(start=-1, end=1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.data["next_membership_opens_at"] is None

    def test_future_membership_start_date_reported(self, student_client, world_data):
        m = create_membership(**self._window(start=5))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.data["next_membership_opens_at"] is not None

    def test_earliest_of_several_future_memberships_reported(self, student_client, world_data):
        soon = create_membership(**self._window(start=2), name="Soon")
        later = create_membership(**self._window(start=10), name="Later")
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([soon, later])
        response = student_client.get(detail_url(event.pk))
        assert response.data["next_membership_opens_at"] == soon.start_date

    def test_null_when_only_expired_memberships_with_no_future_window(self, student_client, world_data):
        m = create_membership(**self._window(end=-1))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = student_client.get(detail_url(event.pk))
        assert response.data["next_membership_opens_at"] is None

    def test_null_when_event_has_no_memberships(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        response = student_client.get(detail_url(event.pk))
        assert response.data["next_membership_opens_at"] is None

    def test_reported_the_same_for_staff(self, staff_client, world_data):
        m = create_membership(**self._window(start=5))
        event = create_event(status=Status.PUBLISHED, multi_events=True)
        event.memberships.set([m])
        response = staff_client.get(detail_url(event.pk))
        assert response.data["next_membership_opens_at"] is not None


# ── Solo workshop (one-shot, no partner) ──────────────────────────────────────

class TestStudentSeeOneShotEventAndMembership:

    @pytest.fixture()
    def solo_setup(self, world_data):
        event_type = EventType.objects.create(
            name="solo workshop",
            frequency="single",
            partners=0,
        )
        membership = Membership.objects.create(
            name="Solo workshop",
            type=MembershipType.SINGLE,
            contribution=25,
            max_events=1,
            duration=0,
        )
        MembershipRule.objects.create(
            membership=membership,
            event_type=event_type,
            max_events=1,
        )
        payload = make_event_payload(
            name="Solo jazz",
            status=Status.PUBLISHED,
            event_type_id=event_type.pk,
        )
        event = Event.objects.create(
            name=payload["name"],
            status=payload["status"],
            event_type_id=payload["event_type_id"],
            type=payload["type"],
            level_id=payload["level_id"],
            room_id=payload["room_id"],
            start_date=payload["start_date"],
            end_date=payload["end_date"],
            duration=payload["duration"],
            capacity=payload["capacity"],
        )
        event.memberships.set([membership])
        return event, membership

    def test_student_can_see_solo_jazz_event(self, student_client, solo_setup):
        event, _ = solo_setup
        response = student_client.get(LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        ids = [e["id"] for e in response.data["results"]]
        assert event.pk in ids

    def test_student_sees_solo_workshop_membership_on_event(self, student_client, solo_setup):
        event, membership = solo_setup
        response = student_client.get(detail_url(event.pk))
        assert response.status_code == http_status.HTTP_200_OK
        memberships = response.data["memberships"]
        assert len(memberships) == 1
        m = memberships[0]
        assert m["id"] == membership.pk
        assert m["name"] == "Solo workshop"
        assert m["type"] == MembershipType.SINGLE
        assert m["contribution"] == 25
        assert m["max_events"] == 1
        assert m["duration"] == 0


# ── available_extra_items (extra items offered when booking this event) ─────

class TestEventAvailableExtraItems:

    def test_new_event_has_empty_available_extra_items(self, staff_client, world_data):
        response = staff_client.post(LIST_URL, make_event_payload(), format="json")
        assert response.data["available_extra_items"] == []

    def test_staff_can_create_event_with_available_extra_items(self, staff_client, world_data):
        extra_item = create_extra_item()
        payload = make_event_payload(available_extra_item_ids=[extra_item.pk])
        response = staff_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert [x["id"] for x in response.data["available_extra_items"]] == [extra_item.pk]

    def test_create_persists_available_extra_items(self, staff_client, world_data):
        extra_item = create_extra_item()
        payload = make_event_payload(available_extra_item_ids=[extra_item.pk])
        response = staff_client.post(LIST_URL, payload, format="json")
        event = Event.objects.get(pk=response.data["id"])
        assert list(event.available_extra_items.values_list("id", flat=True)) == [extra_item.pk]

    def test_staff_can_patch_available_extra_items_onto_existing_event(self, staff_client, world_data):
        event = create_event()
        extra_item = create_extra_item()
        response = staff_client.patch(
            detail_url(event.pk), {"available_extra_item_ids": [extra_item.pk]}, format="json",
        )
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert list(event.available_extra_items.values_list("id", flat=True)) == [extra_item.pk]

    def test_patch_can_attach_multiple_available_extra_items(self, staff_client, world_data):
        event = create_event()
        items = [create_extra_item(name=f"Item {i}", name_it=f"Oggetto {i}", name_en=f"Item {i}") for i in range(3)]
        response = staff_client.patch(
            detail_url(event.pk),
            {"available_extra_item_ids": [i.pk for i in items]},
            format="json",
        )
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert set(event.available_extra_items.values_list("id", flat=True)) == {i.pk for i in items}

    def test_patch_replaces_available_extra_items(self, staff_client, world_data):
        event = create_event()
        old_item = create_extra_item(name="Old", name_it="Vecchio", name_en="Old")
        new_item = create_extra_item(name="New", name_it="Nuovo", name_en="New")
        event.available_extra_items.set([old_item])

        response = staff_client.patch(
            detail_url(event.pk), {"available_extra_item_ids": [new_item.pk]}, format="json",
        )
        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert list(event.available_extra_items.values_list("id", flat=True)) == [new_item.pk]

    def test_retrieve_includes_available_extra_items(self, staff_client, world_data):
        event = create_event()
        extra_item = create_extra_item()
        event.available_extra_items.add(extra_item)
        response = staff_client.get(detail_url(event.pk))
        assert response.data["available_extra_items"][0]["id"] == extra_item.pk

    def test_student_cannot_patch_available_extra_items(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        extra_item = create_extra_item()
        response = student_client.patch(
            detail_url(event.pk), {"available_extra_item_ids": [extra_item.pk]}, format="json",
        )
        assert response.status_code == http_status.HTTP_403_FORBIDDEN
        assert event.available_extra_items.count() == 0

    def test_available_extra_items_accommodation_type_is_null_for_a_plain_item(self, staff_client, world_data):
        event = create_event()
        extra_item = create_extra_item()
        event.available_extra_items.add(extra_item)
        response = staff_client.get(detail_url(event.pk))
        assert response.data["available_extra_items"][0]["accommodation_type"] is None

    def test_available_extra_items_includes_accommodation_type_details(self, staff_client, world_data):
        location = Location.objects.create(**make_location_payload(name="Hotel Airone"))
        extra_item = create_extra_item()
        AccommodationType.objects.create(
            extra_item=extra_item, location=location, occupants_per_room=3, available_rooms=2,
        )
        event = create_event()
        event.available_extra_items.add(extra_item)
        response = staff_client.get(detail_url(event.pk))
        accommodation_type = response.data["available_extra_items"][0]["accommodation_type"]
        assert accommodation_type["occupants_per_room"] == 3
        assert accommodation_type["available_rooms"] == 2
        assert accommodation_type["location"]["id"] == location.pk

    def test_available_extra_items_tshirt_type_is_null_for_a_plain_item(self, staff_client, world_data):
        event = create_event()
        extra_item = create_extra_item()
        event.available_extra_items.add(extra_item)
        response = staff_client.get(detail_url(event.pk))
        assert response.data["available_extra_items"][0]["tshirt_type"] is None

    def test_available_extra_items_includes_tshirt_type_details(self, staff_client, world_data):
        extra_item = create_extra_item(name="Festival Tee", name_it="Maglietta", name_en="Festival Tee")
        TShirtType.objects.create(extra_item=extra_item, size="M", gender="unisex", color="Black")
        event = create_event()
        event.available_extra_items.add(extra_item)
        response = staff_client.get(detail_url(event.pk))
        tshirt_type = response.data["available_extra_items"][0]["tshirt_type"]
        assert tshirt_type["size"] == "M"
        assert tshirt_type["gender"] == "unisex"
        assert tshirt_type["color"] == "Black"

    def test_staff_can_add_tshirt_extra_item_to_event(self, staff_client, world_data):
        extra_item = create_extra_item(name="Festival Tee", name_it="Maglietta", name_en="Festival Tee")
        TShirtType.objects.create(extra_item=extra_item, size="M", gender="unisex", color="Black")
        event = create_event()

        response = staff_client.patch(
            detail_url(event.pk), {"available_extra_item_ids": [extra_item.pk]}, format="json",
        )

        assert response.status_code == http_status.HTTP_200_OK
        event.refresh_from_db()
        assert list(event.available_extra_items.values_list("id", flat=True)) == [extra_item.pk]
        assert response.data["available_extra_items"][0]["id"] == extra_item.pk

    def test_student_does_not_see_expired_extra_item(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        expired_item = create_extra_item(
            name="Expired", name_it="Scaduto", name_en="Expired",
            expiration_date=timezone.now() - timedelta(days=1),
        )
        event.available_extra_items.add(expired_item)
        response = student_client.get(detail_url(event.pk))
        assert response.data["available_extra_items"] == []

    def test_student_sees_non_expired_extra_item(self, student_client, world_data):
        event = create_event(status=Status.PUBLISHED)
        extra_item = create_extra_item()
        event.available_extra_items.add(extra_item)
        response = student_client.get(detail_url(event.pk))
        assert [x["id"] for x in response.data["available_extra_items"]] == [extra_item.pk]

    def test_staff_still_sees_expired_extra_item(self, staff_client, world_data):
        event = create_event()
        expired_item = create_extra_item(
            name="Expired", name_it="Scaduto", name_en="Expired",
            expiration_date=timezone.now() - timedelta(days=1),
        )
        event.available_extra_items.add(expired_item)
        response = staff_client.get(detail_url(event.pk))
        assert [x["id"] for x in response.data["available_extra_items"]] == [expired_item.pk]

