"""
Case 4 (free-choice festival): unless the student already holds an ACSI
card valid on the festival's start date, the matching year's ACSI
membership ExtraItem is billed automatically — the student never gets a
choice about it (see service.maybe_add_acsi_extra_item_for_free_festival).
Weekly courses are exempt, same as the other booking paths, but a festival
is never weekly in practice.

The ExtraItem picked is the one containing "ACSI" in its name whose
expiration_date is 31/12 of the festival's own year (ACSI cards are
reissued annually) — see service.acsi_extra_item_for_event.
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta
from django.utils import timezone
from rest_framework import status as http_status

from booking.models import Contribution, ExtraItem
from event.models import Event, EventType
from membership.models import Membership
from utils.mock_event import make_event_payload
from utils.mock_event_type import make_event_type_payload

pytestmark = pytest.mark.django_db

LIST_URL = "/api/booking/my-memberships/book-free-festival/"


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


def make_free_festival(membership, n_children=1, frequency="single"):
    event_type = EventType.objects.create(**make_event_type_payload(frequency=frequency))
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


def make_acsi_extra_item_for_year(year, name="ACSI Membership", value=5):
    return ExtraItem.objects.create(
        name=name, name_it=name, name_en=name, value=value,
        expiration_date=timezone.datetime(year, 12, 31, tzinfo=timezone.get_current_timezone()),
    )


class TestFreeFestivalAcsi:
    def test_no_card_bills_the_matching_year_acsi_item(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        acsi_item = make_acsi_extra_item_for_year(festival.start_date.year)

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert acsi_item in contribution.extra_items.all()

    def test_expired_card_bills_the_acsi_item(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        acsi_item = make_acsi_extra_item_for_year(festival.start_date.year)
        student_user.acsi = True
        student_user.acsi_starting_date = (timezone.now() - relativedelta(years=2)).date()
        student_user.save()

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert acsi_item in contribution.extra_items.all()

    def test_valid_card_does_not_bill_acsi_item(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        make_acsi_extra_item_for_year(festival.start_date.year)
        student_user.acsi = True
        student_user.acsi_starting_date = timezone.now().date()
        student_user.save()

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert contribution.extra_items.count() == 0

    def test_acsi_item_value_included_in_total(self, student_client, student_user, world_data):
        m = make_membership(max_events=1, contribution=50)
        festival, children = make_free_festival(m)
        acsi_item = make_acsi_extra_item_for_year(festival.start_date.year, value=5)

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert contribution.discounted_amount == Decimal('50') + acsi_item.value

    def test_wrong_year_acsi_item_is_not_billed(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        other_year_item = make_acsi_extra_item_for_year(festival.start_date.year - 1, name="ACSI Membership Old")

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert other_year_item not in contribution.extra_items.all()

    def test_weekly_frequency_does_not_bill_acsi_item(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, frequency="weekly")
        make_acsi_extra_item_for_year(festival.start_date.year)

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert contribution.extra_items.count() == 0
