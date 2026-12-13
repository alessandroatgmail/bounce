"""
Case 4 (free-choice festival) with a t-shirt extra item: the student can
optionally request a t-shirt alongside their chosen classes, via a `tshirt`
object validated by TShirtSelectionSerializer (event_id/extra_item_id —
no room type/roommates, unlike accommodation, since each catalog entry is
already one specific size/gender/color variant).

This bills the extra item (adds it to contribution.extra_items) and creates
a TShirtCollection tracking row (collect defaults to False), the same way
an admin adding a t-shirt via ContributionSerializer does.
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework import status as http_status

from booking.models import Contribution, ExtraItem, TShirtCollection, TShirtType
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


def make_tshirt_extra_item(event, name="Festival Tee", value=15):
    extra_item = ExtraItem.objects.create(name=name, name_it=name, name_en=name, value=value)
    TShirtType.objects.create(extra_item=extra_item, size="M", gender="unisex", color="Black")
    event.available_extra_items.add(extra_item)
    return extra_item


class TestFreeFestivalTShirt:
    def test_tshirt_is_optional(self, student_client, student_user, world_data):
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

    def test_valid_tshirt_bills_the_extra_item(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_tshirt_extra_item(festival)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "tshirt": {"event_id": festival.id, "extra_item_id": extra_item.id},
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert list(contribution.extra_items.all()) == [extra_item]

    def test_tshirt_creates_tshirt_collection_record(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = make_tshirt_extra_item(festival)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "tshirt": {"event_id": festival.id, "extra_item_id": extra_item.id},
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        collection = TShirtCollection.objects.get(contribution=contribution, tshirt=extra_item.tshirt_type)
        assert collection.collect is False
        assert collection.date_collect is None

    def test_tshirt_contribution_total_includes_extra_item_value(self, student_client, student_user, world_data):
        m = make_membership(max_events=1, contribution=50)
        festival, children = make_free_festival(m)
        extra_item = make_tshirt_extra_item(festival, value=15)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "tshirt": {"event_id": festival.id, "extra_item_id": extra_item.id},
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED, response.data
        contribution = Contribution.objects.get()
        assert contribution.discounted_amount == Decimal('50') + extra_item.value

    def test_tshirt_not_available_for_event_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        # Not added to festival.available_extra_items.
        extra_item = ExtraItem.objects.create(name="Tee", name_it="Tee", name_en="Tee", value=15)
        TShirtType.objects.create(extra_item=extra_item, size="M", gender="unisex", color="Black")

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "tshirt": {"event_id": festival.id, "extra_item_id": extra_item.id},
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_non_tshirt_extra_item_rejected(self, student_client, student_user, world_data):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m)
        extra_item = ExtraItem.objects.create(name="ACSI", name_it="ACSI", name_en="ACSI", value=5)
        festival.available_extra_items.add(extra_item)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])],
                "tshirt": {"event_id": festival.id, "extra_item_id": extra_item.id},
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0
