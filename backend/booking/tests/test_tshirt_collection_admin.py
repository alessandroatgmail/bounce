"""
GET /api/booking/tshirt-collections/ — admin-only list of who bought a
t-shirt and whether they've collected it yet (second card on the t-shirt
admin page, after the catalog card — see TShirtTypePanel on the frontend).

PATCH .../<id>/ toggles `collect`; date_collect is managed server-side to
match (set when ticked, cleared when unticked), not user-writable.
"""
from datetime import date

import pytest

from booking.models import Contribution, ContributionStatus, ExtraItem, TShirtCollection, TShirtType
from event.models import Event
from users.models import User
from utils.mock_event import make_event_payload

LIST_URL = '/api/booking/tshirt-collections/'


def detail_url(pk):
    return f'{LIST_URL}{pk}/'


def make_student(email, **overrides):
    local = email.split('@')[0]
    fields = {'first_name': local.capitalize(), 'last_name': 'Test', 'is_active': True, **overrides}
    return User.objects.create_user(email=email, password='StrongPass123!', **fields)


def make_event(**overrides):
    payload = make_event_payload(**overrides)
    for key in ('style_ids', 'genre_ids', 'artist_ids', 'event_ids'):
        payload.pop(key)
    return Event.objects.create(**payload)


def make_tshirt_type(name="Festival Tee", size="M", gender="unisex", color="Black", value=15):
    extra_item = ExtraItem.objects.create(name=name, name_it=name, name_en=name, value=value)
    return TShirtType.objects.create(extra_item=extra_item, size=size, gender=gender, color=color)


def make_collection(user, tshirt_type, status=ContributionStatus.CONFIRMED, collect=False, event=None):
    contribution = Contribution.objects.create(user=user, amount=0, status=status)
    contribution.extra_items.add(tshirt_type.extra_item)
    if event is not None:
        contribution.events.add(event)
    return TShirtCollection.objects.create(contribution=contribution, tshirt=tshirt_type, collect=collect)


class TestTShirtCollectionList:
    def test_student_forbidden(self, student_client):
        res = student_client.get(LIST_URL)
        assert res.status_code == 403

    def test_lists_fields(self, admin_client, world_data):
        user = make_student('buyer@bounce.com')
        tshirt_type = make_tshirt_type()
        make_collection(user, tshirt_type)

        res = admin_client.get(LIST_URL)

        assert res.status_code == 200
        entry = res.data['results'][0]
        assert entry['user']['id'] == user.id
        assert entry['user']['first_name'] == user.first_name
        assert entry['user']['last_name'] == user.last_name
        assert entry['tshirt']['name'] == 'Festival Tee'
        assert entry['tshirt']['size'] == 'M'
        assert entry['tshirt']['gender'] == 'unisex'
        assert entry['tshirt']['color'] == 'Black'
        assert entry['contribution_status'] == ContributionStatus.CONFIRMED
        assert entry['collect'] is False
        assert entry['date_collect'] is None

    def test_excludes_cancelled_contribution(self, admin_client, world_data):
        user = make_student('cancelled@bounce.com')
        tshirt_type = make_tshirt_type()
        make_collection(user, tshirt_type, status=ContributionStatus.CANCELLED)

        res = admin_client.get(LIST_URL)

        assert res.status_code == 200
        assert res.data['count'] == 0

    def test_ordered_by_last_name_first_name(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        user_z = make_student('z@bounce.com', last_name='Zeta')
        user_a = make_student('a@bounce.com', last_name='Alpha')
        make_collection(user_z, tshirt_type)
        make_collection(user_a, tshirt_type)

        res = admin_client.get(LIST_URL)

        assert res.status_code == 200
        last_names = [e['user']['last_name'] for e in res.data['results']]
        assert last_names == ['Alpha', 'Zeta']

    def test_paginated_ten_per_page(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        for i in range(11):
            make_collection(make_student(f'buyer{i}@bounce.com'), tshirt_type)

        res = admin_client.get(LIST_URL)

        assert res.status_code == 200
        assert res.data['count'] == 11
        assert len(res.data['results']) == 10

    def test_filters_by_name_matches_first_name(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        target = make_student('match@bounce.com', first_name='Marco', last_name='Rossi')
        other = make_student('other@bounce.com', first_name='Giulia', last_name='Bianchi')
        make_collection(target, tshirt_type)
        make_collection(other, tshirt_type)

        res = admin_client.get(LIST_URL, {'name': 'marco'})

        assert res.status_code == 200
        assert res.data['count'] == 1
        assert res.data['results'][0]['user']['id'] == target.id

    def test_filters_by_name_matches_last_name(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        target = make_student('match2@bounce.com', first_name='Marco', last_name='Rossi')
        other = make_student('other2@bounce.com', first_name='Giulia', last_name='Bianchi')
        make_collection(target, tshirt_type)
        make_collection(other, tshirt_type)

        res = admin_client.get(LIST_URL, {'name': 'rossi'})

        assert res.status_code == 200
        assert res.data['count'] == 1
        assert res.data['results'][0]['user']['id'] == target.id

    def test_filters_by_status(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        confirmed_user = make_student('confirmed@bounce.com')
        waiting_user = make_student('waiting@bounce.com')
        make_collection(confirmed_user, tshirt_type, status=ContributionStatus.CONFIRMED)
        make_collection(waiting_user, tshirt_type, status=ContributionStatus.WAITING)

        res = admin_client.get(LIST_URL, {'status': ContributionStatus.WAITING})

        assert res.status_code == 200
        assert res.data['count'] == 1
        assert res.data['results'][0]['user']['id'] == waiting_user.id

    def test_filters_by_collect_true(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        collected_user = make_student('collected@bounce.com')
        pending_user = make_student('pending@bounce.com')
        make_collection(collected_user, tshirt_type, collect=True)
        make_collection(pending_user, tshirt_type, collect=False)

        res = admin_client.get(LIST_URL, {'collect': 'true'})

        assert res.status_code == 200
        assert res.data['count'] == 1
        assert res.data['results'][0]['user']['id'] == collected_user.id

    def test_filters_by_collect_false(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        collected_user = make_student('collected2@bounce.com')
        pending_user = make_student('pending2@bounce.com')
        make_collection(collected_user, tshirt_type, collect=True)
        make_collection(pending_user, tshirt_type, collect=False)

        res = admin_client.get(LIST_URL, {'collect': 'false'})

        assert res.status_code == 200
        assert res.data['count'] == 1
        assert res.data['results'][0]['user']['id'] == pending_user.id

    def test_filters_by_parent_event(self, admin_client, world_data):
        tshirt_type = make_tshirt_type()
        target_event = make_event()
        other_event = make_event()
        target_user = make_student('event1@bounce.com')
        other_user = make_student('event2@bounce.com')
        make_collection(target_user, tshirt_type, event=target_event)
        make_collection(other_user, tshirt_type, event=other_event)

        res = admin_client.get(LIST_URL, {'event': target_event.id})

        assert res.status_code == 200
        assert res.data['count'] == 1
        assert res.data['results'][0]['user']['id'] == target_user.id


class TestTShirtCollectionUpdate:
    def test_student_forbidden(self, student_client, world_data):
        user = make_student('buyer2@bounce.com')
        tshirt_type = make_tshirt_type()
        collection = make_collection(user, tshirt_type)

        res = student_client.patch(detail_url(collection.pk), {'collect': True}, format='json')
        assert res.status_code == 403

    def test_marking_collected_sets_date_collect(self, admin_client, world_data):
        user = make_student('buyer3@bounce.com')
        tshirt_type = make_tshirt_type()
        collection = make_collection(user, tshirt_type)

        res = admin_client.patch(detail_url(collection.pk), {'collect': True}, format='json')

        assert res.status_code == 200
        collection.refresh_from_db()
        assert collection.collect is True
        assert collection.date_collect is not None

    def test_unmarking_collected_clears_date_collect(self, admin_client, world_data):
        user = make_student('buyer4@bounce.com')
        tshirt_type = make_tshirt_type()
        collection = make_collection(user, tshirt_type, collect=True)
        collection.date_collect = date(2026, 1, 1)
        collection.save()

        res = admin_client.patch(detail_url(collection.pk), {'collect': False}, format='json')

        assert res.status_code == 200
        collection.refresh_from_db()
        assert collection.collect is False
        assert collection.date_collect is None

    def test_cannot_set_date_collect_directly(self, admin_client, world_data):
        user = make_student('buyer5@bounce.com')
        tshirt_type = make_tshirt_type()
        collection = make_collection(user, tshirt_type)

        res = admin_client.patch(
            detail_url(collection.pk), {'collect': True, 'date_collect': '2020-01-01'}, format='json',
        )

        assert res.status_code == 200
        collection.refresh_from_db()
        assert collection.date_collect.date().isoformat() != '2020-01-01'
