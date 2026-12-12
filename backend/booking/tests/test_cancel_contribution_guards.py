"""
Guard rails on the admin "cancel contribution" endpoint
(`POST /api/booking/contributions/<id>/cancel/`), separate from
`test_cancel_contribution_full_flow.py`'s end-to-end happy path:
- only an admin may call it
- only a free-choice festival contribution (multi_events and free) may be
  cancelled through it — the cleanup logic was built and tested against
  that shape only
- `delete_contribution` (the permanent-delete half of the endpoint) only
  ever runs on a contribution that's already CANCELLED
"""
from datetime import timedelta

import pytest
from django.utils import timezone

from booking.models import Contribution, ContributionStatus
from booking.service import delete_contribution
from event.models import Event
from utils.mock_event import make_event_payload

pytestmark = pytest.mark.django_db

CANCEL_URL = "/api/booking/contributions/{}/cancel/"


def make_event(**overrides):
    payload = make_event_payload()
    payload.update(overrides)
    return Event.objects.create(
        name=payload["name"],
        status=payload["status"],
        event_type_id=payload["event_type_id"],
        type=payload["type"],
        level_id=payload["level_id"],
        room_id=payload["room_id"],
        start_date=timezone.now() + timedelta(days=30),
        end_date=timezone.now() + timedelta(days=30, hours=2),
        duration=120,
        capacity=payload["capacity"],
        multi_events=payload.get("multi_events", False),
        free=payload.get("free", False),
    )


def make_contribution(user, event, status=ContributionStatus.ACCEPTED):
    c = Contribution.objects.create(user=user, amount="50.00", status=status, date=timezone.now())
    c.events.set([event])
    return c


class TestOnlyAdminCanCancel:

    def test_non_admin_is_forbidden(self, student_client, subject_user, world_data):
        event = make_event(multi_events=True, free=True)
        contribution = make_contribution(subject_user, event)

        response = student_client.post(CANCEL_URL.format(contribution.id))

        assert response.status_code == 403
        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_unauthenticated_is_rejected(self, client, subject_user, world_data):
        event = make_event(multi_events=True, free=True)
        contribution = make_contribution(subject_user, event)

        response = client.post(CANCEL_URL.format(contribution.id))

        assert response.status_code in (401, 403)
        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.ACCEPTED


class TestOnlyFreeFestivalCanBeCancelled:

    def test_regular_event_contribution_is_rejected(self, admin_client, subject_user, world_data):
        event = make_event(multi_events=False, free=False)
        contribution = make_contribution(subject_user, event)

        response = admin_client.post(CANCEL_URL.format(contribution.id))

        assert response.status_code == 400, response.data
        assert Contribution.objects.filter(id=contribution.id).exists()
        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_fixed_choice_festival_contribution_is_rejected(self, admin_client, subject_user, world_data):
        """multi_events without free is the fixed-choice festival case
        (case 3, booked via book-festival) — also not what this endpoint's
        cleanup was built for."""
        event = make_event(multi_events=True, free=False)
        contribution = make_contribution(subject_user, event)

        response = admin_client.post(CANCEL_URL.format(contribution.id))

        assert response.status_code == 400, response.data
        assert Contribution.objects.filter(id=contribution.id).exists()

    def test_free_festival_contribution_is_accepted(self, admin_client, subject_user, world_data):
        event = make_event(multi_events=True, free=True)
        contribution = make_contribution(subject_user, event)

        response = admin_client.post(CANCEL_URL.format(contribution.id))

        assert response.status_code == 204, response.data
        assert not Contribution.objects.filter(id=contribution.id).exists()


class TestDeleteContributionOnlyWhenCancelled:

    def test_rejects_deleting_a_contribution_that_is_not_cancelled(self, subject_user, world_data):
        event = make_event(multi_events=True, free=True)
        contribution = make_contribution(subject_user, event, status=ContributionStatus.ACCEPTED)

        with pytest.raises(ValueError):
            delete_contribution(contribution)

        assert Contribution.objects.filter(id=contribution.id).exists()

    def test_deletes_a_cancelled_contribution(self, subject_user, world_data):
        event = make_event(multi_events=True, free=True)
        contribution = make_contribution(subject_user, event, status=ContributionStatus.CANCELLED)

        delete_contribution(contribution)

        assert not Contribution.objects.filter(id=contribution.id).exists()
