"""
GET /api/auth/check-email/ — resolves an email to a user id for the
frontend's partner-email lookup (PartnerEmailInput). Must never resolve the
requesting user's own email — naming yourself as your own partner is
rejected at submission time too (see FreeFestivalEventEntrySerializer /
UserContributionSerializer.validate_partner_id), but the live lookup
shouldn't even suggest it's possible in the first place.
"""
import pytest
from django.urls import reverse
from rest_framework import status

from booking.models import AccommodationRoom, AccommodationType, AccomodationRoomType, Booking, Contribution, ExtraItem
from event.models import Event, Location
from users.models import User
from utils.mock_event import make_event_payload
from utils.mock_location import make_location_payload

CHECK_EMAIL_URL = reverse("check-email")
TOKEN_URL = reverse("token_obtain_pair")

pytestmark = pytest.mark.django_db


def make_user(email, password="StrongPass123!", **overrides):
    defaults = {"is_active": True}
    defaults.update(overrides)
    return User.objects.create_user(email=email, password=password, **defaults)


def make_event(**overrides):
    payload = make_event_payload(**overrides)
    for key in ('style_ids', 'genre_ids', 'artist_ids', 'event_ids'):
        payload.pop(key)
    return Event.objects.create(**payload)


def _get_token(client, email, password):
    resp = client.post(TOKEN_URL, {"email": email, "password": password})
    return resp.data["access"]


def _authenticated_client(client, user, password="StrongPass123!"):
    token = _get_token(client, user.email, password)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


class TestCheckEmail:
    def test_finds_another_active_user(self, client):
        requester = make_user("requester@bounce.com")
        other = make_user("other@bounce.com", first_name="Other", last_name="Student")
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": other.email})

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == other.pk
        assert response.data["first_name"] == "Other"
        assert response.data["last_name"] == "Student"

    def test_own_email_returns_404(self, client):
        requester = make_user("requester2@bounce.com")
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": requester.email})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_own_email_different_case_returns_404(self, client):
        requester = make_user("requester3@bounce.com")
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": requester.email.upper()})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_inactive_user_returns_404(self, client):
        requester = make_user("requester4@bounce.com")
        make_user("inactive@bounce.com", is_active=False)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": "inactive@bounce.com"})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_missing_email_returns_400(self, client):
        requester = make_user("requester5@bounce.com")
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL)

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_unauthenticated_returns_401(self, client):
        other = make_user("other2@bounce.com")

        response = client.get(CHECK_EMAIL_URL, {"email": other.email})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED


class TestCheckEmailEventFilter:
    """event_id is optional — when given, a candidate who already has a
    Booking for that event (or, for a festival, any of its children) is
    excluded, since they can't be named as a partner/roommate for
    something they're already independently registered for, under any
    role."""

    def test_candidate_already_booked_for_event_returns_404(self, client, world_data):
        requester = make_user("requester6@bounce.com")
        candidate = make_user("candidate@bounce.com")
        event = make_event()
        Booking.objects.create(user=candidate, event=event)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": event.id})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_candidate_booked_for_a_different_event_is_still_found(self, client, world_data):
        requester = make_user("requester7@bounce.com")
        candidate = make_user("candidate2@bounce.com")
        event = make_event()
        other_event = make_event()
        Booking.objects.create(user=candidate, event=other_event)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": event.id})

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == candidate.pk

    def test_candidate_booked_for_a_child_of_the_given_parent_is_excluded(self, client, world_data):
        """Covers the free-choice festival's "same partner for every
        class" shortcut, where the frontend only has the parent/festival
        id in hand, not any specific chosen child yet."""
        requester = make_user("requester8@bounce.com")
        candidate = make_user("candidate3@bounce.com")
        festival = make_event(multi_events=True, free=True)
        child = make_event()
        festival.events.add(child)
        Booking.objects.create(user=candidate, event=child)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_candidate_booked_for_a_different_class_of_the_same_festival_is_excluded(
        self, client, world_data,
    ):
        """A candidate who already registered for the festival has
        already picked their max_events classes — if a second student
        now tries to name them as partner on some other class they
        *didn't* pick, that must still be blocked: the candidate has no
        Booking for this specific child, only for the ones they actually
        chose, but they're still fully registered for this festival.
        The frontend only has this one specific child's id in hand here
        (the per-class, non-shared partner input), not the festival's."""
        requester = make_user("requester8b@bounce.com")
        candidate = make_user("candidate3b@bounce.com")
        festival = make_event(multi_events=True, free=True)
        chosen_child = make_event()
        other_child = make_event()
        festival.events.add(chosen_child, other_child)
        Booking.objects.create(user=candidate, event=chosen_child)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": other_child.id})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_candidate_booked_for_a_sibling_child_is_still_found(self, client, world_data):
        """Booked under a different parent entirely — not this festival
        at all — so this candidate must still be available."""
        requester = make_user("requester9@bounce.com")
        candidate = make_user("candidate4@bounce.com")
        festival = make_event(multi_events=True, free=True)
        child = make_event()
        festival.events.add(child)
        unrelated_event = make_event()
        Booking.objects.create(user=candidate, event=unrelated_event)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id})

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == candidate.pk

    def test_unknown_event_id_returns_404(self, client, world_data):
        requester = make_user("requester10@bounce.com")
        candidate = make_user("candidate5@bounce.com")
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": 999999})

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_omitted_event_id_behaves_as_before(self, client, world_data):
        requester = make_user("requester11@bounce.com")
        candidate = make_user("candidate6@bounce.com")
        event = make_event()
        Booking.objects.create(user=candidate, event=event)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email})

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == candidate.pk


def make_accommodation_room(event, type=AccomodationRoomType.FRIENDS):
    location = Location.objects.create(**make_location_payload(name="Hotel Airone"))
    extra_item = ExtraItem.objects.create(
        name="Airone Triple", name_it="Airone Tripla", name_en="Airone Triple", value=120,
    )
    AccommodationType.objects.create(
        extra_item=extra_item, location=location, occupants_per_room=3, available_rooms=5,
    )
    return AccommodationRoom.objects.create(extra_item=extra_item, event=event, type=type)


class TestCheckEmailRoomFilter:
    """check=room switches the event_id exclusion from Booking (class
    registration — used for the partner input) to AccommodationRoom (used
    for the roommate input): a candidate already seated in a room for
    this event can't be named as a new roommate, even if they have no
    class Booking at all (e.g. they only bought accommodation)."""

    def test_candidate_already_in_a_room_is_excluded(self, client, world_data):
        requester = make_user("requester12@bounce.com")
        candidate = make_user("candidate7@bounce.com")
        festival = make_event(multi_events=True, free=True)
        room = make_accommodation_room(festival)
        room.users.add(candidate)
        _authenticated_client(client, requester)

        response = client.get(
            CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id, "check": "room"},
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_candidate_in_a_room_for_a_different_event_is_still_found(self, client, world_data):
        requester = make_user("requester13@bounce.com")
        candidate = make_user("candidate8@bounce.com")
        festival = make_event(multi_events=True, free=True)
        other_festival = make_event(multi_events=True, free=True)
        room = make_accommodation_room(other_festival)
        room.users.add(candidate)
        _authenticated_client(client, requester)

        response = client.get(
            CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id, "check": "room"},
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == candidate.pk

    def test_candidate_with_only_a_class_booking_is_still_found_for_room_check(self, client, world_data):
        """Has a class Booking for this festival but no accommodation
        room — fine as a roommate, the room check only cares about rooms."""
        requester = make_user("requester14@bounce.com")
        candidate = make_user("candidate9@bounce.com")
        festival = make_event(multi_events=True, free=True)
        Booking.objects.create(user=candidate, event=festival)
        _authenticated_client(client, requester)

        response = client.get(
            CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id, "check": "room"},
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == candidate.pk

    def test_candidate_with_a_contribution_for_this_event_is_excluded_for_room_check(
        self, client, world_data,
    ):
        """A candidate with a Contribution for this festival but no room
        yet can't be named as a roommate either — mirrors
        AccommodationSelectionSerializer.validate()'s own rejection at
        submission time (nothing would ever bill their accommodation
        share once they already have a Contribution with no "later"
        registration left to pick it up), so the student sees this before
        submitting, not only after."""
        requester = make_user("requester16@bounce.com")
        candidate = make_user("candidate11@bounce.com")
        festival = make_event(multi_events=True, free=True)
        contribution = Contribution.objects.create(user=candidate, amount=0)
        contribution.events.add(festival)
        _authenticated_client(client, requester)

        response = client.get(
            CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id, "check": "room"},
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.data["reason"] == "already_booked"

    def test_candidate_already_in_a_room_reason_is_already_in_room(self, client, world_data):
        """The pre-existing room-exclusion case now carries a `reason` too
        (distinct from `already_booked` above) — the frontend tells the
        two apart to show the right message in the "Continua" popup."""
        requester = make_user("requester17@bounce.com")
        candidate = make_user("candidate12@bounce.com")
        festival = make_event(multi_events=True, free=True)
        room = make_accommodation_room(festival)
        room.users.add(candidate)
        _authenticated_client(client, requester)

        response = client.get(
            CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id, "check": "room"},
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.data["reason"] == "already_in_room"

    def test_candidate_with_no_account_at_all_has_no_reason(self, client, world_data):
        """No account matches the email at all — not an exclusion, so
        there's no specific reason to report, unlike the two cases above."""
        requester = make_user("requester18@bounce.com")
        festival = make_event(multi_events=True, free=True)
        _authenticated_client(client, requester)

        response = client.get(
            CHECK_EMAIL_URL,
            {"email": "nobody-at-all@bounce.com", "event_id": festival.id, "check": "room"},
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert "reason" not in response.data

    def test_default_check_type_is_still_booking_based(self, client, world_data):
        """Omitting `check` (or passing anything other than "room") keeps
        the existing partner/Booking-based behavior — a candidate seated
        in a room but with no class Booking must still be found."""
        requester = make_user("requester15@bounce.com")
        candidate = make_user("candidate10@bounce.com")
        festival = make_event(multi_events=True, free=True)
        room = make_accommodation_room(festival)
        room.users.add(candidate)
        _authenticated_client(client, requester)

        response = client.get(CHECK_EMAIL_URL, {"email": candidate.email, "event_id": festival.id})

        assert response.status_code == status.HTTP_200_OK
        assert response.data["id"] == candidate.pk
