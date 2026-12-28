"""
RegistrationLog — a raw capture of every registration POST (the base
my-memberships create, book-festival, book-free-festival), written before
any validation/processing runs. A fallback to retrieve exactly what a
student submitted even if the request itself gets rejected or something
downstream (email, Celery task) goes wrong — not derived from the
Contribution it may or may not have produced.
"""
import pytest
from rest_framework import status as http_status

from booking.models import RegistrationLog

pytestmark = pytest.mark.django_db

BASE_URL = "/api/booking/my-memberships/"
BOOK_FESTIVAL_URL = BASE_URL + "book-festival/"
BOOK_FREE_FESTIVAL_URL = BASE_URL + "book-free-festival/"


class TestRegistrationLog:
    def test_logs_raw_body_on_base_create_even_when_invalid(self, student_client, student_user):
        response = student_client.post(BASE_URL, {"membership_id": 999999}, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.user == student_user
        assert log.endpoint == "create"
        assert log.body == {"membership_id": 999999}

    def test_logs_raw_body_on_book_festival_even_when_invalid(self, student_client, student_user):
        response = student_client.post(BOOK_FESTIVAL_URL, {"membership_id": 999999}, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.user == student_user
        assert log.endpoint == "book-festival"
        assert log.body == {"membership_id": 999999}

    def test_logs_raw_body_on_book_free_festival_even_when_invalid(self, student_client, student_user):
        response = student_client.post(BOOK_FREE_FESTIVAL_URL, {"membership_id": 999999}, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.user == student_user
        assert log.endpoint == "book-free-festival"
        assert log.body == {"membership_id": 999999}

    def test_each_request_gets_its_own_log_row(self, student_client, student_user):
        student_client.post(BASE_URL, {"membership_id": 1}, format="json")
        student_client.post(BASE_URL, {"membership_id": 2}, format="json")

        assert RegistrationLog.objects.count() == 2


class TestRegistrationLogOutcome:
    """Beyond the raw body, the log also records what the request actually
    resulted in — the response status code, and on a validation failure,
    the same error detail the client got back — so a "still 400 in
    prod"-style report can be diagnosed straight from this table instead
    of cross-referencing whether a Contribution was ever created."""

    def test_records_status_code_and_errors_on_validation_failure(self, student_client, student_user):
        response = student_client.post(BASE_URL, {"membership_id": 999999}, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.status_code == http_status.HTTP_400_BAD_REQUEST
        assert log.errors == response.data

    def test_records_status_code_and_no_errors_on_book_free_festival_failure(
        self, student_client, student_user,
    ):
        response = student_client.post(BOOK_FREE_FESTIVAL_URL, {"membership_id": 999999}, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.status_code == http_status.HTTP_400_BAD_REQUEST
        assert log.errors == response.data


class TestRegistrationLogUserAgent:
    """The log also captures HTTP_USER_AGENT/HTTP_REFERER off the request —
    which device/browser and which page a registration attempt actually
    came from, to tell apart e.g. a stuck mobile client from a genuinely
    reachable code path without guessing from the body alone."""

    def test_records_user_agent_and_referer(self, student_client, student_user):
        response = student_client.post(
            BASE_URL, {"membership_id": 999999}, format="json",
            HTTP_USER_AGENT="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)",
            HTTP_REFERER="https://example.com/events",
        )

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.user_agent == "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
        assert log.referer == "https://example.com/events"

    def test_records_null_user_agent_and_referer_when_absent(self, student_client, student_user):
        response = student_client.post(BASE_URL, {"membership_id": 999999}, format="json")

        assert response.status_code == http_status.HTTP_400_BAD_REQUEST
        log = RegistrationLog.objects.get()
        assert log.user_agent is None
        assert log.referer is None
