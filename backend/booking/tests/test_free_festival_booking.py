"""
Case 4 — festival, free choice: event.multi_events=True, event.free=True.

Unlike Case 3 (fixed choice: one level + role picked once, applied to
every child at that level — see test_festival_booking.py), a free-choice
festival lets the student pick any set of child events themselves, each
with its own role. That set is submitted as `event_ids` alongside the
usual `event_id` (the festival/parent) on the regular
POST /api/booking/my-memberships/ endpoint — this case was never routed
through the dedicated book-festival/ endpoint, since there's no single
level to apply. Each entry is an object: `{"event_id": ..., "role_id":
...}` — `role_id` is null/omitted for a child whose event type has no
partner role.

Contract under test (nothing else about Case 4 yet — no event_ids,
or the wrong number of event_ids, must be rejected before anything is
created):
- `event_ids` is required when booking a free-choice festival; omitting
  it returns 400.
- The number of entries given (not counting the parent/festival itself)
  must equal the membership's `max_events`; a mismatched count returns
  400.
"""
import pytest
from datetime import timedelta
from django.core import mail
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APIClient

from booking.models import Booking, Contribution, RegistrationLog
from event.models import Event, EventType, PartnerRole
from membership.models import Membership
from users.models import User
from utils.mock_event import make_event_payload
from utils.mock_event_type import make_event_type_payload

pytestmark = pytest.mark.django_db

LIST_URL = "/api/booking/my-memberships/book-free-festival/"


# ── Helpers ───────────────────────────────────────────────────────────────────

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


def make_free_festival(membership, n_children=3):
    """A free-choice multi_events festival (event.free=True) with
    `n_children` child events, linked to `membership` so
    _validate_membership_events accepts it."""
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
    """One `event_ids` list entry — role_id stays null for an event
    whose type has no partner role; partner_id stays null for an event
    booked without a partner."""
    return {"event_id": event.id, "role_id": role_id, "partner_id": partner_id}


# ── event_ids is required ─────────────────────────────────────────────────────

class TestFreeFestivalRequiresEventIds:

    def test_missing_event_ids_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, _children = make_free_festival(m)

        response = student_client.post(
            LIST_URL, {"membership_id": m.pk, "event_id": festival.id}, format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_empty_event_ids_list_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, _children = make_free_festival(m)

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": []},
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0


# ── event_ids count must match the membership's max_events ───────────────────

class TestFreeFestivalEventIdsCountMustMatchMaxEvents:

    def test_too_few_event_ids_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=3)

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": [entry(children[0])]},
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_too_many_event_ids_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(c) for c in children],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_matching_count_is_accepted(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        # The parent festival stays on contribution.events too, same as
        # every other case — that's what the festival's own event card
        # matches against to show "already booked".
        assert set(contribution.events.values_list("id", flat=True)) == {
            festival.id, children[0].id, children[1].id,
        }
        assert Booking.objects.filter(
            user=student_user, event_id__in=[children[0].id, children[1].id],
        ).count() == 2


# ── Membership fix_events are additional, on top of max_events ───────────────

class TestFreeFestivalFixEvents:
    """A membership's fix_events (bonus events bundled with the plan
    regardless of what the student picks — e.g. a festival party) are
    booked alongside whatever was explicitly chosen, on top of
    max_events, not counted against it. max_events=4 with 3 fix_events
    means the student picks exactly 4 themselves and ends up with 7
    events total; only the 4 they picked are ever sent as event_ids."""

    def make_party_events(self, n=3):
        party_type = EventType.objects.create(**make_event_type_payload())
        now = timezone.now()
        return [make_event(party_type, now + timedelta(hours=5 + i)) for i in range(n)]

    def test_books_chosen_events_plus_fixed_events(self, student_client, student_user, world_data):
        m = make_membership(max_events=4)
        festival, children = make_free_festival(m, n_children=4)
        party1, party2, party3 = self.make_party_events()
        m.fix_events.set([party1, party2, party3])

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(c) for c in children],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        chosen_and_fixed = {c.id for c in children} | {party1.id, party2.id, party3.id}
        # The parent festival stays on contribution.events too — that's
        # what the festival's own event card checks for "already booked".
        assert set(contribution.events.values_list("id", flat=True)) == chosen_and_fixed | {festival.id}
        assert Booking.objects.filter(user=student_user, event_id__in=chosen_and_fixed).count() == 7

    def test_chosen_count_still_checked_against_max_events_not_reduced(
        self, student_client, student_user, world_data,
    ):
        """Picking fewer than max_events is still wrong, regardless of
        how many fix_events the plan carries — fix_events never reduce
        how many the student must pick."""
        m = make_membership(max_events=4)
        festival, children = make_free_festival(m, n_children=4)
        party1, party2, party3 = self.make_party_events()
        m.fix_events.set([party1, party2, party3])

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0


class TestFreeFestivalParentBooking:
    """Unlike the per-child Bookings, nothing used to create a Booking row
    for the festival/parent event itself in this flow (case 3's
    book_events_for_contribution always does, since every registrant lands
    on the parent regardless of level — see book_events_for_contribution
    in utils.py). Case 4 needs one too: check-in (scanning at the festival
    entrance, not a specific class) and the partner-availability check on
    /api/auth/check-email/ both key off a Booking existing on the parent
    event id."""

    def test_booking_created_for_the_parent_festival_event(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        parent_booking = Booking.objects.get(user=student_user, event=festival)
        assert parent_booking.contribution_id == contribution.id

    def test_parent_booking_is_waiting_when_a_chosen_class_is_full(
        self, student_client, student_user, partner_client, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        children[0].capacity = 1
        children[0].save()
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id},
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        parent_booking = Booking.objects.get(user=student_user, event=festival)
        assert parent_booking.status == "waiting"

    def test_parent_booking_is_not_duplicated_on_resubmission(
        self, student_client, student_user, world_data,
    ):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=1)
        Booking.objects.create(user=student_user, event=festival)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        assert Booking.objects.filter(user=student_user, event=festival).count() == 1


# ── Partner is per-child, not shared across the whole registration ───────────

class TestFreeFestivalPerEventPartner:
    """Unlike the single-event/fixed-choice-festival case, a free-choice
    festival's partner isn't one value for the whole registration — each
    event_ids entry can name its own partner_id, since the student may
    pair with a different partner (or no partner) per child event."""

    def test_booking_partner_is_set_per_event(
        self, student_client, student_user, partner_user, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], partner_id=partner_user.pk),
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        booking_with_partner = Booking.objects.get(user=student_user, event=children[0])
        booking_without_partner = Booking.objects.get(user=student_user, event=children[1])
        # Named by resolved id, but partner_user hasn't registered for this
        # event themselves — only partner_email is stored at this point
        # (case 2, TestFreeFestivalPartnerLinksWhenTheyRegisterLater, is
        # what sets the FK).
        assert booking_with_partner.partner_email == partner_user.email
        assert booking_with_partner.partner_id is None
        assert booking_without_partner.partner_id is None
        assert booking_without_partner.partner_email is None

    def test_error_is_scoped_to_the_offending_entry_only(
        self, student_client, student_user, partner_client, partner_user, subject_user, world_data,
    ):
        """The already-has-a-partner check runs per entry (not once across
        the whole list), so the response must say which entry is the
        problem instead of one flat message for the whole event_ids list —
        otherwise the frontend can't tell which chosen class to flag (the
        rejection case itself is covered by
        TestFreeFestivalPartnerAlreadyPaired; a same-role clash no longer
        rejects at all — see TestFreeFestivalIncongruentRoleIsAutoCorrected)."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])
        # partners=2 so the plain single-event endpoint (used below to set
        # up a pre-existing partnered booking) accepts a partner_id too.
        festival.event_type.partners = 2
        festival.event_type.save()

        # Partner is already paired with a third user (subject_user) on
        # children[0] — booked outside this festival.
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {
                "membership_id": other_membership.pk, "event_id": children[0].id,
                "role_id": follower.pk, "partner_id": subject_user.pk,
            },
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        errors = response.data["event_ids"]
        assert len(errors) == 2
        assert "partner_id" in errors[0]
        assert errors[1] == {}

    def test_every_offending_entry_is_reported_not_just_the_first(
        self, student_client, student_user, partner_client, partner_user, subject_user, world_data,
    ):
        """Two separately-conflicting entries must both come back flagged
        — the old implementation raised on the first match and silently
        never looked at the rest. Both conflicts are the partner already
        being paired with a third user (subject_user) for that class (see
        TestFreeFestivalPartnerAlreadyPaired)."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])
        festival.event_type.partners = 2
        festival.event_type.save()

        # Partner already paired with a third user (subject_user) on BOTH
        # children — two separate single-event bookings, unrelated to this
        # festival.
        other_membership_1 = make_membership(max_events=1)
        other_membership_2 = make_membership(max_events=1)
        for other_membership, child in [(other_membership_1, children[0]), (other_membership_2, children[1])]:
            setup_response = partner_client.post(
                "/api/booking/my-memberships/",
                {
                    "membership_id": other_membership.pk, "event_id": child.id,
                    "role_id": follower.pk, "partner_id": subject_user.pk,
                },
                format="json",
            )
            assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk, partner_id=partner_user.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        errors = response.data["event_ids"]
        assert "partner_id" in errors[0]
        assert "partner_id" in errors[1]


# ── A chosen class with defined partner roles must get one ─────────────────

class TestFreeFestivalRoleRequired:
    """Unlike the base single-event serializer (gated on
    event_type.partners > 1), a free-festival entry's role requirement is
    gated on whether the child event's type actually defines partner
    roles at all — role_id is optional only for a class with none."""

    def test_role_required_when_event_type_has_partner_roles(
        self, student_client, student_user, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1], role_id=leader.pk)],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        errors = response.data["event_ids"]
        assert "role_id" in errors[0]
        assert errors[1] == {}

    def test_role_still_optional_when_event_type_has_no_partner_roles(
        self, student_client, student_user, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED


# ── Naming a partner who already has a partner elsewhere is still rejected ──

class TestFreeFestivalPartnerAlreadyPaired:
    """A partner who already independently holds their own booking for
    the chosen child event is no longer merged into (this endpoint never
    writes to the partner's own Booking — see
    TestFreeFestivalUnresolvedPartnerEmailIsAccepted and
    TestFreeFestivalPartnerLinksWhenTheyRegisterLater). This is the one
    remaining case still rejected up front: naming someone who's already
    paired with a third person for that class — a validate()-side check
    against their existing booking, independent of anything this endpoint
    writes."""

    def setup_festival_with_roles(self, max_events=2, n_children=2):
        m = make_membership(max_events=max_events)
        festival, children = make_free_festival(m, n_children=n_children)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])
        # partners=2 so the plain single-event endpoint (used below to set
        # up a pre-existing partnered booking) accepts a partner_id too.
        festival.event_type.partners = 2
        festival.event_type.save()
        return m, festival, children, leader, follower

    def test_rejects_partner_who_already_has_a_partner(
        self, student_client, student_user, partner_client, partner_user, subject_user, world_data,
    ):
        m, festival, children, leader, follower = self.setup_festival_with_roles()

        # Partner is already paired with a third user (subject_user) for
        # one of the festival's child events — booked outside this
        # festival, as a regular couple booking.
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {
                "membership_id": other_membership.pk, "event_id": children[0].id,
                "role_id": follower.pk, "partner_id": subject_user.pk,
            },
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.filter(user=student_user).count() == 0


# ── A same-role clash with the partner is auto-corrected, not rejected ──────

class TestFreeFestivalIncongruentRoleIsAutoCorrected:
    """Naming a partner who already independently holds the SAME role for
    this event (e.g. both Leaders) no longer rejects the whole
    registration (see the old behaviour this replaces, previously covered
    by a now-removed test in TestFreeFestivalPerEventPartner) — the
    submitter's own role for that entry is silently swapped to whichever
    role actually complements the partner's, and registration proceeds
    normally. The partner's own booking is left untouched, same as any
    other already-registered partner (see TestFreeFestivalPartnerAlreadyPaired)."""

    def test_same_role_as_partner_is_corrected_to_the_complementary_role(
        self, student_client, student_user, partner_client, partner_user, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])

        # Partner already independently booked as Leader for this event.
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id, "role_id": leader.pk},
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        # Student also picks Leader for this entry — a clash, since the
        # partner is already Leader too. children[1] shares the same
        # event_type as the festival (see make_free_festival), so it also
        # requires a role even though it has no partner of its own.
        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        student_booking = Booking.objects.get(user=student_user, event=children[0])
        # Corrected to Follower, not the Leader actually submitted.
        assert student_booking.role_id == follower.pk
        assert student_booking.partner_email == partner_user.email
        # The partner's own, already-existing booking is untouched.
        partner_booking = Booking.objects.get(user=partner_user, event=children[0])
        assert partner_booking.role_id == leader.pk


# ── A chosen child event can't be one the student is already booked for ─────

class TestFreeFestivalChildAlreadyBooked:
    """Same double-registration rule the single-event path already
    enforces (see validate_event_id/_validate_double_registrations) —
    a child event picked via event_ids must not be one the student
    already holds a contribution for, booked outside this festival."""

    def test_student_already_booked_for_event_returns_400(
        self, student_client, student_user, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        # Student already booked one of the festival's child events
        # directly, outside this festival.
        other_membership = make_membership(max_events=1)
        setup_response = student_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id},
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        # Only the earlier direct booking exists — the rejected attempt
        # must not have created a second contribution.
        assert Contribution.objects.filter(user=student_user).count() == 1


# ── Naming a partner also books the partner on that event ────────────────────

class TestFreeFestivalPartnerBooking:
    """Naming a partner for a child event sets the partner fields
    (partner/role/partner_role/couple) on the booker's own Booking only
    — no Booking is created for the partner themselves (see
    TestFreeFestivalUnresolvedPartnerEmailIsAccepted and
    TestFreeFestivalPartnerLinksWhenTheyRegisterLater). Pairing the same
    partner across several events still sends them a single combined
    email, not one per event — same "one email however many events"
    rule as create_partner_contributions_for_user's activation hook."""

    def make_festival_with_roles(self, max_events=2, n_children=2):
        m = make_membership(max_events=max_events)
        festival, children = make_free_festival(m, n_children=n_children)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])
        return m, festival, children, leader, follower

    def test_students_own_booking_merges_partner_even_if_a_stray_booking_pre_existed(
        self, student_client, student_user, partner_user, world_data,
    ):
        """A Booking row for (student, child_event) can already exist
        outside this contribution (e.g. leftover admin/legacy data) —
        get_or_create's defaults are silently ignored in that case, so the
        partner/role this registration asks for must still be applied
        explicitly to the student's own booking too."""
        m, festival, children, leader, follower = self.make_festival_with_roles()
        Booking.objects.create(user=student_user, event=children[0])

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk, partner_id=partner_user.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        student_booking = Booking.objects.get(user=student_user, event=children[0])
        # partner_user hasn't registered for this event themselves, so
        # only partner_email is set at this point (see
        # TestFreeFestivalPartnerLinksWhenTheyRegisterLater for case 2).
        assert student_booking.partner_email == partner_user.email
        assert student_booking.partner_id is None
        assert student_booking.role_id == leader.pk
        assert student_booking.couple is False
        assert student_booking.contribution is not None

    def test_same_partner_across_events_gets_one_combined_email(
        self, student_client, student_user, partner_user, world_data,
    ):
        m, festival, children, leader, follower = self.make_festival_with_roles()

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk, partner_id=partner_user.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        partner_emails = [e for e in mail.outbox if partner_user.email in e.to]
        assert len(partner_emails) == 1
        assert children[0].name in partner_emails[0].body
        assert children[1].name in partner_emails[0].body

    def test_email_includes_partner_role_and_booker_name(
        self, student_client, student_user, partner_user, world_data,
    ):
        student_user.first_name = "Alice"
        student_user.last_name = "Booker"
        student_user.save()
        m, festival, children, leader, follower = self.make_festival_with_roles()

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk, partner_id=partner_user.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        partner_email = next(e for e in mail.outbox if partner_user.email in e.to)
        # The partner was booked as Follower (the complement of the
        # booker's Leader) on both events — and should be told who added
        # them, not just which classes.
        assert follower.name in partner_email.body
        assert "Alice Booker" in partner_email.body

    def test_email_names_the_festival_itself(
        self, student_client, student_user, partner_user, world_data,
    ):
        """The email only ever named the child class(es) the partner was
        booked on — never which festival they belong to. A student can be
        registered for several free festivals at once, so the partner has
        no way to tell them apart without this."""
        m, festival, children, leader, follower = self.make_festival_with_roles()

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], role_id=leader.pk, partner_id=partner_user.pk),
                    entry(children[1], role_id=leader.pk, partner_id=partner_user.pk),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        partner_email = next(e for e in mail.outbox if partner_user.email in e.to)
        assert festival.name in partner_email.body


# ── On this endpoint, a partner_email with no matching account is allowed ──

class TestFreeFestivalUnresolvedPartnerEmailIsAccepted:
    """A student can name a partner purely by email on this endpoint,
    even if nobody is registered with it yet — no longer rejected. Only
    the student's own Booking is created, carrying partner_email for
    admin to resolve later (see TestFreeFestivalPartnerBooking for the
    case where partner_id *does* resolve, which still creates a
    mirrored Booking for the partner). No Booking placeholder and no
    account are created for the unresolved email. This relaxation is
    specific to this endpoint; the regular/fixed-choice
    UserContributionSerializer path is unchanged and still requires
    partner_email to resolve."""

    def test_unresolved_partner_email_is_accepted(
        self, student_client, student_user, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": None,
                        "partner_id": None, "partner_email": "nope@nowhere.com",
                    },
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.filter(user=student_user).count() == 1

    def test_only_the_students_own_booking_is_created(
        self, student_client, student_user, world_data,
    ):
        """No placeholder Booking is created for the unresolved partner
        (unlike the partner_id-resolves case) — capacity on the
        partner's side is only consumed once they actually register
        themselves."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": None,
                        "partner_id": None, "partner_email": "nope@nowhere.com",
                    },
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        assert Booking.objects.filter(event=children[0]).count() == 1
        student_booking = Booking.objects.get(user=student_user, event=children[0])
        assert student_booking.partner_email == "nope@nowhere.com"
        assert student_booking.partner_id is None
        assert User.objects.filter(email="nope@nowhere.com").exists() is False

    def test_unresolved_partner_email_still_gets_notified(
        self, student_client, student_user, world_data,
    ):
        """Naming a partner purely by email, with no account to resolve
        partner_id to, must still notify that address directly — the
        notification isn't gated on partner_id having resolved."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": None,
                        "partner_id": None, "partner_email": "nope@nowhere.com",
                    },
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        assert any("nope@nowhere.com" in e.to for e in mail.outbox)


# ── The invited partner later registering themselves links both sides ──────

class TestFreeFestivalPartnerLinksWhenTheyRegisterLater:
    """Mirrors the activation-hook pattern used for the fixed-choice path
    (create_partner_contributions_for_user matching Contribution.partner_email
    on account activation), but here the match happens when the invited
    partner makes their own book-free-festival registration for the same
    class — no account-activation hook involved, since the endpoint itself
    is where the match can be made. Nobody writes a Booking for the other
    side ahead of time (see TestFreeFestivalUnresolvedPartnerEmailIsAccepted
    above) — only this later registration reconciles the pairing, on both
    rows at once."""

    def test_partner_registering_later_links_both_bookings_as_a_couple(
        self, student_client, student_user, world_data,
    ):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=1)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": None,
                        "partner_id": None, "partner_email": "future.partner@example.com",
                    },
                ],
            },
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        inviter_booking = Booking.objects.get(user=student_user, event=children[0])
        assert inviter_booking.partner_id is None
        assert inviter_booking.partner_email == "future.partner@example.com"
        assert inviter_booking.couple is False

        partner_user = User.objects.create_user(
            email="future.partner@example.com", password="StrongPass123!",
            is_active=True,
        )
        partner_client = APIClient()
        partner_client.force_authenticate(user=partner_user)

        partner_response = partner_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0])],
            },
            format="json",
        )

        assert partner_response.status_code == http_status.HTTP_201_CREATED
        partner_booking = Booking.objects.get(user=partner_user, event=children[0])
        assert partner_booking.partner_id == student_user.pk
        assert partner_booking.couple is True

        inviter_booking.refresh_from_db()
        assert inviter_booking.partner_id == partner_user.pk
        assert inviter_booking.couple is True

    def test_same_role_as_inviter_is_corrected_when_linked_on_later_registration(
        self, student_client, student_user, world_data,
    ):
        """Unlike TestFreeFestivalIncongruentRoleIsAutoCorrected (which
        only covers a partner NAMED directly in the same request), the
        invited partner here never names the inviter at all — the link
        is made entirely by this merge, which must apply the same
        role-complementing correction on the invited side, or the two
        end up with the same role (e.g. both Follower)."""
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=1)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": follower.pk,
                        "partner_id": None, "partner_email": "future.partner@example.com",
                    },
                ],
            },
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        inviter_booking = Booking.objects.get(user=student_user, event=children[0])
        assert inviter_booking.role_id == follower.pk

        partner_user = User.objects.create_user(
            email="future.partner@example.com", password="StrongPass123!",
            is_active=True,
        )
        partner_client = APIClient()
        partner_client.force_authenticate(user=partner_user)

        partner_response = partner_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0], role_id=follower.pk)],
            },
            format="json",
        )

        assert partner_response.status_code == http_status.HTTP_201_CREATED
        partner_booking = Booking.objects.get(user=partner_user, event=children[0])
        # Corrected to Leader, not the Follower actually submitted — the
        # inviter is Follower, so the two must end up complementary.
        assert partner_booking.role_id == leader.pk
        assert partner_booking.partner_id == student_user.pk
        assert partner_booking.couple is True

        inviter_booking.refresh_from_db()
        assert inviter_booking.role_id == follower.pk
        assert inviter_booking.partner_id == partner_user.pk
        assert inviter_booking.couple is True

    def test_invite_not_linked_when_invited_user_names_a_different_partner(
        self, student_client, student_user, world_data,
    ):
        """The invited user's own submission wins over a standing invite
        from someone else: naming a different partner (even one that
        doesn't resolve to a real account, like a phantom guest email)
        means this registration is NOT what resolves the earlier invite
        — neither side's partner FK should be touched, and the invited
        user's own partner_email must stay exactly what they submitted,
        not get silently overridden by the earlier inviter."""
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=1)
        leader = PartnerRole.objects.get_or_create(name="Leader")[0]
        follower = PartnerRole.objects.get_or_create(name="Follower")[0]
        festival.event_type.partner_roles.set([leader, follower])

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": leader.pk,
                        "partner_id": None, "partner_email": "future.partner@example.com",
                    },
                ],
            },
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        inviter_booking = Booking.objects.get(user=student_user, event=children[0])

        partner_user = User.objects.create_user(
            email="future.partner@example.com", password="StrongPass123!",
            is_active=True,
        )
        partner_client = APIClient()
        partner_client.force_authenticate(user=partner_user)

        partner_response = partner_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": leader.pk,
                        "partner_id": None, "partner_email": "guest4822@external.test",
                    },
                ],
            },
            format="json",
        )

        assert partner_response.status_code == http_status.HTTP_201_CREATED
        partner_booking = Booking.objects.get(user=partner_user, event=children[0])
        assert partner_booking.partner_id is None
        assert partner_booking.couple is False
        assert partner_booking.partner_email == "guest4822@external.test"

        inviter_booking.refresh_from_db()
        assert inviter_booking.partner_id is None
        assert inviter_booking.couple is False
        assert inviter_booking.partner_email == "future.partner@example.com"


# ── Several people can name the same unconfirmed partner without clashing ──

class TestFreeFestivalMultipleInvitesToTheSameUnconfirmedPartner:
    """The partner-already-has-a-partner rejection (see
    TestFreeFestivalPartnerAlreadyPaired) only fires once that person's
    own booking carries the partner FK — which case 1 never sets (see
    TestFreeFestivalUnresolvedPartnerEmailIsAccepted). So several
    different students can each independently name the same
    not-yet-reconciled person as their partner for the same class, and
    none of them is rejected — each just gets their own booking with
    that person's email, same as naming anyone else by email."""

    def test_multiple_students_naming_the_same_unconfirmed_partner_all_succeed(
        self, student_client, student_user, partner_user, world_data,
    ):
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=1)
        class_1 = children[0]

        # A (student_user) registers for class 1, naming B (partner_user)
        # as partner by email — B never registers for this class.
        response_a = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": class_1.id, "role_id": None,
                        "partner_id": None, "partner_email": partner_user.email,
                    },
                ],
            },
            format="json",
        )
        assert response_a.status_code == http_status.HTTP_201_CREATED

        # C registers for the same class, naming A as partner.
        user_c = User.objects.create_user(
            email="c@bounce.com", password="StrongPass123!", is_active=True,
        )
        client_c = APIClient()
        client_c.force_authenticate(user=user_c)
        response_c = client_c.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(class_1, partner_id=student_user.pk)],
            },
            format="json",
        )
        assert response_c.status_code == http_status.HTTP_201_CREATED

        # D registers for the same class too, also naming A as partner.
        user_d = User.objects.create_user(
            email="d@bounce.com", password="StrongPass123!", is_active=True,
        )
        client_d = APIClient()
        client_d.force_authenticate(user=user_d)
        response_d = client_d.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(class_1, partner_id=student_user.pk)],
            },
            format="json",
        )
        assert response_d.status_code == http_status.HTTP_201_CREATED

        # A's own booking is untouched by either — still names B, only by
        # email, exactly as A submitted it.
        a_booking = Booking.objects.get(user=student_user, event=class_1)
        assert a_booking.partner_email == partner_user.email
        assert a_booking.partner_id is None

        # C and D each have their own booking naming A, only by email.
        c_booking = Booking.objects.get(user=user_c, event=class_1)
        assert c_booking.partner_email == student_user.email
        assert c_booking.partner_id is None

        d_booking = Booking.objects.get(user=user_d, event=class_1)
        assert d_booking.partner_email == student_user.email
        assert d_booking.partner_id is None

    def test_commonly_named_partner_registering_later_does_not_merge_ambiguously(
        self, student_client, student_user, world_data,
    ):
        """C and D both name A as their (not-yet-registered) partner for
        the same class. When A later registers for that class, there are
        now two equally valid candidate invites — picking one over the
        other would be an arbitrary guess, not a real resolution, so
        neither should be linked: A's booking stays unpaired, and C/D's
        bookings stay exactly as they submitted them."""
        m = make_membership(max_events=1)
        festival, children = make_free_festival(m, n_children=1)
        class_1 = children[0]

        user_c = User.objects.create_user(
            email="c@bounce.com", password="StrongPass123!", is_active=True,
        )
        client_c = APIClient()
        client_c.force_authenticate(user=user_c)
        response_c = client_c.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(class_1, partner_id=student_user.pk)],
            },
            format="json",
        )
        assert response_c.status_code == http_status.HTTP_201_CREATED

        user_d = User.objects.create_user(
            email="d@bounce.com", password="StrongPass123!", is_active=True,
        )
        client_d = APIClient()
        client_d.force_authenticate(user=user_d)
        response_d = client_d.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(class_1, partner_id=student_user.pk)],
            },
            format="json",
        )
        assert response_d.status_code == http_status.HTTP_201_CREATED

        # A finally registers for the same class, naming nobody.
        response_a = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(class_1)],
            },
            format="json",
        )
        assert response_a.status_code == http_status.HTTP_201_CREATED

        a_booking = Booking.objects.get(user=student_user, event=class_1)
        assert a_booking.partner_id is None
        assert a_booking.couple is False

        c_booking = Booking.objects.get(user=user_c, event=class_1)
        assert c_booking.partner_id is None
        assert c_booking.couple is False

        d_booking = Booking.objects.get(user=user_d, event=class_1)
        assert d_booking.partner_id is None
        assert d_booking.couple is False


class TestFreeFestivalSelfPartner:
    """Mirrors UserContributionSerializer.validate_partner_id's "you can't
    add yourself as partner" guard — FreeFestivalEventEntrySerializer is a
    separate serializer with its own partner_id/partner_email fields, so
    that guard doesn't apply here automatically and needs its own check."""

    def test_self_as_partner_id_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(children[0], partner_id=student_user.pk),
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0

    def test_self_as_partner_email_returns_400(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    {
                        "event_id": children[0].id, "role_id": None,
                        "partner_id": None, "partner_email": student_user.email,
                    },
                    entry(children[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        assert Contribution.objects.count() == 0


# ── A full chosen class puts the whole registration on the waiting list ─────

class TestFreeFestivalWaitingList:
    """A free-festival Contribution is one row covering every chosen
    event — so if even one chosen class is already at capacity, the
    whole registration goes to the waiting list, not just that class.
    The waiting-list email names specifically which chosen class(es)
    triggered it, not the full chosen set."""

    def test_full_child_event_puts_contribution_on_waiting_list(
        self, student_client, student_user, partner_client, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        children[0].capacity = 1
        children[0].save()
        # Someone else already fills children[0]'s only spot, booked
        # independently of this festival.
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id},
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == "waiting"

    def test_create_rolls_back_entirely_if_notification_fails(
        self, student_client, student_user, partner_client, world_data, mocker,
    ):
        """create() must be all-or-nothing: a failure anywhere inside it
        (here, the waiting-list email dispatch — see the kombu/redis
        VersionMismatch incident) must not leave a Contribution/Booking
        behind even though they were already written earlier in the same
        call."""
        mocker.patch(
            "booking.serializers.service._notify_free_festival_waiting_list",
            side_effect=RuntimeError("boom"),
        )
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        children[0].capacity = 1
        children[0].save()
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id},
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        with pytest.raises(RuntimeError):
            student_client.post(
                LIST_URL,
                {
                    "membership_id": m.pk, "event_id": festival.id,
                    "event_ids": [entry(children[0]), entry(children[1])],
                },
                format="json",
            )

        assert Contribution.objects.filter(user=student_user).count() == 0
        assert Booking.objects.filter(user=student_user).count() == 0

    def test_waiting_list_email_names_only_the_full_class(
        self, student_client, student_user, partner_client, world_data,
    ):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        children[0].capacity = 1
        children[0].save()
        other_membership = make_membership(max_events=1)
        partner_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id},
            format="json",
        )

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        student_email = next(e for e in mail.outbox if student_user.email in e.to)
        assert children[0].name in student_email.body
        assert children[1].name not in student_email.body

    def test_no_full_class_keeps_contribution_accepted_and_sends_acceptance_email(
        self, student_client, student_user, world_data,
    ):
        """A fully-accepted free-festival booking gets the same acceptance
        email as any other booking (see service._dispatch_change_status_email),
        not silence."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert contribution.status == "accepted"
        assert any(student_user.email in e.to for e in mail.outbox)

    def test_only_the_full_class_booking_is_marked_waiting(
        self, student_client, student_user, partner_client, world_data,
    ):
        """The contribution as a whole goes to waiting, but Booking.status
        is per class — only the actually-full one should say waiting,
        not the one that still had room."""
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=2)
        children[0].capacity = 1
        children[0].save()
        other_membership = make_membership(max_events=1)
        setup_response = partner_client.post(
            "/api/booking/my-memberships/",
            {"membership_id": other_membership.pk, "event_id": children[0].id},
            format="json",
        )
        assert setup_response.status_code == http_status.HTTP_201_CREATED

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        full_class_booking = Booking.objects.get(user=student_user, event=children[0])
        open_class_booking = Booking.objects.get(user=student_user, event=children[1])
        assert full_class_booking.status == "waiting"
        assert open_class_booking.status == "accepted"

    def test_capacity_fills_from_real_registrations_then_overflow_waits(self, world_data):
        """Same contract as above, but driven by real capacity contention
        across several independent registrations instead of a
        capacity=1 shortcut: 4 classes at capacity 5, filled exactly by
        5 users each picking all 4 — then a 6th user who picks 2 of
        those (now full) plus 2 untouched classes must go to waiting
        overall, with only the 2 full classes marked waiting on their
        own Booking rows."""
        m = make_membership(max_events=4)
        festival, children = make_free_festival(m, n_children=6)
        classes, other_classes = children[:4], children[4:]
        for c in classes:
            c.capacity = 5
            c.save()

        for i in range(5):
            user = User.objects.create_user(
                email=f"filler{i}@bounce.com", password="StrongPass123!", is_active=True,
            )
            client = APIClient()
            client.force_authenticate(user=user)
            response = client.post(
                LIST_URL,
                {
                    "membership_id": m.pk, "event_id": festival.id,
                    "event_ids": [entry(c) for c in classes],
                },
                format="json",
            )
            assert response.status_code == http_status.HTTP_201_CREATED
            assert Contribution.objects.get(pk=response.data["id"]).status == "accepted"

        sixth_user = User.objects.create_user(
            email="sixth@bounce.com", password="StrongPass123!", is_active=True,
        )
        sixth_client = APIClient()
        sixth_client.force_authenticate(user=sixth_user)
        response = sixth_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [
                    entry(classes[0]), entry(classes[1]),
                    entry(other_classes[0]), entry(other_classes[1]),
                ],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        assert Contribution.objects.get(pk=response.data["id"]).status == "waiting"
        assert Booking.objects.get(user=sixth_user, event=classes[0]).status == "waiting"
        assert Booking.objects.get(user=sixth_user, event=classes[1]).status == "waiting"
        assert Booking.objects.get(user=sixth_user, event=other_classes[0]).status == "accepted"
        assert Booking.objects.get(user=sixth_user, event=other_classes[1]).status == "accepted"


# ── Marking a free-festival contribution payed must not book new classes ────

class TestFreeFestivalMarkPayed:
    """Paying only confirms the classes already booked at registration —
    it must not run the fixed-choice/recurring-class booking logic
    (book_events_for_contribution), which would add the festival's other,
    unrelated classes."""

    def test_payed_confirms_chosen_bookings_without_booking_other_classes(
        self, world_data, admin_client,
    ):
        m = make_membership(max_events=4)
        festival, children = make_free_festival(m, n_children=6)
        chosen, untouched = children[:4], children[4:]

        user = User.objects.create_user(
            email="payer@bounce.com", password="StrongPass123!", is_active=True,
        )
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(c) for c in chosen],
            },
            format="json",
        )
        assert response.status_code == http_status.HTTP_201_CREATED
        contribution_id = response.data["id"]

        patch_response = admin_client.patch(
            f"/api/booking/contributions/{contribution_id}/",
            {"status": "payed"},
            format="json",
        )
        assert patch_response.status_code == http_status.HTTP_200_OK

        for c in chosen:
            assert Booking.objects.get(user=user, event=c).status == "confirmed"
        for c in untouched:
            assert not Booking.objects.filter(user=user, event=c).exists()


# ── events_only memberships ("Party Pass") skip event_ids entirely ──────────

class TestFreeFestivalEventsOnlyMembershipSkipsEventIds:
    """An events_only membership (e.g. a "Party Pass") books only its own
    fix_events and was never meant to have the student pick anything from
    the schedule — _festival_child_event/book_events_for_contribution
    already give it that exemption for Case 3 (see service.py and
    utils.py). Case 4 never got the same exemption: `validate()`
    unconditionally rejected an empty event_ids list, so offering this
    membership on a free-choice festival 400ed every time, with the
    frontend never stopping the student first (max_events=0 there means
    "nothing to pick")."""

    def test_empty_event_ids_is_accepted(self, student_client, student_user, world_data):
        m = make_membership(max_events=0, events_only=True)
        festival, _children = make_free_festival(m)
        party_type = EventType.objects.create(**make_event_type_payload())
        party = make_event(party_type, timezone.now() + timedelta(hours=5))
        m.fix_events.set([party])

        response = student_client.post(
            LIST_URL,
            {"membership_id": m.pk, "event_id": festival.id, "event_ids": []},
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        contribution = Contribution.objects.get(pk=response.data["id"])
        assert set(contribution.events.values_list("id", flat=True)) == {festival.id, party.id}
        assert Booking.objects.filter(user=student_user, event_id=party.id).exists()


# ── RegistrationLog records the outcome, not just the raw body ──────────────

class TestFreeFestivalRegistrationLogOutcome:

    def test_successful_booking_records_201_and_no_errors(self, student_client, student_user, world_data):
        m = make_membership(max_events=2)
        festival, children = make_free_festival(m, n_children=3)

        response = student_client.post(
            LIST_URL,
            {
                "membership_id": m.pk, "event_id": festival.id,
                "event_ids": [entry(children[0]), entry(children[1])],
            },
            format="json",
        )

        assert response.status_code == http_status.HTTP_201_CREATED
        log = RegistrationLog.objects.get()
        assert log.status_code == http_status.HTTP_201_CREATED
        assert log.errors is None
