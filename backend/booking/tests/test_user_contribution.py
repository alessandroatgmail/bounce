import datetime
import pytest
from decimal import Decimal
from dateutil.relativedelta import relativedelta
from datetime import timedelta
from django.utils import timezone
from rest_framework import status as http_status

from booking.models import Booking, Contribution, ExtraItem
from booking.tasks import cancel_expired_contributions
from config.models import SiteSettings
from event.models import Event, EventType, Level, PartnerRole, Status
from membership.models import Membership, MembershipRule, Discount
from users.models import User
from utils.mock_event import make_event_payload
from utils.mock_event_type import make_event_type_payload
from utils.mock_level import make_level_payload
from utils.mock_membership import make_membership_payload

from booking.models import ContributionStatus

LIST_URL = "/api/booking/my-memberships/"
BOOK_FESTIVAL_URL = "/api/booking/my-memberships/book-festival/"
EVENT_LIST_URL = "/api/events/events/"
MEMBERSHIP_LIST_URL = "/api/membership/memberships/"


def detail_url(pk):
    return f"{LIST_URL}{pk}/"


def add_event_url(pk):
    return f"{LIST_URL}{pk}/add-event/"


# ── Shared helpers ─────────────────────────────────────────────────────────────

def make_membership(name="Plan", contribution=50, max_events=0, duration=0):
    return Membership.objects.create(name=name, contribution=contribution, max_events=max_events, duration=duration)


def make_event_type(**overrides):
    return EventType.objects.create(**make_event_type_payload(**overrides))


def make_event_with_type(event_type, start_date=None,):
    now = timezone.now()
    start = start_date or (now + timedelta(days=1))

    payload = make_event_payload()
    return Event.objects.create(
        name=payload["name"],
        status=payload["status"],
        event_type=event_type,
        type=payload["type"],
        level_id=payload["level_id"],
        room_id=payload["room_id"],
        start_date=start,
        end_date=start + timedelta(minutes=90),
        duration=90,
        capacity=payload["capacity"],
    )


def make_parent_with_future_children(n):
    now = timezone.now()
    parent = make_event_with_type(make_event_type(), start_date=now - timedelta(days=1))
    children = [make_event_with_type(make_event_type(), start_date=now + timedelta(hours=i + 1)) for i in range(n)]
    parent.events.set(children)
    return parent, children


# ── Authentication ─────────────────────────────────────────────────────────────

class TestUserContributionAuthentication:

    def test_unauthenticated_list_returns_401(self, client, db):
        assert client.get(LIST_URL).status_code == http_status.HTTP_401_UNAUTHORIZED

    def test_unauthenticated_create_returns_401(self, client, db):
        m = make_membership()
        res = client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_401_UNAUTHORIZED

    def test_unauthenticated_retrieve_returns_401(self, client, db):
        assert client.get(detail_url(999)).status_code == http_status.HTTP_401_UNAUTHORIZED

    def test_unauthenticated_add_event_returns_401(self, client, db):
        assert client.post(add_event_url(999), {}, format="json").status_code == http_status.HTTP_401_UNAUTHORIZED


# ── List ──────────────────────────────────────────────────────────────────────

class TestUserContributionList:

    def test_student_sees_own_contributions(self, student_client, student_user, db):
        m = make_membership()
        Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.get(LIST_URL)
        assert res.status_code == http_status.HTTP_200_OK
        assert len(res.data) == 1

    def test_student_does_not_see_other_users_contributions(self, student_client, subject_user, db):
        m = make_membership()
        Contribution.objects.create(amount=50, user=subject_user, membership=m)
        res = student_client.get(LIST_URL)
        assert res.status_code == http_status.HTTP_200_OK
        assert len(res.data) == 0

    def test_list_returns_correct_fields(self, student_client, student_user, db):
        m = make_membership()
        Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.get(LIST_URL)
        assert {"id", "membership", "events", "amount"}.issubset(res.data[0].keys())

    def test_membership_is_nested_object(self, student_client, student_user, db):
        m = make_membership(name="Gold")
        Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.get(LIST_URL)
        assert res.data[0]["membership"]["name"] == "Gold"


# ── Payment eligibility fields (remaining_amount / stripe_payment_enabled) ──────

class TestUserContributionPaymentFields:

    def test_no_transactions_exposes_full_remaining_and_stripe_enabled(self, student_client, student_user, db):
        m = make_membership()
        Contribution.objects.create(
            amount=50, user=student_user, membership=m, status=ContributionStatus.ACCEPTED,
        )
        res = student_client.get(LIST_URL)
        assert res.data[0]["remaining_amount"] == "50.00"
        assert res.data[0]["stripe_payment_enabled"] is True

    def test_own_partial_transaction_reduces_remaining_amount(self, student_client, student_user, db):
        from payments.models import Transaction, PaymentMethod
        m = make_membership()
        c = Contribution.objects.create(
            amount=50, user=student_user, membership=m, status=ContributionStatus.ACCEPTED,
        )
        Transaction.objects.create(
            user=student_user, method=PaymentMethod.CASH,
            receipt_number="RCPT-1", amount_total=Decimal("20.00"),
        ).contributions.add(c)

        res = student_client.get(LIST_URL)

        assert res.data[0]["remaining_amount"] == "30.00"
        assert res.data[0]["stripe_payment_enabled"] is True

    def test_shared_transaction_disables_stripe_field(self, student_client, student_user, subject_user, db):
        from payments.models import Transaction, PaymentMethod
        m = make_membership()
        c = Contribution.objects.create(
            amount=50, user=student_user, membership=m, status=ContributionStatus.ACCEPTED,
        )
        other = Contribution.objects.create(
            amount=50, user=subject_user, membership=m, status=ContributionStatus.ACCEPTED,
        )
        txn = Transaction.objects.create(
            user=student_user, method=PaymentMethod.CASH,
            receipt_number="RCPT-2", amount_total=Decimal("20.00"),
        )
        txn.contributions.add(c, other)

        res = student_client.get(LIST_URL)

        assert res.data[0]["stripe_payment_enabled"] is False

    def test_twin_contribution_exposes_payment_fields(self, student_client, student_user, partner_user, db):
        m = make_membership()
        original = Contribution.objects.create(
            amount=50, user=student_user, membership=m, status=ContributionStatus.ACCEPTED,
        )
        Contribution.objects.create(
            amount=50, user=partner_user, membership=m, status=ContributionStatus.ACCEPTED,
            original_contribution=original,
        )

        res = student_client.get(LIST_URL)

        twin = res.data[0]["twin_contributions"][0]
        assert twin["remaining_amount"] == "50.00"
        assert twin["stripe_payment_enabled"] is True


# ── Retrieve ──────────────────────────────────────────────────────────────────

class TestUserContributionRetrieve:

    def test_student_can_retrieve_own(self, student_client, student_user, db):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        assert student_client.get(detail_url(c.pk)).status_code == http_status.HTTP_200_OK

    def test_student_cannot_retrieve_other_users(self, student_client, subject_user, db):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=subject_user, membership=m)
        assert student_client.get(detail_url(c.pk)).status_code == http_status.HTTP_404_NOT_FOUND

    def test_notes_not_exposed_to_student(self, student_client, student_user, db):
        """notes is an admin-only field (ContributionSerializer); the student-facing
        UserContributionSerializer must not leak it, even on the student's own contribution."""
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m, notes="Internal admin note")
        res = student_client.get(detail_url(c.pk))
        assert res.status_code == http_status.HTTP_200_OK
        assert "notes" not in res.data


# ── Create ────────────────────────────────────────────────────────────────────

class TestUserContributionCreate:

    def test_create_without_event_returns_201(self, student_client, db):
        m = make_membership(contribution=80)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_amount_is_taken_from_membership(self, student_client, db):
        m = make_membership(contribution=75)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert float(res.data["amount"]) == pytest.approx(75)

    def test_contribution_is_assigned_to_requesting_user(self, student_client, student_user, db):
        m = make_membership()
        student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert Contribution.objects.filter(user=student_user).exists()

    def test_create_without_event_creates_no_bookings(self, student_client, student_user, db):
        m = make_membership()
        student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert Booking.objects.filter(user=student_user).count() == 0

    def test_create_with_event_returns_201(self, student_client, world_data):
        m = make_membership()
        parent, _ = make_parent_with_future_children(2)
        res = student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": parent.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_create_with_event_creates_bookings_immediately(self, student_client, student_user, world_data):
        """Booking rows are created eagerly at registration time now,
        regardless of the resulting contribution status — the admin
        register page and Consolidate are the safety net for cleaning up
        no-shows/non-payers, not a payment/confirmation gate."""
        m = make_membership()
        parent, children = make_parent_with_future_children(3)
        student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": parent.pk}, format="json")
        for target in [parent, *children]:
            assert Booking.objects.filter(user=student_user, event=target).exists()

    def test_create_missing_membership_id_returns_400(self, student_client, db):
        res = student_client.post(LIST_URL, {}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_create_invalid_membership_id_returns_400(self, student_client, db):
        res = student_client.post(LIST_URL, {"membership_id": 9999}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_create_validates_event_type_rule(self, student_client, world_data):
        et_a = make_event_type()
        et_b = make_event_type()
        m = make_membership()
        MembershipRule.objects.create(membership=m, event_type=et_a, max_events=1)
        event_b = make_event_with_type(et_b)
        res = student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": event_b.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_create_validates_total_max_events(self, student_client, world_data):
        et = make_event_type()
        m = make_membership(max_events=0)  # unlimited — next test shows the cap
        MembershipRule.objects.create(membership=m, event_type=et, max_events=1)
        event = make_event_with_type(et)
        res = student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": event.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_membership_without_rules_accepts_any_event(self, student_client, world_data):
        m = make_membership()
        et = make_event_type()
        event = make_event_with_type(et)
        res = student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": event.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED


# ── add_event action ──────────────────────────────────────────────────────────

class TestUserContributionAddEvent:

    def test_add_event_returns_200(self, student_client, student_user, world_data):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        parent, _ = make_parent_with_future_children(1)
        res = student_client.post(add_event_url(c.pk), {"event_id": parent.pk}, format="json")
        assert res.status_code == http_status.HTTP_200_OK

    def test_add_event_persists_on_contribution(self, student_client, student_user, world_data):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        parent, _ = make_parent_with_future_children(1)
        student_client.post(add_event_url(c.pk), {"event_id": parent.pk}, format="json")
        assert c.events.filter(pk=parent.pk).exists()

    def test_add_event_does_not_sync_bookings_when_not_confirmed(self, student_client, student_user, world_data):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        parent, children = make_parent_with_future_children(2)
        student_client.post(add_event_url(c.pk), {"event_id": parent.pk}, format="json")
        assert Booking.objects.filter(user=student_user).count() == 0

    def test_add_event_syncs_bookings_when_confirmed(self, student_client, student_user, world_data):
        from booking.models import ContributionStatus
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        Contribution.objects.filter(pk=c.pk).update(status=ContributionStatus.CONFIRMED)
        c.refresh_from_db()
        parent, children = make_parent_with_future_children(2)
        student_client.post(add_event_url(c.pk), {"event_id": parent.pk}, format="json")
        assert Booking.objects.filter(user=student_user).count() == 2

    def test_add_event_returns_updated_contribution(self, student_client, student_user, world_data):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        parent, _ = make_parent_with_future_children(1)
        res = student_client.post(add_event_url(c.pk), {"event_id": parent.pk}, format="json")
        assert parent.pk in res.data["events"]

    def test_add_event_missing_event_id_returns_400(self, student_client, student_user, db):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.post(add_event_url(c.pk), {}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_add_event_invalid_event_id_returns_400(self, student_client, student_user, db):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.post(add_event_url(c.pk), {"event_id": 9999}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_add_event_to_other_users_contribution_returns_404(self, student_client, subject_user, world_data):
        m = make_membership()
        c = Contribution.objects.create(amount=50, user=subject_user, membership=m)
        parent, _ = make_parent_with_future_children(1)
        res = student_client.post(add_event_url(c.pk), {"event_id": parent.pk}, format="json")
        assert res.status_code == http_status.HTTP_404_NOT_FOUND

    def test_add_event_validates_event_type_rule(self, student_client, student_user, world_data):
        et_a = make_event_type()
        et_b = make_event_type()
        m = make_membership()
        MembershipRule.objects.create(membership=m, event_type=et_a, max_events=1)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        event_b = make_event_with_type(et_b)
        res = student_client.post(add_event_url(c.pk), {"event_id": event_b.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_add_event_validates_per_type_max(self, student_client, student_user, world_data):
        et = make_event_type()
        m = make_membership()
        MembershipRule.objects.create(membership=m, event_type=et, max_events=1)
        first_event = make_event_with_type(et)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        c.events.add(first_event)
        second_event = make_event_with_type(et)
        res = student_client.post(add_event_url(c.pk), {"event_id": second_event.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_add_event_validates_total_max_events(self, student_client, student_user, world_data):
        et = make_event_type()
        m = make_membership(max_events=1)
        first_event = make_event_with_type(et)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        c.events.add(first_event)
        second_event = make_event_with_type(et)
        res = student_client.post(add_event_url(c.pk), {"event_id": second_event.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST


# ── end_date auto-computation ─────────────────────────────────────────────────

class TestUserContributionEndDate:

    def test_end_date_set_when_membership_has_duration(self, student_client, world_data, db):
        from dateutil.relativedelta import relativedelta as rd
        from datetime import timedelta
        et = make_event_type()
        e = make_event_with_type(et)
        m = make_membership(contribution=50, duration=3)
        print (f"Event end date: {e.end_date}")
        res = student_client.post(LIST_URL,
                                  {"membership_id": m.pk, "event_id":e.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

        c = Contribution.objects.get(pk=res.data["id"])
        assert c.events.count() == 1
        assert e in c.events.all()
        print (f"Event end date: {e.end_date}")
        assert c.end_date is not None

    def test_end_date_none_when_duration_is_zero(self, student_client, db):
        m = make_membership(contribution=50, duration=0)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED
        c = Contribution.objects.get(pk=res.data["id"])
        assert c.end_date is None

    def test_end_date_in_response(self, student_client, world_data, db):
        et = make_event_type()
        e = make_event_with_type(et)
        m = make_membership(contribution=50, duration=1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": e.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED
        assert "end_date" in res.data
        assert res.data["end_date"] is not None


def upgrade_url(pk):
    return f"{LIST_URL}{pk}/upgrade/"


# ── Season end date validation ─────────────────────────────────────────────────

class TestSeasonEndDateValidation:

    def _set_season_end(self, days_from_now):
        end = (timezone.now() + timedelta(days=days_from_now)).date()
        s = SiteSettings.load()
        s.season_end = end
        s.save()
        return end

    def test_new_contribution_exceeding_season_end_returns_400(self, student_client, db):
        # Season ends in 10 days, membership lasts 2 months → exceeds season
        self._set_season_end(10)
        m = make_membership(contribution=50, duration=2)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_new_contribution_within_season_end_returns_201(self, student_client, db):
        # Season ends in 3 months, membership lasts 1 month → ok
        self._set_season_end(90)
        m = make_membership(contribution=50, duration=1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_new_contribution_no_season_configured_returns_201(self, student_client, db):
        # No season_end set → no restriction
        s = SiteSettings.load()
        s.season_end = None
        s.save()
        m = make_membership(contribution=50, duration=2)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_new_contribution_no_duration_no_season_check(self, student_client, db):
        # Membership has no duration → season check doesn't apply
        self._set_season_end(5)
        m = make_membership(contribution=50, duration=0)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_error_message_mentions_season_end(self, student_client, db):
        season_end = self._set_season_end(10)
        m = make_membership(contribution=50, duration=2)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert str(season_end) in str(res.data)


# ── Upgrade action ────────────────────────────────────────────────────────────

class TestUpgrade:

    def _set_season_end(self, days_from_now):
        end = (timezone.now() + timedelta(days=days_from_now)).date()
        s = SiteSettings.load()
        s.season_end = end
        s.save()
        return end

    def test_upgrade_returns_201(self, student_client, student_user, db):
        self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_upgrade_closes_old_contribution(self, student_client, student_user, db):
        self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        c.refresh_from_db()
        assert c.end_date is not None
        assert abs((c.end_date - timezone.now()).total_seconds()) < 5

    def test_upgrade_new_contribution_ends_at_season_end(self, student_client, student_user, db):
        season_end = self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        new_c = Contribution.objects.get(pk=res.data["id"])
        assert new_c.end_date is not None
        assert new_c.end_date.date() == season_end

    def test_upgrade_sets_upgraded_from(self, student_client, student_user, db):
        self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        new_c = Contribution.objects.get(pk=res.data["id"])
        assert new_c.upgraded_from_id == c.pk

    def test_upgrade_new_contribution_amount_from_new_membership(self, student_client, student_user, db):
        self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=120, duration=2)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        assert float(res.data["amount"]) == pytest.approx(120)

    def test_upgrade_missing_membership_id_returns_400(self, student_client, student_user, db):
        m = make_membership(contribution=50, duration=1)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.post(upgrade_url(c.pk), {}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_upgrade_invalid_membership_id_returns_400(self, student_client, student_user, db):
        m = make_membership(contribution=50, duration=1)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": 9999}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_upgrade_other_users_contribution_returns_404(self, student_client, subject_user, db):
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        c = Contribution.objects.create(amount=50, user=subject_user, membership=m_old)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        assert res.status_code == http_status.HTTP_404_NOT_FOUND

    def test_upgrade_transfers_events_to_new_contribution(self, student_client, student_user, world_data):
        self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        et = make_event_type()
        event1 = make_event_with_type(et)
        event2 = make_event_with_type(et)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        c.events.set([event1, event2])
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        new_c = Contribution.objects.get(pk=res.data["id"])
        assert set(new_c.events.values_list("id", flat=True)) == {event1.pk, event2.pk}

    def test_upgrade_events_no_duplicates(self, student_client, student_user, world_data):
        self._set_season_end(30)
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=2)
        et = make_event_type()
        event = make_event_with_type(et)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        c.events.set([event])
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        new_c = Contribution.objects.get(pk=res.data["id"])
        assert new_c.events.count() == 1

    def test_upgrade_without_season_falls_back_to_membership_duration(self, student_client, student_user, db):
        s = SiteSettings.load()
        s.season_end = None
        s.save()
        m_old = make_membership(contribution=50, duration=1)
        m_new = make_membership(name="Premium", contribution=100, duration=3)
        c = Contribution.objects.create(amount=50, user=student_user, membership=m_old)
        res = student_client.post(upgrade_url(c.pk), {"membership_id": m_new.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED
        new_c = Contribution.objects.get(pk=res.data["id"])
        expected = (timezone.now() + relativedelta(months=3)).date()
        assert new_c.end_date.date() == expected


# ── booking with partner action ────────────────────────────────────────────────────────────

class TestPartner:

    def test_create_contribution_with_partner_201(self, world_data, student_client, student_user, partner_user, db):
        from django.core import mail

        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        first_event.capacity = 0
        first_event.accepted_roles.set([leader, follower])
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert "partner" in response.data
        assert "role" in response.data

        partner_contribution = Contribution.objects.filter(user=partner_user).first()
        original_contribution = Contribution.objects.get(id=response.data['id'])
        assert partner_contribution is not None
        assert first_event in partner_contribution.events.all()
        assert partner_contribution.partner == student_user
        assert partner_contribution.original_contribution == original_contribution
        assert partner_contribution.status ==  ContributionStatus.WAITING
        assert original_contribution.status == ContributionStatus.WAITING

        # Verify that two emails were sent — one to the registrant, one to the partner
        assert len(mail.outbox) == 4
        recipients = [e.to[0] for e in mail.outbox]
        assert student_user.email in recipients
        assert partner_user.email in recipients

        # Build a mapping recipient -> email message, so the test does not
        # depend on the order in which emails were sent
        emails_by_recipient = {e.to[0]: e for e in mail.outbox}

        student_email = emails_by_recipient[student_user.email]
        partner_email = emails_by_recipient[partner_user.email]

        # Both subjects must mention the event name
        assert first_event.name in student_email.subject
        assert first_event.name in partner_email.subject

        # The registrant's email body must mention the partner's name
        assert partner_user.first_name in student_email.body

        # (optional, symmetric check) the partner's email body mentions the registrant
        assert student_user.first_name in partner_email.body

    def test_partner_email_of_unregistered_user_returns_400(self, world_data, student_client, student_user, db):
        """Inviting a partner who has no account at all is no longer
        supported: partner_email must match a registered, active user."""
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "ghost@nowhere.com",
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_partner_email_of_inactive_user_returns_400(self, world_data, student_client, student_user, db):
        """A registered account that hasn't been activated yet cannot be
        used as a partner either."""
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        m = make_membership()
        User.objects.create_user(
            email="inactive@bounce.com", password="StrongPass123!", is_active=False,
        )
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "inactive@bounce.com",
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_partner_email_of_active_user_resolves_partner(
        self, world_data, student_client, student_user, partner_user, db
    ):
        """A partner_email matching a registered, active account resolves
        to that user exactly as partner_id would, mirroring the
        contribution immediately."""
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": partner_user.email,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        partner_contribution = Contribution.objects.get(user=partner_user)
        assert partner_contribution.partner == student_user

    def test_create_contribution_without_role_400(self, world_data, student_client, student_user, partner_user, db):
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        m = make_membership()
        # MembershipRule.objects.create(membership=m, event_type=et, max_events=1)
        payload = {
            "membership_id": m.pk,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        partner_contribution = Contribution.objects.filter(user=partner_user).first()
        assert partner_contribution is None


    def test_create_contribution_partner_same_user_400(self, world_data, student_client, student_user, partner_user, db):
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        m = make_membership()
        # MembershipRule.objects.create(membership=m, event_type=et, max_events=1)
        payload = {
            "membership_id": m.pk,
            "partner_email": "partner@email.com",
            "partner_id": student_user.id,
            "event_id": first_event.id,
            "role_id": leader.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        partner_contribution = Contribution.objects.filter(user=partner_user).first()
        assert partner_contribution is None

    def test_couple_membership_without_partner_400(self, world_data, student_client, student_user, db):
        """A membership with couple=True requires a partner_id or partner_email —
        even on an event that does not itself require a partner role."""
        et = make_event_type()
        first_event = make_event_with_type(et)
        m = make_membership()
        m.couple = True
        m.save()
        payload = {
            "membership_id": m.pk,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0


class TestAutomaticAcceptance:
    """
    Test is some rules are met the status goes directly to accepted check also emails are sent
    """

    def test_create_contribution_with_partner_201(self, world_data, student_client, student_user, partner_user, db):
        """
        Test if couple under capacity status shall be accepted
        """
        from django.core import mail

        # frequency="single": this test's math assumes the ACSI extra item
        # is added, which is skipped for weekly courses.
        et = make_event_type(frequency="single")
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert "partner" in response.data
        assert "role" in response.data

        partner_contribution = Contribution.objects.filter(user=partner_user).first()
        original_contribution = Contribution.objects.get(id=response.data['id'])

        assert partner_contribution is not None
        assert partner_contribution.status == ContributionStatus.ACCEPTED
        assert original_contribution.status == ContributionStatus.ACCEPTED

        # Booking as a couple automatically grants the COUPLE discount to both
        couple = Discount.objects.get(name="COUPLE")
        assert couple in original_contribution.discounts.all()
        assert couple in partner_contribution.discounts.all()

        # Neither user has an ACSI card, so both contributions also pick up
        # the ACSI membership extra item on top of the discounted amount.
        expected_amount = Decimal(m.contribution) * (100 - couple.rate) / 100
        acsi_item = ExtraItem.objects.get(name="ACSI Membership")
        expected_total = expected_amount + acsi_item.value
        assert original_contribution.discounted_amount == expected_total
        assert partner_contribution.discounted_amount == expected_total

        # The API exposes the discount and the discounted amount
        assert [d["name"] for d in response.data["discounts"]] == ["COUPLE"]
        assert Decimal(response.data["discounted_amount"]) == expected_total

        # Verify that 4 emails were sent — 2 for receiving the registration and 2 for being accepted
        assert len(mail.outbox) == 4

        # The acceptance emails are the ones whose subject mentions "accettazione"
        accepted_by_recipient = {
            e.to[0]: e for e in mail.outbox if "accettazione" in e.subject
        }
        assert set(accepted_by_recipient) == {student_user.email, partner_user.email}

        student_accepted = accepted_by_recipient[student_user.email]
        partner_accepted = accepted_by_recipient[partner_user.email]
        #
        # # Each acceptance email must show the partner's first/last name and the recipient's role
        # assert original_contribution.partner.first_name in student_accepted.body
        # assert original_contribution.partner.last_name in student_accepted.body
        # assert str(original_contribution.role) in student_accepted.body
        #
        # assert partner_contribution.partner.first_name in partner_accepted.body
        # assert partner_contribution.partner.last_name in partner_accepted.body
        # assert str(partner_contribution.role) in partner_accepted.body

    def test_create_contribution_single_201(self, world_data, student_client, student_user, partner_user, db):
        """
        Test if couple under capacity status shall be accepted
        """
        from django.core import mail

        et = make_event_type()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

        original_contribution = Contribution.objects.get(id=response.data['id'])

        assert original_contribution.status == ContributionStatus.ACCEPTED

        # Verify that 2 emails were sent — 1 for receiving the registration and 1 for being accepted
        assert len(mail.outbox) == 2

    def test_create_contribution_single_with_block_payment_goes_to_approving(
        self, world_data, student_client, student_user, partner_user, db
    ):
        """
        When the event has block_payment=True, a booking that would otherwise
        be auto-accepted goes to APPROVING instead, and no acceptance email
        is sent.
        """
        from django.core import mail

        et = make_event_type()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.block_payment = True
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

        original_contribution = Contribution.objects.get(id=response.data['id'])
        assert original_contribution.status == ContributionStatus.APPROVING

        # Only the "registration received" email is sent — no acceptance email
        assert len(mail.outbox) == 1
        assert not any("accettazione" in e.subject for e in mail.outbox)

    def test_create_contribution_with_partner_and_block_payment_goes_to_approving(
        self, world_data, student_client, student_user, partner_user, db
    ):
        """
        Same as above but for a couple booking: both contributions go to
        APPROVING and neither triggers an acceptance email.
        """
        from django.core import mail

        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.block_payment = True
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

        partner_contribution = Contribution.objects.filter(user=partner_user).first()
        original_contribution = Contribution.objects.get(id=response.data['id'])

        assert original_contribution.status == ContributionStatus.APPROVING
        assert partner_contribution.status == ContributionStatus.APPROVING

        # Only the 2 "registration received" emails are sent — no acceptance emails
        assert len(mail.outbox) == 2
        assert not any("accettazione" in e.subject for e in mail.outbox)

    def test_retreve_event_after_booked_show_already_booked(self, world_data, student_client, student_user, partner_user, db):
        """
        Test if event has update already_booked
        """
        from django.core import mail

        et = make_event_type()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.status = Status.PUBLISHED
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

        original_contribution = Contribution.objects.get(id=response.data['id'])

        assert original_contribution.status == ContributionStatus.ACCEPTED

        response = student_client.get(EVENT_LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        assert response.data['count'] == 1
        assert response.data['results'][0]['id'] == first_event.id
        assert "already_booked" in response.data['results'][0]
        assert response.data['results'][0]["already_booked"] is True

    def test_retreve_event_booked_by_partner_shows_booker_name(self, world_data, student_client, student_user, partner_user, db):
        """
        Test that booked_by returns the booker's name for the partner,
        and stays empty for the user who made the booking.
        """
        from rest_framework.test import APIClient

        student_user.first_name = "Anna"
        student_user.last_name = "Rossi"
        student_user.save()

        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.status = Status.PUBLISHED
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

        # The partner sees who booked them in
        partner_api = APIClient()
        partner_api.force_authenticate(user=partner_user)
        response = partner_api.get(EVENT_LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        assert response.data['count'] == 1
        assert response.data['results'][0]["already_booked"] is True
        assert response.data['results'][0]["booked_by"] == "Anna Rossi"

        # The booker themselves gets no booked_by
        response = student_client.get(EVENT_LIST_URL)
        assert response.status_code == http_status.HTTP_200_OK
        assert response.data['results'][0]["already_booked"] is True
        assert response.data['results'][0]["booked_by"] is None

class TestDoubleBokking:
    """
    Test user shouldn't be able to book same events twice
    """

    def test_create_contribution_with_partner_400(self, world_data,
                                                  student_client, student_user,
                                                  partner_user, partner_client, db):
        """
        Test if partner register again fails
        """
        from django.core import mail

        # frequency="single": the double-registration block only applies to
        # one-off/festival events, not recurring weekly/monthly classes.
        et = make_event_type(frequency="single")
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED
        assert "partner" in response.data
        assert "role" in response.data

        partner_contribution = Contribution.objects.filter(user=partner_user).first()
        original_contribution = Contribution.objects.get(id=response.data['id'])

        assert partner_contribution is not None
        payload = {
            "membership_id": m.pk,
            "role_id": follower.id,
            # "partner_email": "partner@email.com",
            "event_id": first_event.id,
        }

        response = partner_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_create_contribution_single_201(self, world_data, student_client, student_user, partner_user, db):
        """
        Test if couple under capacity status shall be accepted
        """
        from django.core import mail

        # frequency="single": the double-registration block only applies to
        # one-off/festival events, not recurring weekly/monthly classes.
        et = make_event_type(frequency="single")
        first_event = make_event_with_type(et)
        first_event.capacity = 20
        first_event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_201_CREATED

        original_contribution = Contribution.objects.get(id=response.data['id'])

        assert original_contribution.status == ContributionStatus.ACCEPTED

        payload = {
            "membership_id": m.pk,
            "event_id": first_event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")
        assert response.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_can_book_same_recurring_event_twice_with_different_membership_plans(
        self, world_data, student_client, student_user, admin_client, admin_user, db,
    ):
        """
        BO2-130: a user can buy the same event twice by paying for it with
        two different membership plans.

        A weekly class is created through the admin event API (draft, then
        confirmed to trigger recurrence) and runs for 4 months. Two
        membership plans are added, also through the admin API: a 1-month
        plan (max 4 events) and a 2-month plan (max 8 events). The student
        books the class with the 1-month plan, then books the very same
        event again with the 2-month plan — both purchases succeed, leaving
        the student with two separate contributions for the same event. A
        third purchase of the 2-month plan then goes past the number of
        classes actually left in the event and must be rejected.
        """
        et = EventType.objects.create(**make_event_type_payload(frequency="weekly"))
        start = timezone.now() + timedelta(days=1)
        end = start + relativedelta(months=4)
        draft_payload = make_event_payload(
            event_type_id=et.pk, status="draft",
            start_date=start.isoformat(), end_date=end.isoformat(),
        )
        create_res = admin_client.post(EVENT_LIST_URL, draft_payload, format="json")
        assert create_res.status_code == http_status.HTTP_201_CREATED
        event_id = create_res.data["id"]

        confirm_payload = {**draft_payload, "status": "confirmed", "event_ids": []}
        confirm_res = admin_client.put(f"{EVENT_LIST_URL}{event_id}/", confirm_payload, format="json")
        assert confirm_res.status_code == http_status.HTTP_200_OK

        parent = Event.objects.get(pk=event_id)
        # ~4 months of weekly sessions were generated for the class.
        assert parent.events.count() > 12

        plan_1_month_payload = make_membership_payload(max_events=4, duration=1)
        plan_1_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_1_month_payload, format="json")
        assert plan_1_res.status_code == http_status.HTTP_201_CREATED
        plan_1_month_id = plan_1_res.data["id"]

        plan_2_month_payload = make_membership_payload(max_events=8, duration=2)
        plan_2_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_2_month_payload, format="json")
        assert plan_2_res.status_code == http_status.HTTP_201_CREATED
        plan_2_month_id = plan_2_res.data["id"]

        # First purchase, with the 1-month plan, succeeds.
        first_booking = student_client.post(
            LIST_URL, {"membership_id": plan_1_month_id, "event_id": parent.pk}, format="json",
        )
        assert first_booking.status_code == http_status.HTTP_201_CREATED

        # The 1-month plan only covers 4 sessions, so only those 4 plus the
        # parent event's own Booking row should exist for the student at
        # this point — not all ~17 weekly occurrences of the class.
        assert Booking.objects.filter(user=student_user).count() == 5

        # The contribution's end_date is the date of the 4th (last covered)
        # class, not a generic start + 1 month window. Its start_date is
        # the first class in its own window — here that's also the very
        # first class of the series, since this is the first purchase.
        first_contribution = Contribution.objects.get(id=first_booking.data["id"])
        first_class = parent.events.order_by("start_date")[0]
        fourth_class = parent.events.order_by("start_date")[3]
        assert first_contribution.start_date == first_class.start_date
        assert first_contribution.end_date == fourth_class.end_date

        # Buying the same event again under the 2-month plan also succeeds.
        second_booking = student_client.post(
            LIST_URL, {"membership_id": plan_2_month_id, "event_id": parent.pk}, format="json",
        )
        assert second_booking.status_code == http_status.HTTP_201_CREATED

        # The second contribution picks up where the first left off: it
        # covers classes 5-12 (8 more on top of the first 4), so its
        # start_date is the 5th class's date (not the series' own start)
        # and its end_date is the 12th class's date, not the 8th.
        second_contribution = Contribution.objects.get(id=second_booking.data["id"])
        fifth_class = parent.events.order_by("start_date")[4]
        twelfth_class = parent.events.order_by("start_date")[11]
        assert second_contribution.start_date == fifth_class.start_date
        assert second_contribution.end_date == twelfth_class.end_date

        assert Contribution.objects.filter(user=student_user, events=parent).count() == 2

        # A third purchase would need to cover the next 8 classes on top of
        # what the first two contributions already booked (4 + 8 = 12) —
        # the event doesn't have that many sessions left, so it must be
        # rejected instead of wrapping back around to the start.
        third_booking = student_client.post(
            LIST_URL, {"membership_id": plan_2_month_id, "event_id": parent.pk}, format="json",
        )
        assert third_booking.status_code == http_status.HTTP_400_BAD_REQUEST
        assert "out of event boundaries" in str(third_booking.data).lower()


# ── Recurring membership covering every session ─────────────────────────────────

class TestRecurringMembershipFullCoverage:
    """
    A membership whose max_events equals the total number of sessions in a
    recurring class must book the student into every single one of them —
    the boundary case for _capped_recurring_children (cap == full count).
    """

    def test_membership_covering_all_classes_books_every_session(
        self, world_data, student_client, student_user, admin_client, admin_user, db,
    ):
        et = EventType.objects.create(**make_event_type_payload(frequency="weekly"))
        start = timezone.now() + timedelta(days=1)
        end = start + relativedelta(months=4)
        draft_payload = make_event_payload(
            event_type_id=et.pk, status="draft",
            start_date=start.isoformat(), end_date=end.isoformat(),
        )
        create_res = admin_client.post(EVENT_LIST_URL, draft_payload, format="json")
        assert create_res.status_code == http_status.HTTP_201_CREATED
        event_id = create_res.data["id"]

        confirm_payload = {**draft_payload, "status": "confirmed", "event_ids": []}
        confirm_res = admin_client.put(f"{EVENT_LIST_URL}{event_id}/", confirm_payload, format="json")
        assert confirm_res.status_code == http_status.HTTP_200_OK

        parent = Event.objects.get(pk=event_id)
        total_classes = parent.events.count()
        assert total_classes > 0

        # A 4-month plan whose max_events matches the class's full session
        # count exactly — should cover the whole thing, not one short/over.
        plan_payload = make_membership_payload(max_events=total_classes, duration=4)
        plan_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_payload, format="json")
        assert plan_res.status_code == http_status.HTTP_201_CREATED
        plan_id = plan_res.data["id"]

        booking_res = student_client.post(
            LIST_URL, {"membership_id": plan_id, "event_id": parent.pk}, format="json",
        )
        assert booking_res.status_code == http_status.HTTP_201_CREATED

        # The student ends up signed up for every class in the series,
        # plus the parent event's own Booking row.
        assert Booking.objects.filter(user=student_user).count() == total_classes + 1

        # The contribution's end_date lands on the very last class, not on
        # a generic start + 4 month window, and its start_date is the very
        # first class (this being the only, full-coverage purchase).
        contribution = Contribution.objects.get(id=booking_res.data["id"])
        first_class = parent.events.order_by("start_date").first()
        last_class = parent.events.order_by("start_date").last()
        assert contribution.start_date == first_class.start_date
        assert contribution.end_date == last_class.end_date


# ── Cash-only recurring plan: payment reminder / auto-cancel ────────────────────

class TestCashOnlyRecurringEventPaymentReminder:
    """
    A monthly, cash-only membership plan booked on a weekly recurring event
    still goes through the ordinary payment-reminder / auto-cancel flow
    (booking.tasks.cancel_expired_contributions) — only_cash only removes
    the online card option, it doesn't exempt the booking from the payment
    deadline.
    """

    def test_reminder_then_cancel_for_unpaid_only_cash_booking(
        self, world_data, student_client, student_user, admin_client, admin_user, db,
    ):
        et = EventType.objects.create(**make_event_type_payload(frequency="weekly"))
        start = timezone.now() + timedelta(days=1)
        end = start + relativedelta(months=4)
        draft_payload = make_event_payload(
            event_type_id=et.pk, status="draft",
            start_date=start.isoformat(), end_date=end.isoformat(),
            payment_days=5,
        )
        create_res = admin_client.post(EVENT_LIST_URL, draft_payload, format="json")
        assert create_res.status_code == http_status.HTTP_201_CREATED
        event_id = create_res.data["id"]

        confirm_payload = {**draft_payload, "status": "confirmed", "event_ids": []}
        confirm_res = admin_client.put(f"{EVENT_LIST_URL}{event_id}/", confirm_payload, format="json")
        assert confirm_res.status_code == http_status.HTTP_200_OK

        parent = Event.objects.get(pk=event_id)

        plan_payload = make_membership_payload(type="monthly", duration=1, max_events=4, only_cash=True)
        plan_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_payload, format="json")
        assert plan_res.status_code == http_status.HTTP_201_CREATED
        assert plan_res.data["only_cash"] is True
        plan_id = plan_res.data["id"]

        booking_res = student_client.post(
            LIST_URL, {"membership_id": plan_id, "event_id": parent.pk}, format="json",
        )
        assert booking_res.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(id=booking_res.data["id"])
        assert contribution.status == ContributionStatus.ACCEPTED

        from django.core import mail

        # Booking itself already sent its own emails (registration +
        # acceptance) — clear those so the assertions below only count
        # what cancel_expired_contributions sends.
        mail.outbox.clear()

        # payment_days=5, backdated 3 days → deadline is 2 days away: the
        # reminder must fire even though this plan can only be paid cash.
        # Backdate accepted_date, not date — the deadline counts from
        # acceptance (this contribution went straight to ACCEPTED).
        Contribution.objects.filter(pk=contribution.pk).update(accepted_date=timezone.now() - timedelta(days=3))
        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert student_user.email in mail.outbox[0].to
        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.ACCEPTED

        mail.outbox.clear()

        # Backdate further so the 5-day deadline has now passed with no
        # payment recorded — the contribution must be auto-cancelled.
        Contribution.objects.filter(pk=contribution.pk).update(accepted_date=timezone.now() - timedelta(days=10))
        cancel_expired_contributions()

        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.CANCELLED
        assert len(mail.outbox) == 1
        assert student_user.email in mail.outbox[0].to

    def test_block_payment_event_goes_to_approving_with_only_cash_plan(
        self, world_data, student_client, student_user, admin_client, admin_user, db,
    ):
        """
        block_payment still holds a booking for manual approval even when
        it's paid for with a cash-only monthly plan on a recurring event —
        only_cash doesn't short-circuit the block_payment gate.
        """
        et = EventType.objects.create(**make_event_type_payload(frequency="weekly"))
        start = timezone.now() + timedelta(days=1)
        end = start + relativedelta(months=4)
        draft_payload = make_event_payload(
            event_type_id=et.pk, status="draft",
            start_date=start.isoformat(), end_date=end.isoformat(),
            block_payment=True,
        )
        create_res = admin_client.post(EVENT_LIST_URL, draft_payload, format="json")
        assert create_res.status_code == http_status.HTTP_201_CREATED
        event_id = create_res.data["id"]

        confirm_payload = {**draft_payload, "status": "confirmed", "event_ids": []}
        confirm_res = admin_client.put(f"{EVENT_LIST_URL}{event_id}/", confirm_payload, format="json")
        assert confirm_res.status_code == http_status.HTTP_200_OK

        parent = Event.objects.get(pk=event_id)
        assert parent.block_payment is True

        plan_payload = make_membership_payload(type="monthly", duration=1, max_events=4, only_cash=True)
        plan_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_payload, format="json")
        assert plan_res.status_code == http_status.HTTP_201_CREATED
        plan_id = plan_res.data["id"]

        booking_res = student_client.post(
            LIST_URL, {"membership_id": plan_id, "event_id": parent.pk}, format="json",
        )
        assert booking_res.status_code == http_status.HTTP_201_CREATED

        contribution = Contribution.objects.get(id=booking_res.data["id"])
        assert contribution.status == ContributionStatus.APPROVING

    def test_role_event_first_solo_booking_goes_to_approving(
        self, world_data, student_client, student_user, admin_client, admin_user, db,
    ):
        """
        A couple event's accepted_roles is auto-populated from the event
        type's partner_roles by event.signals.sync_accepted_roles as soon
        as the event is created — it's never actually empty for an
        API-created event. So a first, solo booking (role given, no
        partner) passes both the role-accepted and role-balance checks in
        service.waiting_list() (role counts start at 0-0, so the student's
        role always ties the minimum), and falls through to
        event.block_payment → APPROVING, same as a non-couple event.

        (The WAITING seen in local/review came from an older event whose
        accepted_roles was never backfilled by the signal — a stale-data
        issue on that one event, unrelated to booking or only_cash.)
        """
        et = EventType.objects.create(**make_event_type_payload(frequency="weekly"))
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader, follower)
        et.save()

        start = timezone.now() + timedelta(days=1)
        end = start + relativedelta(months=4)
        draft_payload = make_event_payload(
            event_type_id=et.pk, status="draft",
            start_date=start.isoformat(), end_date=end.isoformat(),
            block_payment=True,
        )
        create_res = admin_client.post(EVENT_LIST_URL, draft_payload, format="json")
        assert create_res.status_code == http_status.HTTP_201_CREATED
        event_id = create_res.data["id"]

        confirm_payload = {**draft_payload, "status": "confirmed", "event_ids": []}
        confirm_res = admin_client.put(f"{EVENT_LIST_URL}{event_id}/", confirm_payload, format="json")
        assert confirm_res.status_code == http_status.HTTP_200_OK

        parent = Event.objects.get(pk=event_id)
        assert parent.block_payment is True
        # Auto-populated by sync_accepted_roles on creation — both Leader
        # and Follower are accepted without any admin configuration.
        assert parent.accepted_roles.count() == 2

        plan_payload = make_membership_payload(type="monthly", duration=1, max_events=4, only_cash=True)
        plan_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_payload, format="json")
        assert plan_res.status_code == http_status.HTTP_201_CREATED
        plan_id = plan_res.data["id"]

        booking_res = student_client.post(
            LIST_URL,
            {"membership_id": plan_id, "event_id": parent.pk, "role_id": leader.id},
            format="json",
        )
        assert booking_res.status_code == http_status.HTTP_201_CREATED

        contribution = Contribution.objects.get(id=booking_res.data["id"])
        assert contribution.status == ContributionStatus.APPROVING


# ── Fixed events are scoped to their own festival ────────────────────────────

class TestFixEventsScopedToOwnFestival:
    """
    Customer request: a plan's fix_events should book the student (and
    their partner) into those events even when they belong to a completely
    different, unrelated series — not just when they happen to also be
    children of the festival being booked.

    As of now, book_events_for_contribution only matches fix_events
    against the festival's OWN children (event.events), via
    Q(level=...) | Q(pk__in=fix_events) — it never reaches outside that
    festival's own child set. So this test currently FAILS: it documents
    the desired end state (see the discussion this was born from — booking
    an unrelated event has real drawbacks: no separate contribution/
    payment trail for it, no cleanup on cancellation, potential role/
    partner mismatches, capacity consumed without attribution) and is
    meant to drive — and then verify — the fix once we decide how to
    implement it.
    """

    def test_fix_events_are_booked_even_when_unrelated_to_the_festival(
        self, world_data, student_client, student_user, partner_client, partner_user,
        admin_client, admin_user, db,
    ):
        # ── A standalone weekly class, unrelated to any festival ──────────
        weekly_et = EventType.objects.create(**make_event_type_payload(frequency="weekly"))
        weekly_start = timezone.now() + timedelta(days=1)
        weekly_end = weekly_start + relativedelta(months=1)
        weekly_draft = make_event_payload(
            event_type_id=weekly_et.pk, status="draft",
            start_date=weekly_start.isoformat(), end_date=weekly_end.isoformat(),
        )
        weekly_create = admin_client.post(EVENT_LIST_URL, weekly_draft, format="json")
        assert weekly_create.status_code == http_status.HTTP_201_CREATED
        weekly_id = weekly_create.data["id"]

        weekly_confirm_payload = {**weekly_draft, "status": "confirmed", "event_ids": []}
        weekly_confirm = admin_client.put(f"{EVENT_LIST_URL}{weekly_id}/", weekly_confirm_payload, format="json")
        assert weekly_confirm.status_code == http_status.HTTP_200_OK

        weekly_parent = Event.objects.get(pk=weekly_id)
        weekly_children = list(weekly_parent.events.order_by("start_date"))
        assert len(weekly_children) >= 2

        # ── A fixed-choice festival: couple event type, one level, one child ──
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        festival_et = EventType.objects.create(**make_event_type_payload(frequency="single", partners=2))
        festival_et.partner_roles.add(leader, follower)

        level = Level.objects.create(**make_level_payload())
        festival_child = make_event_with_type(festival_et)
        festival_child.level = level
        festival_child.capacity = 20
        festival_child.save()

        # ── A plan whose fix_events point at the unrelated weekly sessions ──
        plan_payload = make_membership_payload(
            fix_event_ids=[weekly_children[0].pk, weekly_children[1].pk],
        )
        plan_res = admin_client.post(MEMBERSHIP_LIST_URL, plan_payload, format="json")
        assert plan_res.status_code == http_status.HTTP_201_CREATED
        plan_id = plan_res.data["id"]

        # ── The festival itself, via admin API, made eligible for that plan ──
        festival_payload = make_event_payload(
            event_type_id=festival_et.pk, status="published",
            event_ids=[festival_child.pk],
            multi_events=True,
            membership_ids=[plan_id],
            accepted_role_ids=[leader.pk, follower.pk],
        )
        festival_res = admin_client.post(EVENT_LIST_URL, festival_payload, format="json")
        assert festival_res.status_code == http_status.HTTP_201_CREATED
        festival_id = festival_res.data["id"]

        # ── Student books the festival, with the partner, using that plan ──
        booking_res = student_client.post(
            BOOK_FESTIVAL_URL,
            {
                "membership_id": plan_id,
                "event_id": festival_id,
                "role_id": leader.pk,
                "level_id": level.pk,
                "partner_id": partner_user.id,
                "partner_email": partner_user.email,
            },
            format="json",
        )
        assert booking_res.status_code == http_status.HTTP_201_CREATED

        # The festival itself and its own child (matching the chosen level)
        # are booked for both the student and their partner.
        assert Booking.objects.filter(user=student_user, event_id=festival_id).exists()
        assert Booking.objects.filter(user=student_user, event=festival_child).exists()
        assert Booking.objects.filter(user=partner_user, event_id=festival_id).exists()
        assert Booking.objects.filter(user=partner_user, event=festival_child).exists()

        # Desired (customer-requested) behavior: the two weekly sessions
        # attached as this plan's fix_events must also be booked for both
        # the student and the partner, with the partner correctly cross-
        # referenced on each side — even though those sessions belong to a
        # completely different, unrelated event series, not this festival.
        fixed_sessions = [weekly_children[0], weekly_children[1]]

        for target in fixed_sessions:
            student_booking = Booking.objects.filter(user=student_user, event=target).first()
            assert student_booking is not None, f"expected a booking for {student_user} on {target}"
            assert student_booking.partner_id == partner_user.id

            partner_booking = Booking.objects.filter(user=partner_user, event=target).first()
            assert partner_booking is not None, f"expected a booking for {partner_user} on {target}"
            assert partner_booking.partner_id == student_user.id

        # The other, un-selected weekly sessions and the series' own parent
        # were never part of this plan's fix_events, so they stay untouched.
        untouched = [c for c in weekly_children if c not in fixed_sessions] + [weekly_parent]
        assert not Booking.objects.filter(user=student_user, event__in=untouched).exists()
        assert not Booking.objects.filter(user=partner_user, event__in=untouched).exists()


# ── Waiting list for role ──────────────────────────────────────────────────────

class TestWaitingListForRole:
    """
    When an event restricts bookings to specific roles via accepted_roles,
    a contribution whose role is not in that set must be placed on WAITING
    and trigger the waiting_list_for_role email.
    """

    def _make_couple_event(self, capacity=20):
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        event = make_event_with_type(et)
        event.capacity = capacity
        event.save()
        return event, leader, follower

    def test_role_not_in_accepted_roles_sets_status_to_waiting(
        self, world_data, student_client, student_user, db
    ):
        from django.core import mail

        event, leader, follower = self._make_couple_event()
        event.accepted_roles.set([leader])  # only Leader accepted
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": follower.id,  # Follower is NOT accepted
            "event_id": event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == ContributionStatus.WAITING

    def test_role_not_in_accepted_roles_sends_waiting_list_email(
        self, world_data, student_client, student_user, db
    ):
        from django.core import mail

        event, leader, follower = self._make_couple_event()
        event.accepted_roles.set([leader])  # only Leader accepted
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": follower.id,
            "event_id": event.id,
        }

        student_client.post(LIST_URL, payload, format="json")

        waiting_emails = [e for e in mail.outbox if "attesa" in e.subject]
        assert len(waiting_emails) == 1
        assert student_user.email in waiting_emails[0].to

    def test_role_in_accepted_roles_status_is_accepted(
        self, world_data, student_client, student_user, db
    ):
        event, leader, follower = self._make_couple_event(capacity=20)
        event.accepted_roles.set([leader, follower])  # both accepted
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": follower.id,
            "event_id": event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_no_accepted_roles_restriction_status_is_WAITING(
        self, world_data, student_client, student_user, db
    ):
        event, leader, follower = self._make_couple_event(capacity=20)
        # accepted_roles is empty → no restriction
        event.accepted_roles.clear()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": follower.id,
            "event_id": event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == ContributionStatus.WAITING

    def test_no_eventtype_roles_restriction_status_is_accepted(
        self, world_data, student_client, student_user, db
    ):
        event, leader, follower = self._make_couple_event(capacity=20)
        event.event_type.partner_roles.clear()
        event.event_type.save()
        # accepted_roles is empty → no restriction
        event.accepted_roles.clear()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": follower.id,
            "event_id": event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_role_not_in_accepted_roles_no_waiting_email_for_accepted_role(
        self, world_data, student_client, student_user, db
    ):
        from django.core import mail

        event, leader, follower = self._make_couple_event(capacity=20)
        event.accepted_roles.set([leader])  # only Leader accepted
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,  # Leader IS accepted
            "event_id": event.id,
        }

        student_client.post(LIST_URL, payload, format="json")

        waiting_emails = [e for e in mail.outbox if "attesa" in e.subject]
        assert len(waiting_emails) == 0


# ── Waiting list — max capacity ────────────────────────────────────────────────

class TestWaitingListMaxCapacity:
    """
    When event.available_spot < 1 (all PAYED spots taken), new contributions
    must be placed on WAITING and the waiting_list_max email sent.
    When there is a partner contribution, it is also set to WAITING and emailed.
    """

    def test_at_max_capacity_sets_status_to_waiting(
        self, world_data, student_client, student_user, subject_user, db
    ):
        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 1
        event.save()
        m = make_membership()
        # Fill the one PAYED slot
        existing = Contribution.objects.create(amount=50, user=subject_user,
                                               status=ContributionStatus.PAYED)
        existing.events.add(event)

        payload = {"membership_id": m.pk, "event_id": event.id}
        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == ContributionStatus.WAITING

    def test_at_max_capacity_sends_waiting_list_max_email(
        self, world_data, student_client, student_user, subject_user, db
    ):
        from django.core import mail

        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 1
        event.save()
        m = make_membership()
        existing = Contribution.objects.create(amount=50, user=subject_user,
                                               status=ContributionStatus.PAYED)
        existing.events.add(event)

        student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json")

        max_emails = [e for e in mail.outbox if "capienza" in e.body or "capacity" in e.body]
        assert len(max_emails) == 1
        assert student_user.email in max_emails[0].to

    def test_below_capacity_is_not_waiting(
        self, world_data, student_client, student_user, db
    ):
        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 5
        event.save()
        m = make_membership()

        response = student_client.post(LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_at_max_capacity_with_partner_sets_both_to_waiting(
        self, world_data, student_client, student_user, partner_user, subject_user, db
    ):
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader, follower)
        et.save()
        event = make_event_with_type(et)
        event.capacity = 1
        event.save()
        m = make_membership()
        existing = Contribution.objects.create(amount=50, user=subject_user,
                                               status=ContributionStatus.PAYED)
        existing.events.add(event)

        payload = {
            "membership_id": m.pk,
            "event_id": event.id,
            "role_id": leader.id,
            "partner_id": partner_user.id,
        }
        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        original = Contribution.objects.get(pk=response.data["id"])
        partner_c = Contribution.objects.filter(user=partner_user).first()
        assert original.status == ContributionStatus.WAITING
        assert partner_c is not None
        assert partner_c.status == ContributionStatus.WAITING

    def test_at_max_capacity_with_partner_sends_email_to_both(
        self, world_data, student_client, student_user, partner_user, subject_user, db
    ):
        from django.core import mail

        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader, follower)
        et.save()
        event = make_event_with_type(et)
        event.capacity = 1
        event.save()
        m = make_membership()
        existing = Contribution.objects.create(amount=50, user=subject_user,
                                               status=ContributionStatus.PAYED)
        existing.events.add(event)

        payload = {
            "membership_id": m.pk,
            "event_id": event.id,
            "role_id": leader.id,
            "partner_id": partner_user.id,
        }
        student_client.post(LIST_URL, payload, format="json")
        for e in mail.outbox:
            print (e.to)
            print(e.body)
        max_emails = [e for e in mail.outbox if "capienza" in e.body or "capacity" in e.body]
        recipients = {e.to[0] for e in max_emails}
        assert student_user.email in recipients
        assert partner_user.email in recipients


# ── Role imbalance (extras) ────────────────────────────────────────────────────

class TestRoleImbalance:
    """
    When one role already has lower_count + event.extras (or more) unmatched
    ACCEPTED/PAYED contributions, the quota is full: the new contribution for
    that role goes to WAITING.
    """

    def _make_couple_event(self, capacity=20, extras=0):
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader, follower)
        et.save()
        event = make_event_with_type(et)
        event.capacity = capacity
        event.extras = extras
        event.accepted_roles.set([leader, follower])
        event.save()
        return event, leader, follower

    def _accepted_contribution(self, user, event, role, status=ContributionStatus.ACCEPTED):
        c = Contribution.objects.create(
            amount=50, user=user, status=status, role=role,
        )
        c.events.add(event)
        return c

    def test_no_existing_bookings_is_accepted(
        self, world_data, student_client, student_user, db
    ):
        """0 leaders, 0 followers, extras=0 → new leader → ACCEPTED (0 > 0+0 is False)."""
        event, leader, _ = self._make_couple_event(extras=0)
        m = make_membership()
        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "role_id": leader.id, "event_id": event.id},
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == ContributionStatus.ACCEPTED

    def test_imbalance_exceeds_extras_goes_to_waiting(
        self, world_data, student_client, student_user, subject_user, db
    ):
        """1 leader ACCEPTED, 0 followers, extras=0 → new leader: 1 > 0+0 → WAITING."""
        event, leader, _ = self._make_couple_event(extras=0)
        m = make_membership()
        self._accepted_contribution(subject_user, event, leader)
        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "role_id": leader.id, "event_id": event.id},
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == ContributionStatus.WAITING

    def test_at_extras_boundary_goes_to_waiting(
        self, world_data, student_client, student_user, db
    ):
        """2 leaders ACCEPTED, 0 followers, extras=2 → quota full: new leader → WAITING."""
        event, leader, _ = self._make_couple_event(extras=2)
        m = make_membership()
        for i in range(2):
            u = User.objects.create_user(email=f"extra{i}@test.com", password="pass", is_active=True)
            self._accepted_contribution(u, event, leader)
        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "role_id": leader.id, "event_id": event.id},
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == ContributionStatus.WAITING

    def test_beyond_extras_boundary_goes_to_waiting(
        self, world_data, student_client, student_user, db
    ):
        """3 leaders ACCEPTED, 0 followers, extras=2 → new leader: 3 > 0+2 → WAITING."""
        event, leader, _ = self._make_couple_event(extras=2)
        m = make_membership()
        for i in range(3):
            u = User.objects.create_user(email=f"extra{i}@test.com", password="pass", is_active=True)
            self._accepted_contribution(u, event, leader)
        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "role_id": leader.id, "event_id": event.id},
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == ContributionStatus.WAITING

    def test_minority_role_is_accepted_despite_imbalance(
        self, world_data, student_client, student_user, subject_user, db
    ):
        """1 leader ACCEPTED, 0 followers, extras=0 → new follower: 0 > 0+0 is False → ACCEPTED."""
        event, leader, follower = self._make_couple_event(extras=0)
        m = make_membership()
        self._accepted_contribution(subject_user, event, leader)
        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "role_id": follower.id, "event_id": event.id},
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == ContributionStatus.ACCEPTED

    def test_imbalance_sends_waiting_list_email(
        self, world_data, student_client, student_user, subject_user, db
    ):
        """Role imbalance waiting must trigger the waiting-list-for-role email."""
        from django.core import mail
        event, leader, _ = self._make_couple_event(extras=0)
        m = make_membership()
        self._accepted_contribution(subject_user, event, leader)
        student_client.post(
            LIST_URL, {"membership_id": m.pk, "role_id": leader.id, "event_id": event.id},
            format="json",
        )
        contribution = Contribution.objects.filter(user=student_user).first()
        assert contribution.status == ContributionStatus.WAITING

        waiting_emails = [e for e in mail.outbox if "attesa" in e.subject]
        for e in mail.outbox:
            print (e.subject)
            print (e.to)
        assert len(waiting_emails) == 1
        assert student_user.email in waiting_emails[0].to

    def test_imbalance_check_skipped_for_non_partner_event(
        self, world_data, student_client, student_user, db
    ):
        """event_type.partners <= 1 → no imbalance check → ACCEPTED."""
        et = make_event_type()  # partners=0 by default
        event = make_event_with_type(et)
        event.capacity = 20
        event.save()
        m = make_membership()
        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == ContributionStatus.ACCEPTED


# ── ACSI membership extra item ─────────────────────────────────────────────────

class TestAcsiMembershipExtraItem:
    """Unless the user holds an ACSI card that is still valid on the event's
    start date, the ACSI membership ExtraItem must be attached to the new
    contribution so it can be purchased alongside it. This covers both an
    expired card and no card at all."""

    def test_expired_card_adds_acsi_extra_item(self, student_client, student_user, world_data):
        # frequency="single": weekly courses are exempt from the ACSI item.
        et = make_event_type(frequency="single")
        event = make_event_with_type(et)
        student_user.acsi = True
        student_user.acsi_starting_date = (timezone.now() - relativedelta(years=2)).date()
        student_user.save()
        m = make_membership()

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        acsi_item = ExtraItem.objects.get(name="ACSI Membership")
        assert acsi_item in contribution.extra_items.all()

    def test_expired_card_extra_item_in_response(self, student_client, student_user, world_data):
        # frequency="single": weekly courses are exempt from the ACSI item.
        et = make_event_type(frequency="single")
        event = make_event_with_type(et)
        student_user.acsi = True
        student_user.acsi_starting_date = (timezone.now() - relativedelta(years=2)).date()
        student_user.save()
        m = make_membership()

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        assert "extra_items" in response.data
        assert [item["name"] for item in response.data["extra_items"]] == ["ACSI Membership"]

    def test_valid_card_does_not_add_extra_item(self, student_client, student_user, world_data):
        et = make_event_type()
        event = make_event_with_type(et)
        student_user.acsi = True
        student_user.acsi_starting_date = timezone.now().date()
        student_user.save()
        m = make_membership()

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.extra_items.count() == 0

    def test_no_acsi_card_adds_extra_item(self, student_client, student_user, world_data):
        """A user who never had an ACSI card is treated the same as an
        expired one — they still need to purchase the membership."""
        # frequency="single": weekly courses are exempt from the ACSI item.
        et = make_event_type(frequency="single")
        event = make_event_with_type(et)
        m = make_membership()

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        acsi_item = ExtraItem.objects.get(name="ACSI Membership")
        assert acsi_item in contribution.extra_items.all()

    def test_weekly_course_does_not_add_acsi_extra_item(self, student_client, student_user, world_data):
        """Weekly courses are exempt from the ACSI card requirement — no
        ACSI extra item is attached, even for a user with no card at all."""
        et = make_event_type(frequency="weekly")
        event = make_event_with_type(et)
        m = make_membership()

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.extra_items.count() == 0

    def test_partner_extra_items_included_in_response(
        self, world_data, student_client, student_user, partner_user, db
    ):
        """Regression: twin_contributions is serialized with
        LinkedContributionSerializer, which must expose extra_items too —
        otherwise the frontend crashes reading partner.extra_items."""
        # frequency="single": weekly courses are exempt from the ACSI item.
        et = make_event_type(frequency="single")
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader)
        et.partner_roles.add(follower)
        et.save()
        event = make_event_with_type(et)
        event.capacity = 20
        event.save()
        m = make_membership()
        payload = {
            "membership_id": m.pk,
            "role_id": leader.id,
            "partner_email": "partner@email.com",
            "partner_id": partner_user.id,
            "event_id": event.id,
        }

        response = student_client.post(LIST_URL, payload, format="json")

        assert response.status_code == http_status.HTTP_201_CREATED
        assert "extra_items" in response.data
        assert len(response.data["twin_contributions"]) == 1
        assert "extra_items" in response.data["twin_contributions"][0]
        assert [i["name"] for i in response.data["twin_contributions"][0]["extra_items"]] == ["ACSI Membership"]


# ── Grand total: extra items + discounts ───────────────────────────────────────

class TestExtraItemsGrandTotal:
    """The event's discount (COUPLE-style, admin-applied) must only ever
    apply to the event amount — the ACSI membership extra item rides on
    top, undiscounted."""

    def test_extra_item_added_then_discount_applied_by_admin(
        self, world_data, student_client, student_user, admin_client, db
    ):
        from membership.models import Discount

        # frequency="single": weekly courses are exempt from the ACSI item.
        et = make_event_type(frequency="single")
        event = make_event_with_type(et)
        event.name = "Bounce Festival"
        event.save()

        m = make_membership(name="Bounce Festival Early Bird", contribution=140)
        event.memberships.add(m)

        discount = Discount.objects.create(name="couple", name_ext="couple", amount="10.00", rate=0)

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.id}, format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        contribution_id = response.data["id"]

        # No discount yet — event amount (140) + ACSI extra item (5) = 145
        admin_detail_url = f"/api/booking/contributions/{contribution_id}/"
        res = admin_client.get(admin_detail_url)
        assert float(res.data["discounted_amount"]) == pytest.approx(145.0)

        # Admin attaches the couple discount to the contribution
        res = admin_client.patch(admin_detail_url, {"discount_ids": [discount.pk]}, format="json")
        assert res.status_code == http_status.HTTP_200_OK

        # 140 - 10 (flat discount on the event) + 5 (undiscounted extra item) = 135
        res = admin_client.get(admin_detail_url)
        assert float(res.data["discounted_amount"]) == pytest.approx(135.0)


# ── Spot available notification ────────────────────────────────────────────────

class TestSpotAvailableNotification:
    """
    When an ACCEPTED contribution is cancelled, notify the correct WAITING user.

    - If available_spot < 1 → no notification
    - If balanced (or no roles) → notify oldest WAITING overall
    - If imbalanced → notify oldest WAITING for the minority role
    """

    def _make_couple_event(self, capacity=20, extras=0):
        et = make_event_type()
        et.partners = 2
        leader = PartnerRole.objects.get(name='Leader')
        follower = PartnerRole.objects.get(name='Follower')
        et.partner_roles.add(leader, follower)
        et.save()
        event = make_event_with_type(et)
        event.capacity = capacity
        event.extras = extras
        event.accepted_roles.set([leader, follower])
        event.save()
        return event, leader, follower

    def _contribution(self, user, event, status, role=None):
        c = Contribution.objects.create(amount=50, user=user, status=status, role=role)
        c.events.add(event)
        return c

    def test_oldest_waiting_notified_when_accepted_cancelled(
        self, world_data, student_user, subject_user, db
    ):
        from django.core import mail

        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 20
        event.save()
        accepted = self._contribution(subject_user, event, ContributionStatus.ACCEPTED)
        self._contribution(student_user, event, ContributionStatus.WAITING)

        accepted.status = ContributionStatus.CANCELLED
        accepted.save()

        spot_emails = [e for e in mail.outbox if "disponibile" in e.subject]
        assert len(spot_emails) == 1
        assert student_user.email in spot_emails[0].to
        waiting_c = Contribution.objects.filter(user=student_user, events=event).first()
        assert waiting_c.status == ContributionStatus.ACCEPTED

    def test_only_oldest_waiting_notified_not_newer(
        self, world_data, student_user, subject_user, partner_user, db
    ):
        from django.core import mail
        from datetime import timedelta

        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 20
        event.save()
        accepted = self._contribution(subject_user, event, ContributionStatus.ACCEPTED)
        older = self._contribution(student_user, event, ContributionStatus.WAITING)
        newer = self._contribution(partner_user, event, ContributionStatus.WAITING)
        Contribution.objects.filter(pk=older.pk).update(date=older.date - timedelta(hours=1))

        accepted.status = ContributionStatus.CANCELLED
        accepted.save()

        spot_emails = [e for e in mail.outbox if "disponibile" in e.subject]
        assert len(spot_emails) == 1
        assert student_user.email in spot_emails[0].to
        assert partner_user.email not in {e.to[0] for e in spot_emails}
        older.refresh_from_db()
        assert older.status == ContributionStatus.ACCEPTED
        newer.refresh_from_db()
        assert newer.status == ContributionStatus.WAITING

    def test_no_email_when_no_waiting_contributions(
        self, world_data, subject_user, db
    ):
        from django.core import mail

        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 20
        event.save()
        accepted = self._contribution(subject_user, event, ContributionStatus.ACCEPTED)

        accepted.status = ContributionStatus.CANCELLED
        accepted.save()

        assert not any("disponibile" in e.subject for e in mail.outbox)

    def test_no_email_when_no_available_spot(
        self, world_data, student_user, subject_user, db
    ):
        """available_spot = capacity - PAYED; if 0 we should stay silent."""
        from django.core import mail

        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 1
        event.save()
        other = User.objects.create_user(email="other@test.com", password="pass", is_active=True)
        self._contribution(other, event, ContributionStatus.PAYED)
        accepted = self._contribution(subject_user, event, ContributionStatus.ACCEPTED)
        self._contribution(student_user, event, ContributionStatus.WAITING)

        accepted.status = ContributionStatus.CANCELLED
        accepted.save()

        assert not any("disponibile" in e.subject for e in mail.outbox)

    def test_non_accepted_cancellation_does_not_notify(
        self, world_data, student_user, subject_user, db
    ):
        from django.core import mail

        et = make_event_type()
        event = make_event_with_type(et)
        event.capacity = 20
        event.save()
        received = self._contribution(subject_user, event, ContributionStatus.RECEIVED)
        self._contribution(student_user, event, ContributionStatus.WAITING)

        received.status = ContributionStatus.CANCELLED
        received.save()

        assert not any("disponibile" in e.subject for e in mail.outbox)

    def test_imbalanced_event_notifies_minority_role(
        self, world_data, student_user, subject_user, db
    ):
        """
        Leaders=2 ACCEPTED, Followers=0, extras=0 → imbalanced.
        Cancel one leader → leaders=1 > 0+0 → still imbalanced.
        Minority role is follower → notify oldest WAITING follower.
        """
        from django.core import mail

        event, leader, follower = self._make_couple_event(capacity=20, extras=0)
        other = User.objects.create_user(email="other@test.com", password="pass", is_active=True)
        waiting_leader_user = User.objects.create_user(email="wl@test.com", password="pass", is_active=True)

        self._contribution(other, event, ContributionStatus.ACCEPTED, role=leader)
        accepted_leader = self._contribution(subject_user, event, ContributionStatus.ACCEPTED, role=leader)
        self._contribution(student_user, event, ContributionStatus.WAITING, role=follower)
        self._contribution(waiting_leader_user, event, ContributionStatus.WAITING, role=leader)

        accepted_leader.status = ContributionStatus.CANCELLED
        accepted_leader.save()

        spot_emails = [e for e in mail.outbox if "disponibile" in e.subject]
        assert len(spot_emails) == 1
        assert student_user.email in spot_emails[0].to
        promoted = Contribution.objects.filter(user=student_user, events=event).first()
        assert promoted.status == ContributionStatus.ACCEPTED

    def test_freed_spot_promotes_oldest_waiting(self, world_data, db):
        """
        All through the API: with extras=2, leaders 1 and 2 are accepted and
        leaders 3 and 4 wait. Leader 1 cancels → the quota has room again →
        the oldest waiting (leader 3) is promoted and notified, leader 4
        keeps waiting.
        """
        from django.core import mail
        from datetime import timedelta
        from rest_framework.test import APIClient

        event, leader, _ = self._make_couple_event(capacity=20, extras=2)
        m = make_membership()

        def register(email):
            user = User.objects.create_user(email=email, password="pass", is_active=True)
            client = APIClient()
            client.force_authenticate(user=user)
            res = client.post(
                LIST_URL, {"membership_id": m.pk, "role_id": leader.id, "event_id": event.id},
                format="json",
            )
            assert res.status_code == http_status.HTTP_201_CREATED
            return user, client, Contribution.objects.get(pk=res.data["id"])

        _, l1_client, l1 = register("l1@test.com")
        _, _, l2 = register("l2@test.com")
        l3_user, _, l3 = register("l3@test.com")
        _, _, l4 = register("l4@test.com")

        assert [c.status for c in (l1, l2)] == [ContributionStatus.ACCEPTED] * 2
        assert [c.status for c in (l3, l4)] == [ContributionStatus.WAITING] * 2
        Contribution.objects.filter(pk=l3.pk).update(date=l3.date - timedelta(hours=1))

        mail.outbox.clear()
        res = l1_client.delete(detail_url(l1.pk))
        assert res.status_code == http_status.HTTP_204_NO_CONTENT

        l3.refresh_from_db()
        l4.refresh_from_db()
        assert l3.status == ContributionStatus.ACCEPTED
        assert l4.status == ContributionStatus.WAITING
        spot_emails = [e for e in mail.outbox if "disponibile" in e.subject]
        assert len(spot_emails) == 1
        assert l3_user.email in spot_emails[0].to


# ── User-triggered cancellation ───────────────────────────────────────────────

class TestUserCancellation:

    def _make_contribution(self, user, status=ContributionStatus.RECEIVED):
        m = Membership.objects.create(name="Pass", contribution=50)
        return Contribution.objects.create(user=user, membership=m, amount=50, status=status)

    def test_cancel_sets_status_cancelled(self, student_client, student_user, world_data):
        c = self._make_contribution(student_user, ContributionStatus.ACCEPTED)
        res = student_client.delete(f"{LIST_URL}{c.pk}/")
        assert res.status_code == http_status.HTTP_204_NO_CONTENT
        c.refresh_from_db()
        assert c.status == ContributionStatus.CANCELLED

    def test_cancel_payed_returns_403(self, student_client, student_user, world_data):
        c = self._make_contribution(student_user, ContributionStatus.PAYED)
        res = student_client.delete(f"{LIST_URL}{c.pk}/")
        assert res.status_code == http_status.HTTP_403_FORBIDDEN
        c.refresh_from_db()
        assert c.status == ContributionStatus.PAYED

    def test_cancel_unauthenticated_returns_401(self, client, student_user, world_data):
        c = self._make_contribution(student_user)
        res = client.delete(f"{LIST_URL}{c.pk}/")
        assert res.status_code == http_status.HTTP_401_UNAUTHORIZED

    def test_cancel_other_users_contribution_returns_404(self, student_client, subject_user, world_data):
        c = self._make_contribution(subject_user)
        res = student_client.delete(f"{LIST_URL}{c.pk}/")
        assert res.status_code == http_status.HTTP_404_NOT_FOUND

    def test_cancel_sends_cancellation_email(self, student_client, student_user, world_data):
        from unittest.mock import patch
        c = self._make_contribution(student_user, ContributionStatus.ACCEPTED)
        with patch('booking.views.send_email.delay') as mock_email:
            student_client.delete(f"{LIST_URL}{c.pk}/")
        mock_email.assert_called_once()
        call_kwargs = mock_email.call_args
        assert call_kwargs[0][0] == student_user.id
        assert call_kwargs[1]['template'] == 'cancellation_email'

    def test_system_cancel_does_not_send_email(self, student_user, world_data):
        """Cancellation via ORM (e.g. expired) must NOT trigger the user email."""
        from unittest.mock import patch
        c = self._make_contribution(student_user, ContributionStatus.ACCEPTED)
        with patch('booking.views.send_email.delay') as mock_email:
            c.status = ContributionStatus.CANCELLED
            c.save()
        mock_email.assert_not_called()


# ── multi_events festival membership validation ───────────────────────────────

class TestMultiEventsFestivalValidation:
    """
    For a multi_events festival _validate_membership_events must only verify
    that the membership is linked to the festival and skip all type-rule and
    max-events checks. A fixed-choice festival now books through the
    dedicated book-festival endpoint, which requires level_id — these tests
    don't exercise level-scoped children/capacity, so festival.level_id
    (set by make_event_with_type) is enough to satisfy the field.
    """

    def _make_festival(self):
        et = make_event_type()
        festival = make_event_with_type(et)
        festival.multi_events = True
        festival.save()
        return festival

    def test_linked_membership_returns_201(self, student_client, world_data):
        festival = self._make_festival()
        m = make_membership()
        festival.memberships.add(m)
        res = student_client.post(
            BOOK_FESTIVAL_URL,
            {"membership_id": m.pk, "event_id": festival.pk, "level_id": festival.level_id},
            format="json",
        )
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_unlinked_membership_returns_400(self, student_client, world_data):
        festival = self._make_festival()
        m = make_membership()
        # m is NOT linked to festival.memberships
        res = student_client.post(
            BOOK_FESTIVAL_URL,
            {"membership_id": m.pk, "event_id": festival.pk, "level_id": festival.level_id},
            format="json",
        )
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_type_rules_skipped_for_multi_events(self, student_client, world_data):
        """A membership restricted to a different event type must still be accepted
        when the event is a multi_events festival and the membership is linked."""
        festival = self._make_festival()
        other_et = make_event_type()
        m = make_membership()
        # Rule covers only other_et, not the festival's event type
        MembershipRule.objects.create(membership=m, event_type=other_et, max_events=1)
        festival.memberships.add(m)
        res = student_client.post(
            BOOK_FESTIVAL_URL,
            {"membership_id": m.pk, "event_id": festival.pk, "level_id": festival.level_id},
            format="json",
        )
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_error_message_mentions_membership_name(self, student_client, world_data):
        festival = self._make_festival()
        m = make_membership(name="FestivalPass")
        res = student_client.post(
            BOOK_FESTIVAL_URL,
            {"membership_id": m.pk, "event_id": festival.pk, "level_id": festival.level_id},
            format="json",
        )
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST
        assert "FestivalPass" in str(res.data)


# ── Membership booking window (start_date / end_date) ─────────────────────────

class TestMembershipBookingWindow:
    """
    A membership with a start_date / end_date window can only be booked while
    now falls inside the window. Null bounds are open-ended.
    """

    def _windowed_membership(self, start=None, end=None, **overrides):
        now = timezone.now()
        return Membership.objects.create(
            name=overrides.pop("name", "Windowed"),
            contribution=overrides.pop("contribution", 50),
            start_date=now + timedelta(days=start) if start is not None else None,
            end_date=now + timedelta(days=end) if end is not None else None,
            **overrides,
        )

    def test_booking_within_window_returns_201(self, student_client, db):
        m = self._windowed_membership(start=-1, end=1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_booking_without_window_returns_201(self, student_client, db):
        m = self._windowed_membership()
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_booking_expired_membership_returns_400(self, student_client, db):
        m = self._windowed_membership(end=-1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_booking_not_yet_open_membership_returns_400(self, student_client, db):
        m = self._windowed_membership(start=1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_booking_with_only_past_start_returns_201(self, student_client, db):
        m = self._windowed_membership(start=-1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_booking_with_only_future_end_returns_201(self, student_client, db):
        m = self._windowed_membership(end=1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_expired_membership_creates_no_contribution(self, student_client, student_user, db):
        m = self._windowed_membership(end=-1)
        student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert not Contribution.objects.filter(user=student_user).exists()

    def test_booking_event_with_expired_membership_returns_400(self, student_client, world_data, db):
        et = make_event_type()
        event = make_event_with_type(et)
        m = self._windowed_membership(end=-1)
        res = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.pk}, format="json",
        )
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_booking_event_within_window_returns_201(self, student_client, world_data, db):
        et = make_event_type()
        event = make_event_with_type(et)
        m = self._windowed_membership(start=-1, end=30)
        res = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": event.pk}, format="json",
        )
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_error_mentions_membership_field(self, student_client, db):
        m = self._windowed_membership(end=-1)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert "membership_id" in res.data


class TestMembershipMaxPacksBookingValidation:
    """
    A membership with max_packs set can't be booked once its non-cancelled
    contributions reach that cap, even while its booking window is open.
    """

    def _capped_membership(self, max_packs, **overrides):
        return Membership.objects.create(
            name=overrides.pop("name", "Capped"),
            contribution=overrides.pop("contribution", 50),
            max_packs=max_packs,
            **overrides,
        )

    def test_booking_under_cap_returns_201(self, student_client, db):
        m = self._capped_membership(max_packs=2)
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=m)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_booking_at_cap_returns_400(self, student_client, db):
        m = self._capped_membership(max_packs=1)
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=m)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_cancelled_contributions_do_not_count_toward_cap(self, student_client, db):
        m = self._capped_membership(max_packs=1)
        Contribution.objects.create(
            amount=50, user=User.objects.create_user(email="other@bounce.com"),
            membership=m, status=ContributionStatus.CANCELLED,
        )
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_booking_at_cap_with_future_end_date_still_returns_400(self, student_client, db):
        m = self._capped_membership(max_packs=1, end_date=timezone.now() + timedelta(days=30))
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=m)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_max_packs_zero_is_treated_as_no_cap(self, student_client, db):
        m = self._capped_membership(max_packs=0)
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=m)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_booking_without_max_packs_returns_201(self, student_client, db):
        m = self._capped_membership(max_packs=None)
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=m)
        res = student_client.post(LIST_URL, {"membership_id": m.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED


class TestMembershipPackGroupBookingValidation:
    """Memberships sharing a pack_group tag share one combined max_packs
    cap: booking one tagged membership is blocked once contributions on
    ANY membership in the group reach that cap."""

    def _grouped_membership(self, max_packs, pack_group, **overrides):
        return Membership.objects.create(
            name=overrides.pop("name", "Early Bird"),
            contribution=overrides.pop("contribution", 50),
            max_packs=max_packs,
            pack_group=pack_group,
            **overrides,
        )

    def test_booking_blocked_once_combined_group_contributions_reach_cap(self, student_client, db):
        a = self._grouped_membership(max_packs=1, pack_group="early-bird", name="A")
        b = self._grouped_membership(max_packs=1, pack_group="early-bird", name="B")
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=a)
        res = student_client.post(LIST_URL, {"membership_id": b.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_booking_allowed_under_combined_group_cap(self, student_client, db):
        a = self._grouped_membership(max_packs=2, pack_group="early-bird", name="A")
        b = self._grouped_membership(max_packs=2, pack_group="early-bird", name="B")
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=a)
        res = student_client.post(LIST_URL, {"membership_id": b.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_ungrouped_membership_unaffected_by_other_groups_cap(self, student_client, db):
        early_bird = self._grouped_membership(max_packs=1, pack_group="early-bird", name="Early Bird")
        normal = Membership.objects.create(name="Normal", contribution=80, max_packs=None, pack_group=None)
        Contribution.objects.create(
            amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=early_bird,
        )
        res = student_client.post(LIST_URL, {"membership_id": normal.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED

    def test_sibling_without_its_own_max_packs_still_blocked_at_group_cap(self, student_client, db):
        a = self._grouped_membership(max_packs=1, pack_group="early-bird", name="A")
        b = self._grouped_membership(max_packs=None, pack_group="early-bird", name="B")
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=a)
        res = student_client.post(LIST_URL, {"membership_id": b.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST


class TestMembershipUnlocksAfterPackGroupBookingValidation:
    """A normal-price pack tagged unlocks_after_pack_group can't be booked
    until the named pack_group's combined cap is reached."""

    def test_booking_blocked_while_referenced_group_has_room(self, student_client, db):
        Membership.objects.create(name="Early Bird", contribution=50, max_packs=2, pack_group="early-bird")
        normal = Membership.objects.create(name="Normal", contribution=80, unlocks_after_pack_group="early-bird")
        res = student_client.post(LIST_URL, {"membership_id": normal.pk}, format="json")
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    def test_booking_allowed_once_referenced_group_is_full(self, student_client, db):
        early_bird = Membership.objects.create(name="Early Bird", contribution=50, max_packs=1, pack_group="early-bird")
        normal = Membership.objects.create(name="Normal", contribution=80, unlocks_after_pack_group="early-bird")
        Contribution.objects.create(amount=50, user=User.objects.create_user(email="other@bounce.com"), membership=early_bird)
        res = student_client.post(LIST_URL, {"membership_id": normal.pk}, format="json")
        assert res.status_code == http_status.HTTP_201_CREATED
