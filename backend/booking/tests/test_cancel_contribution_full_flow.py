"""
End-to-end coverage for the admin "cancel contribution" endpoint
(`POST /api/booking/contributions/<id>/cancel/`), built entirely through
real API calls rather than ORM shortcuts for the festival/booking/
accommodation/t-shirt data — so the test exercises the actual
partner-reconciliation, friends-room, and t-shirt-collection side effects
the serializers produce, not a hand-assembled approximation of them.

Only the two actors (the admin, and the two students) are created via
`User.objects.create_user`, matching every other test in this suite
(`admin_client`/`student_client`/`subject_user`/`partner_user` in
conftest.py) — registering them through `/api/auth/register/` would also
require working through the account-activation email flow, which this
test isn't about.

Scenario: an admin festival with one child class, a double ("friends")
accommodation room, and a t-shirt. Two students each book that class,
naming each other as partners (reconciled once both have registered for
it); student A also puts student B in a friends room, and both pick a
t-shirt. Admin then cancels student A's contribution via the new
endpoint.
"""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APIClient

from booking.models import AccommodationRoom, Booking, Contribution
from users.models import User
from utils.mock_event_type import make_event_type_payload
from utils.mock_location import make_location_payload

pytestmark = pytest.mark.django_db

EVENTS_URL = "/api/events/events/"
LOCATIONS_URL = "/api/events/locations/"
EVENT_TYPES_URL = "/api/events/event-types/"
ROOMS_URL = "/api/events/rooms/"
MEMBERSHIPS_URL = "/api/membership/memberships/"
ACCOMMODATION_TYPES_URL = "/api/booking/accommodation-types/"
TSHIRT_TYPES_URL = "/api/booking/tshirt-types/"
BOOK_FREE_FESTIVAL_URL = "/api/booking/my-memberships/book-free-festival/"
CANCEL_URL = "/api/booking/contributions/{}/cancel/"


def make_student(email):
    client = APIClient()
    user = User.objects.create_user(email=email, password="StrongPass123!", is_active=True)
    client.force_authenticate(user=user)
    return user, client


class TestCancelContributionFullFlow:

    def test_cancelling_one_students_contribution_cleans_up_everything_connected(
        self, admin_client, world_data,
    ):
        # ── Admin builds the festival, via the admin APIs only ──────────
        location_resp = admin_client.post(
            LOCATIONS_URL, make_location_payload(name="Hotel Airone"), format="json",
        )
        assert location_resp.status_code == http_status.HTTP_201_CREATED, location_resp.data
        location_id = location_resp.data["id"]

        event_type_resp = admin_client.post(
            EVENT_TYPES_URL, make_event_type_payload(), format="json",
        )
        assert event_type_resp.status_code == http_status.HTTP_201_CREATED, event_type_resp.data
        event_type_id = event_type_resp.data["id"]

        room_resp = admin_client.post(
            ROOMS_URL, {"name": "Main Hall", "capacity": 50, "location_id": location_id}, format="json",
        )
        assert room_resp.status_code == http_status.HTTP_201_CREATED, room_resp.data
        room_id = room_resp.data["id"]

        membership_resp = admin_client.post(
            MEMBERSHIPS_URL, {"name": "Festival Plan", "max_events": 1}, format="json",
        )
        assert membership_resp.status_code == http_status.HTTP_201_CREATED, membership_resp.data
        membership_id = membership_resp.data["id"]

        now = timezone.now()
        child_start = now + timedelta(hours=1)
        child_resp = admin_client.post(
            EVENTS_URL,
            {
                "name": "Lindy Hop Class", "event_type_id": event_type_id, "type": "members",
                "room_id": room_id, "start_date": child_start.isoformat(),
                "end_date": (child_start + timedelta(hours=1)).isoformat(),
                "duration": 60, "capacity": 50,
            },
            format="json",
        )
        assert child_resp.status_code == http_status.HTTP_201_CREATED, child_resp.data
        child_id = child_resp.data["id"]

        festival_start = now - timedelta(days=1)
        festival_resp = admin_client.post(
            EVENTS_URL,
            {
                "name": "Summer Festival", "event_type_id": event_type_id, "type": "members",
                "room_id": room_id, "start_date": festival_start.isoformat(),
                "end_date": (festival_start + timedelta(days=10)).isoformat(),
                "duration": 60, "capacity": 100,
                "multi_events": True, "free": True,
                "event_ids": [child_id],
                "membership_ids": [membership_id],
            },
            format="json",
        )
        assert festival_resp.status_code == http_status.HTTP_201_CREATED, festival_resp.data
        festival_id = festival_resp.data["id"]

        accommodation_resp = admin_client.post(
            ACCOMMODATION_TYPES_URL,
            {
                "extra_item": {
                    "name": "Double Room", "name_it": "Doppia", "name_en": "Double", "value": 100,
                },
                "location_id": location_id, "occupants_per_room": 2, "available_rooms": 5,
            },
            format="json",
        )
        assert accommodation_resp.status_code == http_status.HTTP_201_CREATED, accommodation_resp.data
        accommodation_extra_item_id = accommodation_resp.data["extra_item"]["id"]

        tshirt_resp = admin_client.post(
            TSHIRT_TYPES_URL,
            {
                "extra_item": {
                    "name": "Festival Tee", "name_it": "Maglietta", "name_en": "Tee", "value": 15,
                },
                "size": "M", "gender": "unisex", "color": "Black",
            },
            format="json",
        )
        assert tshirt_resp.status_code == http_status.HTTP_201_CREATED, tshirt_resp.data
        tshirt_extra_item_id = tshirt_resp.data["extra_item"]["id"]

        attach_resp = admin_client.patch(
            f"{EVENTS_URL}{festival_id}/",
            {"available_extra_item_ids": [accommodation_extra_item_id, tshirt_extra_item_id]},
            format="json",
        )
        assert attach_resp.status_code == http_status.HTTP_200_OK, attach_resp.data

        # ── Two students book the festival, each naming the other ───────
        student_a, client_a = make_student("student-a@bounce.com")
        student_b, client_b = make_student("student-b@bounce.com")

        booking_a_resp = client_a.post(
            BOOK_FREE_FESTIVAL_URL,
            {
                "membership_id": membership_id, "event_id": festival_id,
                "event_ids": [
                    {"event_id": child_id, "role_id": None, "partner_id": None, "partner_email": student_b.email},
                ],
                "accommodation": {
                    "event_id": festival_id, "extra_item_id": accommodation_extra_item_id,
                    "type": "friends", "roommate_emails": [student_b.email],
                },
                "tshirt": {"event_id": festival_id, "extra_item_id": tshirt_extra_item_id},
            },
            format="json",
        )
        assert booking_a_resp.status_code == http_status.HTTP_201_CREATED, booking_a_resp.data
        contribution_a_id = booking_a_resp.data["id"]

        booking_b_resp = client_b.post(
            BOOK_FREE_FESTIVAL_URL,
            {
                "membership_id": membership_id, "event_id": festival_id,
                "event_ids": [
                    {"event_id": child_id, "role_id": None, "partner_id": None},
                ],
                "tshirt": {"event_id": festival_id, "extra_item_id": tshirt_extra_item_id},
            },
            format="json",
        )
        assert booking_b_resp.status_code == http_status.HTTP_201_CREATED, booking_b_resp.data

        # Sanity-check the scenario is wired the way the test narrates it,
        # before exercising the endpoint under test. Each student gets a
        # Booking for the festival container itself, plus one for their
        # chosen child class (see book-free-festival's own Booking for the
        # parent event, booking/serializers.py ~line 1378).
        assert Booking.objects.filter(user=student_a).count() == 2
        booking_b = Booking.objects.get(user=student_b, event_id=child_id)
        assert booking_b.partner_id == student_a.id
        room = AccommodationRoom.objects.get(extra_item_id=accommodation_extra_item_id, event_id=festival_id)
        assert set(room.users.all()) == {student_a, student_b}

        # ── Exercise the endpoint under test ─────────────────────────────
        response = admin_client.post(CANCEL_URL.format(contribution_a_id))
        assert response.status_code == http_status.HTTP_204_NO_CONTENT, response.data

        # ── Assertions ────────────────────────────────────────────────
        assert not Contribution.objects.filter(id=contribution_a_id).exists()

        assert not Booking.objects.filter(user=student_a).exists()

        remaining_bookings = Booking.objects.filter(user=student_b)
        assert remaining_bookings.count() == 2
        for booking in remaining_bookings:
            assert booking.partner_id is None
            assert booking.partner_email is None

        room.refresh_from_db()
        assert list(room.users.all()) == [student_b]

    def test_cancelling_the_rooms_last_occupant_deletes_the_room(self, admin_client, world_data):
        """Mirrors the scenario above but with a single student in a shared
        ("mixed") room rather than two in a "friends" one: cancelling the
        only occupant leaves the room with zero users, which is as useless
        as the room never having existed — it must be deleted outright
        (same as the existing occupants_per_room == 1 case already does),
        not left behind still counting against available_rooms."""
        location_resp = admin_client.post(
            LOCATIONS_URL, make_location_payload(name="Hotel Airone"), format="json",
        )
        assert location_resp.status_code == http_status.HTTP_201_CREATED, location_resp.data
        location_id = location_resp.data["id"]

        event_type_resp = admin_client.post(
            EVENT_TYPES_URL, make_event_type_payload(), format="json",
        )
        assert event_type_resp.status_code == http_status.HTTP_201_CREATED, event_type_resp.data
        event_type_id = event_type_resp.data["id"]

        room_resp = admin_client.post(
            ROOMS_URL, {"name": "Main Hall", "capacity": 50, "location_id": location_id}, format="json",
        )
        assert room_resp.status_code == http_status.HTTP_201_CREATED, room_resp.data
        room_id = room_resp.data["id"]

        membership_resp = admin_client.post(
            MEMBERSHIPS_URL, {"name": "Festival Plan", "max_events": 1}, format="json",
        )
        assert membership_resp.status_code == http_status.HTTP_201_CREATED, membership_resp.data
        membership_id = membership_resp.data["id"]

        now = timezone.now()
        child_start = now + timedelta(hours=1)
        child_resp = admin_client.post(
            EVENTS_URL,
            {
                "name": "Lindy Hop Class", "event_type_id": event_type_id, "type": "members",
                "room_id": room_id, "start_date": child_start.isoformat(),
                "end_date": (child_start + timedelta(hours=1)).isoformat(),
                "duration": 60, "capacity": 50,
            },
            format="json",
        )
        assert child_resp.status_code == http_status.HTTP_201_CREATED, child_resp.data
        child_id = child_resp.data["id"]

        festival_start = now - timedelta(days=1)
        festival_resp = admin_client.post(
            EVENTS_URL,
            {
                "name": "Summer Festival", "event_type_id": event_type_id, "type": "members",
                "room_id": room_id, "start_date": festival_start.isoformat(),
                "end_date": (festival_start + timedelta(days=10)).isoformat(),
                "duration": 60, "capacity": 100,
                "multi_events": True, "free": True,
                "event_ids": [child_id],
                "membership_ids": [membership_id],
            },
            format="json",
        )
        assert festival_resp.status_code == http_status.HTTP_201_CREATED, festival_resp.data
        festival_id = festival_resp.data["id"]

        accommodation_resp = admin_client.post(
            ACCOMMODATION_TYPES_URL,
            {
                "extra_item": {
                    "name": "Double Room", "name_it": "Doppia", "name_en": "Double", "value": 100,
                },
                "location_id": location_id, "occupants_per_room": 2, "available_rooms": 5,
            },
            format="json",
        )
        assert accommodation_resp.status_code == http_status.HTTP_201_CREATED, accommodation_resp.data
        accommodation_extra_item_id = accommodation_resp.data["extra_item"]["id"]

        attach_resp = admin_client.patch(
            f"{EVENTS_URL}{festival_id}/",
            {"available_extra_item_ids": [accommodation_extra_item_id]},
            format="json",
        )
        assert attach_resp.status_code == http_status.HTTP_200_OK, attach_resp.data

        student_a, client_a = make_student("student-a@bounce.com")

        booking_a_resp = client_a.post(
            BOOK_FREE_FESTIVAL_URL,
            {
                "membership_id": membership_id, "event_id": festival_id,
                "event_ids": [
                    {"event_id": child_id, "role_id": None, "partner_id": None},
                ],
                "accommodation": {
                    "event_id": festival_id, "extra_item_id": accommodation_extra_item_id,
                    "type": "mixed",
                },
            },
            format="json",
        )
        assert booking_a_resp.status_code == http_status.HTTP_201_CREATED, booking_a_resp.data
        contribution_a_id = booking_a_resp.data["id"]

        room = AccommodationRoom.objects.get(extra_item_id=accommodation_extra_item_id, event_id=festival_id)
        assert list(room.users.all()) == [student_a]

        response = admin_client.post(CANCEL_URL.format(contribution_a_id))
        assert response.status_code == http_status.HTTP_204_NO_CONTENT, response.data

        assert not AccommodationRoom.objects.filter(id=room.id).exists()
