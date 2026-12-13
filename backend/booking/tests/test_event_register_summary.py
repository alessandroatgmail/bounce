"""
GET /api/events/events/<festival_id>/register-summary/ — per-child-class
registration recap for the admin Festival Register tab.

Everything is read straight from Booking.status (see
booking.models.Contribution.save(), which keeps it in sync with the
owning contribution's payment/cancellation): total excludes cancelled
bookings, confirmed counts status=confirmed, waiting counts
status=waiting. Leader/follower are the same three numbers filtered by
role. Couples count pairs (two Booking rows, couple=True, mutually
partnered), not individual rows:
  - a pair is dropped from every count if either side is cancelled
  - a pair is "confirmed" only when BOTH sides are confirmed
  - a pair is "waiting" when AT LEAST ONE side is waiting
"""
import pytest
from rest_framework import status as http_status

from booking.models import Booking, BookingStatus
from event.models import Event, EventType, PartnerRole, Status
from users.models import User
from utils.mock_event import make_event_payload

pytestmark = pytest.mark.django_db

EVENTS_URL = "/api/events/events/"


def summary_url(festival_id):
    return f"{EVENTS_URL}{festival_id}/register-summary/"


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_event_with_roles(role_names=("Leader", "Follower")):
    payload = make_event_payload(status=Status.PUBLISHED)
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
    roles = {name: PartnerRole.objects.get_or_create(name=name)[0] for name in role_names}
    event.event_type.partner_roles.set(list(roles.values()))
    return event, roles


def make_user(email):
    local = email.split("@")[0]
    return User.objects.create_user(
        email=email, password="StrongPass123!",
        first_name=local.capitalize(), last_name="Test", is_active=True,
    )


def make_booking(user, event, role=None, status=BookingStatus.ACCEPTED, couple=False, partner=None):
    return Booking.objects.create(
        user=user, event=event, role=role, status=status, couple=couple, partner=partner,
    )


def make_couple(event, roles, leader_status, follower_status):
    """Two mutually-partnered Booking rows for a real couple pairing."""
    leader_user = make_user(f"leader{Booking.objects.count()}@test.com")
    follower_user = make_user(f"follower{Booking.objects.count()}@test.com")
    make_booking(leader_user, event, role=roles["Leader"], status=leader_status,
                 couple=True, partner=follower_user)
    make_booking(follower_user, event, role=roles["Follower"], status=follower_status,
                 couple=True, partner=leader_user)
    return leader_user, follower_user


@pytest.fixture
def festival_with_child(world_data):
    festival, roles = make_event_with_roles()
    child, _ = make_event_with_roles()
    festival.events.set([child])
    return festival, child, roles


def summary_for(client, festival_id, child_id):
    response = client.get(summary_url(festival_id))
    assert response.status_code == http_status.HTTP_200_OK, response.data
    rows = {row["event_id"]: row for row in response.data}
    return rows[child_id]


# ── Total / leader / follower, solo bookings ───────────────────────────────────

class TestSoloCounts:
    def test_total_excludes_cancelled_and_splits_confirmed_waiting(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_booking(make_user("anna@test.com"), child, role=roles["Leader"], status=BookingStatus.CONFIRMED)
        make_booking(make_user("bruno@test.com"), child, role=roles["Leader"], status=BookingStatus.ACCEPTED)
        make_booking(make_user("carla@test.com"), child, role=roles["Follower"], status=BookingStatus.WAITING)
        make_booking(make_user("diana@test.com"), child, role=roles["Follower"], status=BookingStatus.CANCELLED)
        make_booking(make_user("eva@test.com"), child, role=roles["Leader"], status=BookingStatus.CANCELLED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["total"] == {"total": 3, "confirmed": 1, "waiting": 1}

    def test_leader_and_follower_breakdown(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_booking(make_user("anna@test.com"), child, role=roles["Leader"], status=BookingStatus.CONFIRMED)
        make_booking(make_user("bruno@test.com"), child, role=roles["Leader"], status=BookingStatus.ACCEPTED)
        make_booking(make_user("carla@test.com"), child, role=roles["Follower"], status=BookingStatus.WAITING)
        make_booking(make_user("diana@test.com"), child, role=roles["Follower"], status=BookingStatus.CANCELLED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["leader"] == {"total": 2, "confirmed": 1, "waiting": 0}
        assert row["follower"] == {"total": 1, "confirmed": 0, "waiting": 1}

    def test_event_with_no_bookings_reports_zeros(self, admin_client, festival_with_child):
        festival, child, _ = festival_with_child

        row = summary_for(admin_client, festival.id, child.id)

        assert row["total"] == {"total": 0, "confirmed": 0, "waiting": 0}
        assert row["leader"] == {"total": 0, "confirmed": 0, "waiting": 0}
        assert row["follower"] == {"total": 0, "confirmed": 0, "waiting": 0}
        assert row["couples"] == {"total": 0, "confirmed": 0, "waiting": 0}


# ── Couples: counted as pairs, not individual rows ─────────────────────────────

class TestCoupleCounts:
    def test_couple_confirmed_only_when_both_sides_confirmed(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_couple(child, roles, BookingStatus.CONFIRMED, BookingStatus.CONFIRMED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["couples"] == {"total": 1, "confirmed": 1, "waiting": 0}

    def test_couple_not_confirmed_when_only_one_side_confirmed(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_couple(child, roles, BookingStatus.CONFIRMED, BookingStatus.ACCEPTED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["couples"] == {"total": 1, "confirmed": 0, "waiting": 0}

    def test_couple_waiting_when_only_one_side_waiting(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_couple(child, roles, BookingStatus.WAITING, BookingStatus.CONFIRMED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["couples"] == {"total": 1, "confirmed": 0, "waiting": 1}

    def test_couple_dropped_entirely_when_one_side_cancelled(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_couple(child, roles, BookingStatus.CANCELLED, BookingStatus.CONFIRMED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["couples"] == {"total": 0, "confirmed": 0, "waiting": 0}
        # The non-cancelled side of a dropped couple still isn't counted
        # as a couple, but it's still a real, non-cancelled individual
        # booking — it belongs in follower's/leader's own total.
        assert row["follower"]["total"] == 1

    def test_couple_members_also_count_individually_in_their_role(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        make_couple(child, roles, BookingStatus.CONFIRMED, BookingStatus.CONFIRMED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["leader"] == {"total": 1, "confirmed": 1, "waiting": 0}
        assert row["follower"] == {"total": 1, "confirmed": 1, "waiting": 0}
        assert row["total"] == {"total": 2, "confirmed": 2, "waiting": 0}


# ── Scope & permissions ─────────────────────────────────────────────────────

class TestScopeAndPermissions:
    def test_only_bookings_of_this_festivals_own_children_are_counted(self, admin_client, festival_with_child):
        festival, child, roles = festival_with_child
        other_event, other_roles = make_event_with_roles()
        make_booking(make_user("anna@test.com"), child, role=roles["Leader"], status=BookingStatus.CONFIRMED)
        make_booking(make_user("bruno@test.com"), other_event, role=other_roles["Leader"], status=BookingStatus.CONFIRMED)

        row = summary_for(admin_client, festival.id, child.id)

        assert row["total"]["total"] == 1

    def test_response_has_one_row_per_child_event(self, admin_client, world_data):
        festival, _ = make_event_with_roles()
        child_a, _ = make_event_with_roles()
        child_b, _ = make_event_with_roles()
        festival.events.set([child_a, child_b])

        response = admin_client.get(summary_url(festival.id))

        assert response.status_code == http_status.HTTP_200_OK
        assert {row["event_id"] for row in response.data} == {child_a.id, child_b.id}

    def test_non_admin_is_forbidden(self, student_client, festival_with_child):
        festival, _, _ = festival_with_child

        response = student_client.get(summary_url(festival.id))

        assert response.status_code in (http_status.HTTP_401_UNAUTHORIZED, http_status.HTTP_403_FORBIDDEN)
