"""
Case 4 (free-choice festival) with an accommodation extra item: the student
can optionally ask for accommodation alongside their chosen classes, via an
`accommodation` object validated by AccommodationSelectionSerializer
(extra_item/event/type/roommate_emails — see test_accommodation_selection.py).

This always bills the extra item (adds it to contribution.extra_items), and
also assigns a room immediately:
- single-occupancy (occupants_per_room=1 — e.g. "Singola"): no one to share
  with, so the student is simply the room's sole occupant.
- mixed/male/female, occupancy > 1: joins an existing room of that same
  type for this extra_item/event that still has a free bed, or creates a
  new one if every existing room is full (or none exist yet) —
  respecting the type's available_rooms cap, same as the admin-created
  path.
- friends: always creates a brand new room (never joins another group's)
  with the student and every validated roommate — only overall room
  availability (available_rooms) is checked.
If no room is or can be made available, the whole registration is
rejected (400) before any Contribution is created.
"""
import threading
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APIClient

from booking.models import AccommodationRoom, AccommodationType, AccomodationRoomType, Booking, Contribution, ExtraItem
from booking.serializers import AccommodationSelectionSerializer
from event.models import Event, EventType, Location
from membership.models import Membership
from users.models import User
from utils.mock_event import make_event_payload
from utils.mock_event_type import make_event_type_payload
from utils.mock_location import make_location_payload

pytestmark = pytest.mark.django_db

LIST_URL = "/api/booking/my-memberships/book-free-festival/"


# ── Helpers (mirrors test_free_festival_booking.py) ───────────────────────────

def make_event(event_type, start_date, capacity=None):
    payload = make_event_payload(event_type_id=event_type.pk)
    return Event.objects.create(
        name=payload["name"],
        status=payload["status"],
        event_type=event_type,
        type=payload["type"],
        room_id=payload["room_id"],
        start_date=start_date,
        end_date=start_date + timedelta(minutes=90),
        duration=90,
        capacity=capacity if capacity is not None else payload["capacity"],
    )


def make_free_festival(membership, n_children=1):
    event_type = EventType.objects.create(**make_event_type_payload())
    now = timezone.now()
    festival = make_event(event_type, now - timedelta(days=1))
    festival.multi_events = True
    festival.free = True
    festival.save()
    festival.memberships.add(membership)
    children = [
        make_event(event_type, now + timedelta(hours=i + 1))
        for i in range(n_children)
    ]
    festival.events.set(children)
    return festival, children


def make_membership(max_events, **overrides):
    defaults = {"name": "Festival Plan", "contribution": 50, "max_events": max_events, "duration": 0}
    defaults.update(overrides)
    return Membership.objects.create(**defaults)


def entry(event, role_id=None, partner_id=None):
    return {"event_id": event.id, "role_id": role_id, "partner_id": partner_id}


def make_accommodation_extra_item(event, location):
    extra_item = ExtraItem.objects.create(
        name='Airone Triple', name_it='Airone Tripla', name_en='Airone Triple', value=120,
    )
    AccommodationType.objects.create(
        extra_item=extra_item, location=location, occupants_per_room=3, available_rooms=5,
    )
    event.available_extra_items.add(extra_item)
    return extra_item


def make_single_occupancy_extra_item(event, location, available_rooms=5):
    extra_item = ExtraItem.objects.create(
        name='Singola', name_it='Singola', name_en='Single', value=60,
    )
    AccommodationType.objects.create(
        extra_item=extra_item, location=location, occupants_per_room=1, available_rooms=available_rooms,
    )
    event.available_extra_items.add(extra_item)
    return extra_item


def make_mixed_accommodation_extra_item(event, location, occupants_per_room=3, available_rooms=2):
    extra_item = ExtraItem.objects.create(
        name='Falco Triple', name_it='Falco Tripla', name_en='Falco Triple', value=100,
    )
    AccommodationType.objects.create(
        extra_item=extra_item, location=location,
        occupants_per_room=occupants_per_room, available_rooms=available_rooms,
    )
    event.available_extra_items.add(extra_item)
    return extra_item


def make_student(email):
    return User.objects.create_user(email=email, password='StrongPass123!', is_active=True)


# ── Tests ──────────────────────────────────────────────────────────────────

class TestFreeFestivalAccommodation:
    def test_accommodation_is_optional(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get()
        assert contribution.extra_items.count() == 0

    def test_valid_accommodation_bills_the_extra_item(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert list(contribution.extra_items.all()) == [extra_item]

    def test_single_occupancy_accommodation_creates_room_with_user(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1, contribution=50)
        festival, children = make_free_festival(m)
        extra_item = make_single_occupancy_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        room = AccommodationRoom.objects.get(extra_item=extra_item, event=festival)
        assert list(room.users.all()) == [student_user]

    def test_single_occupancy_accommodation_contribution_total_includes_extra_item_value(
        self, student_client, student_user, world_data,
    ):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1, contribution=50)
        festival, children = make_free_festival(m)
        extra_item = make_single_occupancy_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert contribution.discounted_amount == Decimal('50') + extra_item.value

    def test_mixed_room_joins_existing_partially_occupied_room(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.MIXED,
        )
        existing_room.users.add(make_student('already-in-room@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1
        existing_room.refresh_from_db()
        assert student_user in existing_room.users.all()

    def test_mixed_room_creates_new_room_when_none_exist(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        room = AccommodationRoom.objects.get(extra_item=extra_item, event=festival)
        assert room.type == AccomodationRoomType.MIXED
        assert list(room.users.all()) == [student_user]

    def test_mixed_room_creates_new_room_when_existing_ones_are_full(
        self, student_client, student_user, world_data,
    ):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=2, available_rooms=2,
        )
        full_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.MIXED,
        )
        full_room.users.add(make_student('full1@bounce.com'), make_student('full2@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 2
        new_room = AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).exclude(
            pk=full_room.pk,
        ).get()
        assert list(new_room.users.all()) == [student_user]

    def test_mixed_room_joins_partial_room_even_when_total_rooms_exceed_cap(
        self, student_client, student_user, world_data,
    ):
        """available_rooms caps how many AccommodationRoom rows can ever
        exist for the extra_item (shared across every room type) — but that
        cap should only ever gate *creating a new room*. A request that can
        join an already-existing, same-type room with a free bed must
        succeed regardless of how many rooms (of any type, full or not)
        already exist, even past the nominal cap."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        # available_rooms is enforced unconditionally by AccommodationRoom's
        # own save() on every single creation (see models.py), so it has to
        # stay generous while this fixture's 4 rooms are being created, then
        # get lowered on the already-saved AccommodationType afterwards —
        # simulating a cap that's since become too low for rooms that
        # already exist, same as what's being tested here.
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=2, available_rooms=10,
        )
        for i in range(3):
            full_room = AccommodationRoom.objects.create(
                extra_item=extra_item, event=festival, type=AccomodationRoomType.FEMALE,
            )
            full_room.users.add(make_student(f'full{i}a@bounce.com'), make_student(f'full{i}b@bounce.com'))
        partial_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.MIXED,
        )
        partial_room.users.add(make_student('already-in-room@bounce.com'))
        assert AccommodationRoom.objects.filter(extra_item=extra_item).count() == 4
        AccommodationType.objects.filter(extra_item=extra_item).update(available_rooms=2)
        extra_item.accommodation_type.refresh_from_db()
        assert AccommodationRoom.objects.filter(extra_item=extra_item).count() >= extra_item.accommodation_type.available_rooms

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 4
        partial_room.refresh_from_db()
        assert student_user in partial_room.users.all()

    def test_female_room_joins_existing_partially_occupied_room(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FEMALE,
        )
        existing_room.users.add(make_student('already-in-room@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FEMALE,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1
        existing_room.refresh_from_db()
        assert student_user in existing_room.users.all()

    def test_female_room_creates_new_room_when_none_exist(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FEMALE,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        room = AccommodationRoom.objects.get(extra_item=extra_item, event=festival)
        assert room.type == AccomodationRoomType.FEMALE
        assert list(room.users.all()) == [student_user]

    def test_female_room_raises_error_when_no_rooms_available(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=2, available_rooms=1,
        )
        full_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FEMALE,
        )
        full_room.users.add(make_student('full1@bounce.com'), make_student('full2@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FEMALE,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST, response.data
        assert Contribution.objects.count() == 0
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1

    def test_male_room_joins_existing_partially_occupied_room(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.MALE,
        )
        existing_room.users.add(make_student('already-in-room@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MALE,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1
        existing_room.refresh_from_db()
        assert student_user in existing_room.users.all()

    def test_male_room_creates_new_room_when_none_exist(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MALE,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        room = AccommodationRoom.objects.get(extra_item=extra_item, event=festival)
        assert room.type == AccomodationRoomType.MALE
        assert list(room.users.all()) == [student_user]

    def test_male_room_raises_error_when_no_rooms_available(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=2, available_rooms=1,
        )
        full_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.MALE,
        )
        full_room.users.add(make_student('full1@bounce.com'), make_student('full2@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MALE,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST, response.data
        assert Contribution.objects.count() == 0
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1

    def test_accommodation_extra_item_not_on_event_rejected(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        other_festival, _ = make_free_festival(make_membership(max_events=1))
        extra_item = make_accommodation_extra_item(other_festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.MIXED,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_friends_room_without_roommates_rejected(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS,
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_friends_room_rejects_self_as_roommate(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [student_user.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_friends_room_rejects_roommate_already_seated_elsewhere(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)
        roommate = User.objects.create_user(
            email='seated-roommate@bounce.com', password='StrongPass123!', is_active=True,
        )
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FRIENDS,
        )
        existing_room.users.add(roommate)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [roommate.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_friends_room_rejects_roommate_who_already_booked_the_event(
        self, student_client, student_user, partner_client, partner_user, world_data,
    ):
        """A roommate is only ever seated in room.users at naming time — no
        accommodation extra_item is ever added to THEIR contribution (only
        the booker's, see test_valid_accommodation_bills_the_extra_item).
        That's fine when the roommate hasn't registered for this event yet:
        they're expected to book later themselves, at which point their own
        accommodation choice bills them properly and joins this same room
        (see FreeFestivalContributionSerializer.create()'s "existing_room"
        branch). But if they already have a Contribution for this event,
        there's no "later" left for that to happen — naming them would
        just seat them with nothing ever billing their share, so it's
        rejected outright instead."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        partner_response = partner_client.post(
            "/api/booking/my-memberships/book-free-festival/",
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )
        assert partner_response.status_code == http_status.HTTP_201_CREATED, partner_response.data

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [partner_user.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.filter(user=student_user).count() == 0
        assert AccommodationRoom.objects.filter(event=festival).count() == 0

    def test_friends_room_rejects_too_many_roommates_for_capacity(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        # occupants_per_room=3 (see make_accommodation_extra_item) — fits
        # the booker plus 2 roommates, not 3.
        extra_item = make_accommodation_extra_item(festival, location)
        roommates = [
            User.objects.create_user(email=f'over{i}@bounce.com', password='StrongPass123!', is_active=True)
            for i in range(3)
        ]

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS,
                    "roommate_emails": [r.email for r in roommates],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_friends_room_with_valid_roommate_succeeds(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!', is_active=True,
        )
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [roommate.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert list(contribution.extra_items.all()) == [extra_item]

    def test_friends_room_notifies_each_named_roommate_by_email(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!', is_active=True,
        )
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [roommate.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert any(roommate.email in e.to for e in mail.outbox)

    def test_friends_room_creates_new_room_with_all_roommates(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!', is_active=True,
        )
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [roommate.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        room = AccommodationRoom.objects.get(extra_item=extra_item, event=festival)
        assert room.type == AccomodationRoomType.FRIENDS
        assert set(room.users.all()) == {student_user, roommate}

    def test_friends_room_each_request_creates_its_own_new_room(self, student_client, student_user, world_data):
        """Friends never join someone else's room, even if it has free beds —
        only availability (room count vs available_rooms) is checked."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!', is_active=True,
        )
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)
        other_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FRIENDS,
        )
        other_room.users.add(make_student('other-friend@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [roommate.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 2
        new_room = AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).exclude(
            pk=other_room.pk,
        ).get()
        assert set(new_room.users.all()) == {student_user, roommate}

    def test_friends_room_raises_error_when_no_rooms_available(self, student_client, student_user, world_data):
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!', is_active=True,
        )
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=3, available_rooms=1,
        )
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FRIENDS,
        )
        existing_room.users.add(make_student('already-in-room@bounce.com'))

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [roommate.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST, response.data
        assert Contribution.objects.count() == 0
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1

    @pytest.mark.django_db(transaction=True)
    def test_concurrent_friends_room_requests_cannot_double_seat_same_roommate(self, world_data):
        """validate()'s "already assigned to a room" check and create()'s
        actual room-creation/users.add() are not atomic with each other —
        two requests naming the same not-yet-seated roommate can each pass
        validate() before either commits, then both create a room and add
        that roommate, seating them in two rooms for the same event."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=3, available_rooms=5,
        )
        submitter_a = make_student('submitter-a@bounce.com')
        submitter_b = make_student('submitter-b@bounce.com')
        target_roommate = make_student('target-roommate@bounce.com')

        def make_client(user):
            client = APIClient()
            client.force_authenticate(user=user)
            return client

        def payload():
            return {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [target_roommate.email],
                },
            }

        barrier = threading.Barrier(2)
        original_validate = AccommodationSelectionSerializer.validate

        def validate_then_wait(self, attrs):
            result = original_validate(self, attrs)
            barrier.wait(timeout=5)
            return result

        results = {}

        def run(key, user):
            results[key] = make_client(user).post(LIST_URL, payload(), format="json")

        with patch.object(AccommodationSelectionSerializer, 'validate', validate_then_wait):
            thread_a = threading.Thread(target=run, args=("a", submitter_a))
            thread_b = threading.Thread(target=run, args=("b", submitter_b))
            thread_a.start()
            thread_b.start()
            thread_a.join()
            thread_b.join()

        statuses = {results["a"].status_code, results["b"].status_code}
        # Exactly one request should win the race and succeed; the other
        # must be cleanly rejected (not silently succeed and double-seat
        # target_roommate).
        assert statuses == {http_status.HTTP_201_CREATED, http_status.HTTP_400_BAD_REQUEST}, (
            results["a"].status_code, results["a"].data, results["b"].status_code, results["b"].data,
        )
        rooms_with_target = AccommodationRoom.objects.filter(
            extra_item=extra_item, event=festival, users=target_roommate,
        )
        assert rooms_with_target.count() == 1, (
            "target_roommate ended up seated in more than one friends room "
            f"for the same event: {list(rooms_with_target.values_list('id', flat=True))}"
        )
        assert Contribution.objects.count() == 1

    def test_friends_room_resubmission_by_already_seated_roommate_joins_existing_room(
        self, student_client, student_user, world_data,
    ):
        """student_user was added to a friends room by someone else's
        earlier registration (room.users.add() in create()) before ever
        registering themselves — their own registration must join that
        same room, not create a second one."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(festival, location, occupants_per_room=3)
        other_friend = make_student('friend@bounce.com')
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FRIENDS,
        )
        existing_room.users.add(other_friend, student_user)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [other_friend.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1
        existing_room.refresh_from_db()
        assert set(existing_room.users.all()) == {other_friend, student_user}

    def test_friends_room_resubmission_by_already_seated_roommate_skips_capacity_check(
        self, student_client, student_user, world_data,
    ):
        """Same as above, but available_rooms is already fully used by the
        one room student_user is already in — that must not block their
        own registration, since no new room is needed."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_mixed_accommodation_extra_item(
            festival, location, occupants_per_room=3, available_rooms=1,
        )
        other_friend = make_student('friend@bounce.com')
        existing_room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=festival, type=AccomodationRoomType.FRIENDS,
        )
        existing_room.users.add(other_friend, student_user)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [other_friend.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1

    def test_friends_room_resubmission_naming_the_original_booker_joins_existing_room(
        self, student_client, student_user, partner_client, partner_user, world_data,
    ):
        """Mirrors the real flow end to end, unlike the two resubmission
        tests above (which seat both users directly via
        AccommodationRoom.objects.create(), so neither ever has a
        Contribution): partner_user registers first and names student_user
        as a friends roommate, which bills partner_user's own contribution
        and seats student_user too (unbilled so far — see create()'s
        "friends" branch). The frontend then pre-fills student_user's own
        accommodation step with that same room's occupants (see
        FestivalSchedulePage's accommodation_assignment handling), so
        student_user's own registration re-submits roommate_emails
        containing partner_user — who, by now, already has a Contribution
        for this event. That must still join the existing room (and bill
        student_user), not be rejected as if student_user were naming a
        stranger who already booked without a room (see
        test_friends_room_rejects_roommate_who_already_booked_the_event) —
        partner_user isn't "without a room" at all, they're the one who
        made it."""
        location = Location.objects.create(**make_location_payload(name='Hotel Airone'))
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_accommodation_extra_item(festival, location)

        partner_response = partner_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [student_user.email],
                },
            },
            format="json",
        )
        assert partner_response.status_code == http_status.HTTP_201_CREATED, partner_response.data
        room = AccommodationRoom.objects.get(extra_item=extra_item, event=festival)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "accommodation": {
                    "event_id": festival.id, "extra_item_id": extra_item.id,
                    "type": AccomodationRoomType.FRIENDS, "roommate_emails": [partner_user.email],
                },
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        assert AccommodationRoom.objects.filter(extra_item=extra_item, event=festival).count() == 1
        student_contribution = Contribution.objects.get(user=student_user)
        assert list(student_contribution.extra_items.all()) == [extra_item]
        room.refresh_from_db()
        assert set(room.users.all()) == {student_user, partner_user}
