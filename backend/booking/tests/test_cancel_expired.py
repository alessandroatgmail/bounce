import pytest
from datetime import timedelta
from unittest.mock import patch
from django.core import mail
from django.utils import timezone
from django.utils.formats import date_format

from booking.models import AccommodationRoom, AccomodationRoomType, Contribution, ContributionStatus, ExtraItem
from booking.tasks import cancel_expired_contributions
from event.models import Event
from users.models import User
from utils.mock_event import make_event_payload


def make_event(payment_days=7):
    payload = make_event_payload()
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
        payment_days=payment_days,
    )


def make_contribution(user, event, status=ContributionStatus.ACCEPTED, days_ago=0):
    c = Contribution.objects.create(
        user=user,
        amount="50.00",
        status=status,
        date=timezone.now() - timedelta(days=days_ago),
    )
    c.events.set([event])
    return c


class TestCancelExpiredContributions:

    def test_expired_contribution_is_cancelled(self, db, subject_user, world_data):
        event = make_event(payment_days=3)
        contribution = make_contribution(subject_user, event, days_ago=10)

        cancel_expired_contributions()

        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.CANCELLED

    def test_non_expired_contribution_not_cancelled(self, db, subject_user, world_data):
        event = make_event(payment_days=7)
        contribution = make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_today_is_deadline_not_cancelled(self, db, subject_user, world_data):
        # deadline == today means not yet past — still has today to pay
        event = make_event(payment_days=3)
        contribution = make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.ACCEPTED

    def test_non_accepted_status_not_affected(self, db, subject_user, world_data):
        event = make_event(payment_days=3)
        for status in [ContributionStatus.RECEIVED, ContributionStatus.CONFIRMED, ContributionStatus.PAYED]:
            c = make_contribution(subject_user, event, status=status, days_ago=10)
            cancel_expired_contributions()
            c.refresh_from_db()
            assert c.status == status

    def test_contribution_without_event_is_skipped(self, db, subject_user):
        c = Contribution.objects.create(
            user=subject_user,
            amount="50.00",
            status=ContributionStatus.ACCEPTED,
            date=timezone.now() - timedelta(days=30),
        )

        cancel_expired_contributions()

        c.refresh_from_db()
        assert c.status == ContributionStatus.ACCEPTED

    def test_expired_contribution_sends_email(self, db, subject_user, world_data):
        event = make_event(payment_days=3)
        make_contribution(subject_user, event, days_ago=10)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert subject_user.email in mail.outbox[0].to

    def test_only_expired_contributions_are_cancelled(self, db, subject_user, world_data):
        event = make_event(payment_days=5)
        expired = make_contribution(subject_user, event, days_ago=10)
        not_expired = make_contribution(subject_user, event, days_ago=2)

        cancel_expired_contributions()

        expired.refresh_from_db()
        not_expired.refresh_from_db()
        assert expired.status == ContributionStatus.CANCELLED
        assert not_expired.status == ContributionStatus.ACCEPTED

    def test_multiple_expired_send_one_email_each(self, db, subject_user, world_data):
        event = make_event(payment_days=3)
        make_contribution(subject_user, event, days_ago=10)
        make_contribution(subject_user, event, days_ago=15)

        cancel_expired_contributions()

        assert len(mail.outbox) == 2

    def test_cancelled_email_uses_event_from_email_when_set(self, db, subject_user, world_data):
        event = make_event(payment_days=3)
        event.from_email = 'festival@bounce.com'
        event.save(update_fields=['from_email'])
        make_contribution(subject_user, event, days_ago=10)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert mail.outbox[0].from_email == 'festival@bounce.com'

    def test_cancelled_email_falls_back_to_default_when_event_from_email_blank(self, db, subject_user, world_data):
        from django.conf import settings

        event = make_event(payment_days=3)
        make_contribution(subject_user, event, days_ago=10)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert mail.outbox[0].from_email == settings.DEFAULT_FROM_EMAIL


class TestExpiryReminderEmail:

    def test_reminder_sent_two_days_before_deadline(self, db, subject_user, world_data):
        # payment_days=5, date=3 days ago → deadline in 2 days
        event = make_event(payment_days=5)
        make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert subject_user.email in mail.outbox[0].to

    def test_reminder_sent_four_days_before_deadline(self, db, subject_user, world_data):
        # payment_days=7, date=3 days ago → deadline in 4 days
        event = make_event(payment_days=7)
        make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert subject_user.email in mail.outbox[0].to

    def test_reminder_not_sent_three_days_before_deadline(self, db, subject_user, world_data):
        # payment_days=5, date=2 days ago → deadline in 3 days
        event = make_event(payment_days=5)
        make_contribution(subject_user, event, days_ago=2)

        cancel_expired_contributions()

        assert len(mail.outbox) == 0

    def test_reminder_not_sent_one_day_before_deadline(self, db, subject_user, world_data):
        # payment_days=5, date=4 days ago → deadline tomorrow
        event = make_event(payment_days=5)
        make_contribution(subject_user, event, days_ago=4)

        cancel_expired_contributions()

        assert len(mail.outbox) == 0

    def test_reminder_not_sent_for_already_expired(self, db, subject_user, world_data):
        # expired contribution gets cancelled, not a reminder
        event = make_event(payment_days=3)
        contribution = make_contribution(subject_user, event, days_ago=10)

        cancel_expired_contributions()

        contribution.refresh_from_db()
        assert contribution.status == ContributionStatus.CANCELLED
        # email is the cancellation one, not reminder
        assert len(mail.outbox) == 1

    def test_reminder_not_sent_for_non_accepted_status(self, db, subject_user, world_data):
        # RECEIVED contribution 3 days before deadline → no reminder
        event = make_event(payment_days=5)
        make_contribution(subject_user, event, status=ContributionStatus.RECEIVED, days_ago=3)

        cancel_expired_contributions()

        assert len(mail.outbox) == 0

    def test_multiple_reminders_due_send_one_each(self, db, subject_user, world_data):
        event = make_event(payment_days=5)
        make_contribution(subject_user, event, days_ago=3)
        make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        assert len(mail.outbox) == 2

    def test_last_call_reminder_flags_context_as_last_call(self, db, subject_user, world_data):
        from post_office.models import EmailTemplate

        template = EmailTemplate.objects.get(
            name='contribution_expiry_reminder_email', language=subject_user.language
        )
        template.subject += '{% if last_call %} LAST CALL{% endif %}'
        template.save()

        # payment_days=5, date=3 days ago → deadline in 2 days (last call)
        event = make_event(payment_days=5)
        make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert 'LAST CALL' in mail.outbox[0].subject

    def test_first_reminder_does_not_flag_context_as_last_call(self, db, subject_user, world_data):
        from post_office.models import EmailTemplate

        template = EmailTemplate.objects.get(
            name='contribution_expiry_reminder_email', language=subject_user.language
        )
        template.subject += '{% if last_call %} LAST CALL{% endif %}'
        template.save()

        # payment_days=7, date=3 days ago → deadline in 4 days (first reminder)
        event = make_event(payment_days=7)
        make_contribution(subject_user, event, days_ago=3)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert 'LAST CALL' not in mail.outbox[0].subject

    def test_reminder_includes_accommodation_room_info(self, db, subject_user, world_data):
        from post_office.models import EmailTemplate

        template = EmailTemplate.objects.get(
            name='contribution_expiry_reminder_email', language=subject_user.language
        )
        template.content += (
            ' {% if accommodation %}Room: {{ accommodation.extra_item_name }} '
            '({{ accommodation.room_type }}){% endif %}'
        )
        template.save()

        event = make_event(payment_days=5)
        extra_item = ExtraItem.objects.create(
            name='Airone', name_it='Airone', name_en='Airone', value=100,
        )
        contribution = make_contribution(subject_user, event, days_ago=3)
        contribution.extra_items.add(extra_item)
        room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=event, type=AccomodationRoomType.FRIENDS,
        )
        room.users.add(subject_user)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert 'Room: Airone (friends)' in mail.outbox[0].body

    def test_reminder_includes_friends_roommates(self, db, subject_user, world_data):
        from post_office.models import EmailTemplate

        template = EmailTemplate.objects.get(
            name='contribution_expiry_reminder_email', language=subject_user.language
        )
        template.content += (
            ' {% for rm in accommodation.roommates %}{{ rm.first_name }} {% endfor %}'
        )
        template.save()

        event = make_event(payment_days=5)
        extra_item = ExtraItem.objects.create(
            name='Airone', name_it='Airone', name_en='Airone', value=100,
        )
        contribution = make_contribution(subject_user, event, days_ago=3)
        contribution.extra_items.add(extra_item)
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!',
            first_name='Marco', is_active=True,
        )
        room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=event, type=AccomodationRoomType.FRIENDS,
        )
        room.users.add(subject_user, roommate)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        assert 'Marco' in mail.outbox[0].body

    def test_reminder_email_includes_deadline(self, db, subject_user, world_data):
        from post_office.models import EmailTemplate

        template = EmailTemplate.objects.get(
            name='contribution_expiry_reminder_email', language=subject_user.language
        )
        template.content += ' Deadline: {{ deadline }}'
        template.html_content += ' Deadline: {{ deadline }}'
        template.save()

        event = make_event(payment_days=5)
        contribution = make_contribution(subject_user, event, days_ago=3)
        expected_deadline = contribution.date.date() + timedelta(days=5)

        cancel_expired_contributions()

        assert len(mail.outbox) == 1
        # Django templates render dates through localized formatting
        # (e.g. "Aug. 22, 2026"), not date.__str__'s ISO form.
        assert date_format(expected_deadline) in mail.outbox[0].body


class TestFriendsRoomNotifiedOnCancellation:

    def test_cancelling_friend_removes_them_from_room_and_notifies_remaining_roommates(
        self, db, subject_user, world_data
    ):
        event = make_event(payment_days=3)
        extra_item = ExtraItem.objects.create(
            name='Airone', name_it='Airone', name_en='Airone', value=100,
        )
        roommate = User.objects.create_user(
            email='roommate@bounce.com', password='StrongPass123!',
            first_name='Marco', is_active=True,
        )
        room = AccommodationRoom.objects.create(
            extra_item=extra_item, event=event, type=AccomodationRoomType.FRIENDS,
        )
        room.users.add(subject_user, roommate)
        contribution = make_contribution(subject_user, event, days_ago=10)
        contribution.extra_items.add(extra_item)

        cancel_expired_contributions()

        room.refresh_from_db()
        assert subject_user not in room.users.all()
        assert roommate in room.users.all()
        assert len(mail.outbox) == 2
        recipients = [set(m.to) for m in mail.outbox]
        assert any(roommate.email in r for r in recipients)
        assert any(subject_user.email in r for r in recipients)


class TestDeadlineUsesAcceptedDate:

    def test_deadline_based_on_accepted_date_not_creation_date(self, db, subject_user, world_data):
        # Created 30 days ago while waiting, but only just accepted now —
        # the 3-day grace period must start from acceptance, not creation.
        event = make_event(payment_days=3)
        c = Contribution.objects.create(
            user=subject_user, amount="50.00", status=ContributionStatus.WAITING,
            date=timezone.now() - timedelta(days=30),
        )
        c.events.set([event])
        c.status = ContributionStatus.ACCEPTED
        c.save()

        cancel_expired_contributions()

        c.refresh_from_db()
        assert c.status == ContributionStatus.ACCEPTED

    def test_deadline_falls_back_to_date_when_accepted_date_missing(self, db, subject_user, world_data):
        # Legacy rows created directly as ACCEPTED never populate
        # accepted_date (the transition happens before the row exists);
        # the deadline must still fall back to `date` for those.
        event = make_event(payment_days=3)
        c = make_contribution(subject_user, event, days_ago=10)
        assert c.accepted_date is None

        cancel_expired_contributions()

        c.refresh_from_db()
        assert c.status == ContributionStatus.CANCELLED
