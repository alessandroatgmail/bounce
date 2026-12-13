"""
Admin add/remove of a free-choice festival's chosen child events on an
existing Contribution, via PATCH /api/booking/contributions/<id>/ — backs
the FestivalManagePage "Prenotazioni" detail card's edit mode.

Unlike a plain single-event contribution, a free festival's chosen
classes live as individual Booking rows (see
FreeFestivalContributionSerializer.create()), not just the
Contribution.events M2M — so editing event_ids here must keep both in
sync (see ContributionSerializer.update()).

Admin is also exempt from _validate_membership_events for this case —
that check assumes `events` holds just the one thing being booked, which
doesn't hold for a free festival (festival + every chosen child class),
and admin editing this is a deliberate override, not a fresh booking (see
ContributionSerializer.validate()). The existing admin "Membership rule
validation" tests in test_contribution.py cover every other contribution
kind, where that check still applies — this file only exercises the
free-festival exemption.
"""
import pytest
from datetime import timedelta
from django.utils import timezone
from rest_framework import status as http_status

from booking.models import Booking, BookingStatus, Contribution
from event.models import Event, EventType
from membership.models import Membership
from utils.mock_event import make_event_payload
from utils.mock_event_type import make_event_type_payload

pytestmark = pytest.mark.django_db

CONTRIBUTIONS_URL = "/api/booking/contributions/"
BOOK_FREE_FESTIVAL_URL = "/api/booking/my-memberships/book-free-festival/"


def detail_url(pk):
    return f"{CONTRIBUTIONS_URL}{pk}/"


def make_event(event_type, start_date, capacity=None):
    payload = make_event_payload(event_type_id=event_type.pk)
    return Event.objects.create(
        name=payload["name"], status=payload["status"], event_type=event_type,
        type=payload["type"], room_id=payload["room_id"],
        start_date=start_date, end_date=start_date + timedelta(minutes=90), duration=90,
        capacity=capacity if capacity is not None else payload["capacity"],
    )


def make_free_festival(membership, n_children=3, child_capacity=None):
    event_type = EventType.objects.create(**make_event_type_payload())
    now = timezone.now()
    festival = make_event(event_type, now - timedelta(days=1))
    festival.multi_events = True
    festival.free = True
    festival.save()
    festival.memberships.add(membership)
    children = [
        make_event(event_type, now + timedelta(hours=i + 1), capacity=child_capacity)
        for i in range(n_children)
    ]
    festival.events.set(children)
    return festival, children


def make_membership(max_events, **overrides):
    defaults = {"name": "Festival Plan", "contribution": 50, "max_events": max_events, "duration": 0}
    defaults.update(overrides)
    return Membership.objects.create(**defaults)


def register_for_children(client, membership, festival, children):
    return client.post(
        BOOK_FREE_FESTIVAL_URL,
        {
            "membership_id": membership.pk, "event_id": festival.id,
            "event_ids": [{"event_id": c.id, "role_id": None, "partner_id": None} for c in children],
        },
        format="json",
    )


class TestAdminAddsAFreeFestivalChildEvent:
    def test_adding_a_child_event_creates_a_booking_and_updates_the_contribution(
        self, student_client, student_user, admin_client, world_data,
    ):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=2)
        setup = register_for_children(student_client, m, festival, [children[0]])
        assert setup.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(user=student_user)
        assert not Booking.objects.filter(user=student_user, event=children[1]).exists()

        event_ids = list(contribution.events.values_list("id", flat=True)) + [children[1].id]
        response = admin_client.patch(
            detail_url(contribution.pk), {"event_ids": event_ids}, format="json",
        )

        assert response.status_code == http_status.HTTP_200_OK, response.data
        booking = Booking.objects.get(user=student_user, event=children[1])
        assert booking.contribution_id == contribution.pk
        assert booking.status == BookingStatus.ACCEPTED
        assert children[1] in contribution.events.all()
        # The original chosen class is untouched.
        assert Booking.objects.filter(user=student_user, event=children[0]).exists()

    def test_adding_a_full_child_event_creates_a_waiting_booking(
        self, student_client, student_user, partner_client, partner_user, admin_client, world_data,
    ):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=2, child_capacity=1)

        # Fill children[1]'s one and only slot with a different student.
        other = register_for_children(partner_client, m, festival, [children[1]])
        assert other.status_code == http_status.HTTP_201_CREATED

        setup = register_for_children(student_client, m, festival, [children[0]])
        assert setup.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(user=student_user)

        event_ids = list(contribution.events.values_list("id", flat=True)) + [children[1].id]
        response = admin_client.patch(
            detail_url(contribution.pk), {"event_ids": event_ids}, format="json",
        )

        assert response.status_code == http_status.HTTP_200_OK, response.data
        booking = Booking.objects.get(user=student_user, event=children[1])
        assert booking.status == BookingStatus.WAITING

    def test_adding_a_child_event_beyond_the_plan_limit_is_not_blocked(
        self, student_client, student_user, admin_client, world_data,
    ):
        """Admin is a deliberate override, not a fresh booking — adding a
        class beyond the student's own plan limit is allowed (same
        anomaly-left-to-admin philosophy as the free-festival booking
        endpoint itself)."""
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=2)
        setup = register_for_children(student_client, m, festival, [children[0]])
        assert setup.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(user=student_user)

        event_ids = list(contribution.events.values_list("id", flat=True)) + [children[1].id]
        response = admin_client.patch(
            detail_url(contribution.pk), {"event_ids": event_ids}, format="json",
        )

        assert response.status_code == http_status.HTTP_200_OK, response.data

    def test_removing_a_child_event_deletes_its_booking(
        self, student_client, student_user, admin_client, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        setup = register_for_children(student_client, m, festival, children)
        assert setup.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(user=student_user)
        assert Booking.objects.filter(user=student_user, event=children[1]).exists()

        event_ids = [
            e for e in contribution.events.values_list("id", flat=True) if e != children[1].id
        ]
        response = admin_client.patch(
            detail_url(contribution.pk), {"event_ids": event_ids}, format="json",
        )

        assert response.status_code == http_status.HTTP_200_OK, response.data
        assert not Booking.objects.filter(user=student_user, event=children[1]).exists()
        assert children[1] not in contribution.events.all()
        # The other chosen class is untouched.
        assert Booking.objects.filter(user=student_user, event=children[0]).exists()

    def test_unrelated_field_update_is_not_blocked_by_membership_rules(
        self, student_client, student_user, admin_client, world_data,
    ):
        """Regression: a free festival's Contribution.events holds the
        parent plus every chosen child, which previously tripped
        _validate_membership_events's type/max-events rule check on ANY
        edit — even one that doesn't touch event_ids at all."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        setup = register_for_children(student_client, m, festival, children)
        assert setup.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(user=student_user)

        response = admin_client.patch(
            detail_url(contribution.pk), {"notes": "called to confirm"}, format="json",
        )

        assert response.status_code == http_status.HTTP_200_OK, response.data
