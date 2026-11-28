"""
GET /api/events/events/<id>/detail/ — tells the frontend up front whether
the logged-in student needs to be billed an ACSI membership for this event
(no card, or theirs expires before the event), so it can be shown as a
fixed, non-removable line item instead of only surfacing after the booking
is submitted (see booking.service.maybe_add_acsi_extra_item_for_free_festival,
which actually bills it at creation time, and user_requires_acsi/
acsi_extra_item_for_event, shared by both).

The ACSI ExtraItem to bill is picked by year: whichever one contains
"ACSI" in its name and expires 31/12 of the event's own year — ACSI cards
are reissued annually, a new ExtraItem each year.
"""
from datetime import timedelta
from dateutil.relativedelta import relativedelta

import pytest
from django.utils import timezone

from booking.models import ExtraItem
from event.models import Event, EventType, Status
from utils.mock_event import make_event_payload
from utils.mock_event_type import make_event_type_payload

pytestmark = pytest.mark.django_db


def make_event(event_type, start_date):
    payload = make_event_payload(event_type_id=event_type.pk)
    return Event.objects.create(
        name=payload["name"],
        status=Status.PUBLISHED,
        event_type=event_type,
        type=payload["type"],
        room_id=payload["room_id"],
        start_date=start_date,
        end_date=start_date + timedelta(minutes=90),
        duration=90,
        capacity=payload["capacity"],
    )


def make_festival(frequency="single", start_date=None):
    event_type = EventType.objects.create(**make_event_type_payload(frequency=frequency))
    return make_event(event_type, start_date or timezone.now())


def make_acsi_extra_item_for_year(year, name="ACSI Membership", value=5):
    return ExtraItem.objects.create(
        name=name, name_it=name, name_en=name, value=value,
        expiration_date=timezone.datetime(year, 12, 31, tzinfo=timezone.get_current_timezone()),
    )


def detail_url(pk):
    return f"/api/events/events/{pk}/detail/"


def test_required_acsi_extra_item_is_null_when_card_is_valid(student_client, student_user, world_data):
    festival = make_festival()
    student_user.acsi = True
    student_user.acsi_starting_date = timezone.now().date()
    student_user.save()

    response = student_client.get(detail_url(festival.id))

    assert response.status_code == 200
    assert response.data["required_acsi_extra_item"] is None


def test_required_acsi_extra_item_set_when_no_card(student_client, student_user, world_data):
    festival = make_festival()
    acsi_item = make_acsi_extra_item_for_year(festival.start_date.year)

    response = student_client.get(detail_url(festival.id))

    assert response.status_code == 200
    assert response.data["required_acsi_extra_item"]["id"] == acsi_item.id


def test_required_acsi_extra_item_set_when_card_expires_before_event(student_client, student_user, world_data):
    festival = make_festival()
    acsi_item = make_acsi_extra_item_for_year(festival.start_date.year)
    student_user.acsi = True
    student_user.acsi_starting_date = (timezone.now() - relativedelta(years=2)).date()
    student_user.save()

    response = student_client.get(detail_url(festival.id))

    assert response.status_code == 200
    assert response.data["required_acsi_extra_item"]["id"] == acsi_item.id


def test_required_acsi_extra_item_picks_the_matching_year(student_client, student_user, world_data):
    festival = make_festival()
    other_year_item = make_acsi_extra_item_for_year(festival.start_date.year - 1, name="ACSI Membership Old")
    this_year_item = make_acsi_extra_item_for_year(festival.start_date.year, name="ACSI Membership")

    response = student_client.get(detail_url(festival.id))

    assert response.status_code == 200
    assert response.data["required_acsi_extra_item"]["id"] == this_year_item.id


def test_required_acsi_extra_item_is_null_for_weekly_course(student_client, student_user, world_data):
    festival = make_festival(frequency="weekly")
    make_acsi_extra_item_for_year(festival.start_date.year)

    response = student_client.get(detail_url(festival.id))

    assert response.status_code == 200
    assert response.data["required_acsi_extra_item"] is None


def test_required_acsi_extra_item_is_null_for_anonymous_request(world_data):
    from rest_framework.test import APIClient
    festival = make_festival()
    make_acsi_extra_item_for_year(festival.start_date.year)

    response = APIClient().get(detail_url(festival.id))

    assert response.status_code == 200
    assert response.data["required_acsi_extra_item"] is None
