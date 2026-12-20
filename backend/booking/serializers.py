from collections import Counter
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection, transaction

from decimal import Decimal
from django.contrib.auth import get_user_model
from . import service
from dateutil.relativedelta import relativedelta
from django.utils import timezone
from django.db.models import Count, Min, Q
from rest_framework import serializers
from config.models import SiteSettings
from django.db.models import Q
from event.models import Event, Level, Location, PartnerRole
from event.serializers import EventSerializer, LocationSerializer
from membership.models import Membership, Discount
from membership.serializers import MembershipSerializer, DiscountSerializer
from .models import AccommodationRoom, AccommodationType, AccomodationRoomType, Booking, BookingStatus, Contribution, ContributionStatus, ExtraItem, TShirtType, TShirtCollection
from .utils import sync_bookings, book_events_for_contribution, _recurring_children_window

# Arbitrary namespace for the advisory lock create() takes on an event's id
# below — just keeps this lock's keyspace from colliding with any other
# pg_advisory_xact_lock(classid, objid) use elsewhere.
ACCOMMODATION_ROOM_LOCK_NAMESPACE = 1001



def _create_tshirt_collections(contribution, extra_items):
    """Ensure a TShirtCollection row exists for each t-shirt ExtraItem among
    extra_items. Idempotent — doesn't touch rows that already exist, so an
    admin's collect/date_collect never gets reset by a later update."""
    for extra_item in extra_items:
        tshirt_type = getattr(extra_item, 'tshirt_type', None)
        if tshirt_type is not None:
            TShirtCollection.objects.get_or_create(contribution=contribution, tshirt=tshirt_type)


def _validate_membership_events(membership, events, field='event_id'):
    """Raise ValidationError if events violate membership rules."""
    # For a multi_events festival, only verify that the membership is linked to it.
    if len(events) == 1 and events[0].multi_events:
        festival = events[0]
        if not festival.memberships.filter(pk=membership.pk).exists():
            raise serializers.ValidationError({
                field: f"Membership '{membership.name}' is not valid for this festival."
            })
        return

    rules = {
        rule.event_type_id: rule
        for rule in membership.membershiprule_set.select_related('event_type').all()
    }
    if rules:
        type_counts = Counter(e.event_type_id for e in events)
        for type_id, count in type_counts.items():
            if type_id not in rules:
                type_name = next(e.event_type.name for e in events if e.event_type_id == type_id)
                raise serializers.ValidationError({
                    field: f"Membership '{membership.name}' does not include events of type '{type_name}'."
                })
            rule = rules[type_id]
            if count > rule.max_events:
                raise serializers.ValidationError({
                    field: (
                        f"Membership '{membership.name}' allows at most {rule.max_events} "
                        f"event(s) of type '{rule.event_type.name}' (got {count})."
                    )
                })
    if membership.max_events > 0 and len(events) > membership.max_events:
        raise serializers.ValidationError({
            field: (
                f"Membership '{membership.name}' allows at most {membership.max_events} "
                f"event(s) in total (got {len(events)})."
            )
        })


class UserBookingSerializer(serializers.ModelSerializer):
    event = EventSerializer(read_only=True)

    class Meta:
        model = Booking
        fields = ['id', 'event']


class BookingSerializer(serializers.ModelSerializer):
    """Staff-only serializer exposing every Booking field for full CRUD."""

    class Meta:
        model = Booking
        fields = [
            'id', 'user', 'event', 'role', 'partner', 'contribution',
            'partner_email', 'partner_role', 'attended', 'couple',
        ]


class ExtraItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExtraItem
        fields = [
            'id', 'name', 'name_it', 'name_en', 'value', 'description', 'description_en', 'description_en_it',
            'expiration_date',
        ]


class AccommodationTypeSerializer(serializers.ModelSerializer):
    """
    Dedicated admin endpoint: creates/updates the billable ExtraItem (nested)
    together with the AccommodationType extension (location/capacity), so
    staff never have to touch the generic /extra-items/ endpoint for this.
    """
    # required stays True (the default) so a non-partial create/PUT without
    # it 400s; a PATCH that omits it is still skipped, since DRF checks the
    # root serializer's `partial` flag before `required` on missing fields.
    extra_item = ExtraItemSerializer()
    location = LocationSerializer(read_only=True)
    location_id = serializers.PrimaryKeyRelatedField(
        queryset=Location.objects.all(), source='location', write_only=True,
    )

    class Meta:
        model = AccommodationType
        fields = ['id', 'extra_item', 'location', 'location_id', 'occupants_per_room', 'available_rooms']

    def create(self, validated_data):
        extra_item_data = validated_data.pop('extra_item')
        extra_item = ExtraItem.objects.create(**extra_item_data)
        return AccommodationType.objects.create(extra_item=extra_item, **validated_data)

    def update(self, instance, validated_data):
        extra_item_data = validated_data.pop('extra_item', None)
        if extra_item_data is not None:
            for key, value in extra_item_data.items():
                setattr(instance.extra_item, key, value)
            instance.extra_item.save()
        return super().update(instance, validated_data)


class TShirtTypeSerializer(serializers.ModelSerializer):
    """
    Dedicated admin endpoint: creates/updates the billable ExtraItem (nested)
    together with the TShirtType extension (size/gender/color), so staff
    never have to touch the generic /extra-items/ endpoint for this.
    """
    extra_item = ExtraItemSerializer()

    class Meta:
        model = TShirtType
        fields = ['id', 'extra_item', 'size', 'gender', 'color']

    def create(self, validated_data):
        extra_item_data = validated_data.pop('extra_item')
        extra_item = ExtraItem.objects.create(**extra_item_data)
        return TShirtType.objects.create(extra_item=extra_item, **validated_data)

    def update(self, instance, validated_data):
        extra_item_data = validated_data.pop('extra_item', None)
        if extra_item_data is not None:
            for key, value in extra_item_data.items():
                setattr(instance.extra_item, key, value)
            instance.extra_item.save()
        return super().update(instance, validated_data)


class TShirtCollectionTShirtTypeSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source='extra_item.name', read_only=True)

    class Meta:
        model = TShirtType
        fields = ['id', 'name', 'size', 'gender', 'color']


class TShirtCollectionSerializer(serializers.ModelSerializer):
    """Admin list of who bought a t-shirt and whether they've collected it.
    Only `collect` is writable — date_collect is managed here, set/cleared
    to match, so there's no separate date picker to keep in sync by hand."""
    user = serializers.SerializerMethodField()
    tshirt = TShirtCollectionTShirtTypeSerializer(read_only=True)
    contribution_status = serializers.CharField(source='contribution.status', read_only=True)

    class Meta:
        model = TShirtCollection
        fields = ['id', 'user', 'tshirt', 'contribution_status', 'collect', 'date_collect']
        read_only_fields = ['date_collect']

    def get_user(self, obj):
        user = obj.contribution.user
        return {'id': user.id, 'first_name': user.first_name, 'last_name': user.last_name}

    def update(self, instance, validated_data):
        if 'collect' in validated_data:
            instance.collect = validated_data['collect']
            instance.date_collect = timezone.now() if instance.collect else None
            instance.save(update_fields=['collect', 'date_collect'])
        return instance


class AccommodationRoomEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = ['id', 'name']


class AccommodationRoomUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ['id', 'email', 'first_name', 'last_name']


class AccommodationRoomSerializer(serializers.ModelSerializer):
    """
    Allocates specific users (occupants) into one physical room instance of
    a given accommodation ExtraItem, for a specific event. Capacity
    (occupants_per_room / available_rooms, both read off the linked
    AccommodationType) is enforced at the model level — here we just
    translate the resulting django ValidationError into a 400.
    """
    extra_item = ExtraItemSerializer(read_only=True)
    extra_item_id = serializers.PrimaryKeyRelatedField(
        queryset=ExtraItem.objects.all(), source='extra_item', write_only=True,
    )
    event = AccommodationRoomEventSerializer(read_only=True)
    event_id = serializers.PrimaryKeyRelatedField(
        queryset=Event.objects.all(), source='event', write_only=True,
    )
    users = AccommodationRoomUserSerializer(many=True, read_only=True)
    user_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=get_user_model().objects.all(), source='users',
        write_only=True, required=False,
    )
    occupation_rate = serializers.SerializerMethodField()
    paid_occupation_rate = serializers.SerializerMethodField()

    class Meta:
        model = AccommodationRoom
        fields = [
            'id', 'extra_item', 'extra_item_id', 'event', 'event_id',
            'users', 'user_ids', 'type', 'occupation_rate', 'paid_occupation_rate',
        ]

    def _occupants_per_room(self, obj):
        accommodation_type = getattr(obj.extra_item, 'accommodation_type', None)
        return accommodation_type.occupants_per_room if accommodation_type else None

    def get_occupation_rate(self, obj):
        capacity = self._occupants_per_room(obj)
        if capacity is None:
            return None
        return f"{obj.users.count()}/{capacity}"

    def get_paid_occupation_rate(self, obj):
        capacity = self._occupants_per_room(obj)
        if capacity is None:
            return None
        # There's no direct link from a room occupant to a Contribution
        # (users are assigned to the room directly) — paid here means the
        # user holds at least one PAYED Contribution for this room's event.
        paid_count = sum(
            1 for user in obj.users.all()
            if Contribution.objects.filter(
                user=user, events=obj.event, status=ContributionStatus.PAYED,
            ).exists()
        )
        return f"{paid_count}/{capacity}"

    def create(self, validated_data):
        users = validated_data.pop('users', [])
        try:
            with transaction.atomic():
                room = AccommodationRoom.objects.create(**validated_data)
                if users:
                    room.users.set(users)
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.messages)
        return room

    def update(self, instance, validated_data):
        users = validated_data.pop('users', None)
        try:
            with transaction.atomic():
                for attr, value in validated_data.items():
                    setattr(instance, attr, value)
                instance.save()
                if users is not None:
                    instance.users.set(users)
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.messages)
        return instance


class AccommodationSelectionSerializer(serializers.Serializer):
    """What a student chooses to request an accommodation extra item: which
    accommodation ExtraItem (room class/location) for a given event, what
    kind of room (AccomodationRoomType), and — only for a "friends" room —
    the roommates, by email. Validation only for now; not yet wired into any
    booking endpoint or persisted as an AccommodationRoom."""
    event_id = serializers.PrimaryKeyRelatedField(queryset=Event.objects.all())
    extra_item_id = serializers.PrimaryKeyRelatedField(queryset=ExtraItem.objects.all())
    type = serializers.ChoiceField(choices=AccomodationRoomType.choices)
    roommate_emails = serializers.ListField(
        child=serializers.EmailField(), required=False, default=list,
    )

    def validate(self, attrs):
        event = attrs['event_id']
        extra_item = attrs['extra_item_id']

        if getattr(extra_item, 'accommodation_type', None) is None:
            raise serializers.ValidationError({
                'extra_item_id': 'This extra item is not an accommodation.'
            })
        if not event.available_extra_items.filter(pk=extra_item.pk).exists():
            raise serializers.ValidationError({
                'extra_item_id': 'This accommodation is not available for this event.'
            })
        if extra_item.expiration_date <= timezone.now():
            raise serializers.ValidationError({
                'extra_item_id': 'This accommodation is no longer available (expired).'
            })

        roommate_emails = attrs.get('roommate_emails') or []
        if attrs['type'] == AccomodationRoomType.FRIENDS:
            if not roommate_emails:
                raise serializers.ValidationError({
                    'roommate_emails': 'You must list your roommates for a friends room.'
                })
            # self.context is {} (not missing "request") for the standalone
            # unit tests in test_accommodation_selection.py that instantiate
            # this serializer directly with no context — current_user stays
            # None there, so the self-roommate check below is simply never
            # exercised rather than raising a KeyError.
            request = self.context.get('request')
            current_user = getattr(request, 'user', None) if request else None
            # A roommate already seated in the SAME room the booker is
            # already in too (seated there earlier by someone else's
            # registration — see create()) is just confirming that
            # existing room, not a conflict — only a DIFFERENT room
            # blocks. Same lookup create() uses to decide join-vs-create.
            existing_room = AccommodationRoom.objects.filter(
                extra_item=extra_item, event=event, type=AccomodationRoomType.FRIENDS, users=current_user,
            ).first() if current_user else None
            roommates = []
            for email in roommate_emails:
                # Checked directly on the raw email first, before the
                # lookup below — current_user is a *different* in-memory
                # instance than whatever that lookup resolves, so this
                # doesn't depend on it succeeding or on model
                # __eq__/pk-equality (same fix as the class-partner
                # self-check in FreeFestivalEventEntrySerializer.validate()).
                if current_user and current_user.email and email.strip().lower() == current_user.email.strip().lower():
                    raise serializers.ValidationError({
                        'roommate_emails': "you can't list yourself as a roommate"
                    })
                roommate = get_user_model().objects.filter(email__iexact=email, is_active=True).first()
                if roommate is None:
                    raise serializers.ValidationError({
                        'roommate_emails': f'No active account is registered with the email "{email}".'
                    })
                if current_user and roommate == current_user:
                    raise serializers.ValidationError({
                        'roommate_emails': "you can't list yourself as a roommate"
                    })
                # A roommate seated here (room.users.add() in create()) never
                # gets the accommodation extra_item added to THEIR OWN
                # contribution — only the booker's (see
                # test_valid_accommodation_bills_the_extra_item). That's fine
                # when they haven't registered for this event yet: they're
                # expected to book later themselves, which bills them
                # properly and joins this same room (create()'s
                # "existing_room" branch). If they already have a
                # Contribution for this event, there's no "later" left for
                # that to happen, so naming them is rejected outright rather
                # than silently seating an unbilled bed — unless they're
                # already sharing current_user's own existing_room: that's
                # just this submission confirming a room current_user is
                # already seated in (see
                # test_friends_room_resubmission_naming_the_original_booker_joins_existing_room),
                # and the named roommate there is typically the booker who
                # already has a Contribution precisely because they made it.
                already_in_existing_room = existing_room and existing_room.users.filter(pk=roommate.pk).exists()
                if not already_in_existing_room and Contribution.objects.filter(user=roommate, events=event).exclude(status=ContributionStatus.CANCELLED).exists():
                    raise serializers.ValidationError({
                        'roommate_emails': (
                            f'"{email}" already registered for this event without a room — pick a '
                            f'different friend, or ask them to contact the secreteria to add the '
                            f'room to their own registration.'
                        )
                    })
                roommate_rooms = AccommodationRoom.objects.filter(event=event, users=roommate)
                if existing_room:
                    roommate_rooms = roommate_rooms.exclude(pk=existing_room.pk)
                if roommate_rooms.exists():
                    raise serializers.ValidationError({
                        'roommate_emails': f'"{email}" is already assigned to a room for this event.'
                    })
                roommates.append(roommate)
            occupants_per_room = extra_item.accommodation_type.occupants_per_room
            if len(roommates) + 1 > occupants_per_room:
                raise serializers.ValidationError({
                    'roommate_emails': (
                        f'This room fits {occupants_per_room} people (including you) '
                        f'— you listed {len(roommates) + 1}.'
                    )
                })
            attrs['roommates'] = roommates
        elif roommate_emails:
            raise serializers.ValidationError({
                'roommate_emails': 'Roommates can only be specified for a friends room.'
            })

        return attrs


class TShirtSelectionSerializer(serializers.Serializer):
    """What a student chooses to request a t-shirt extra item for a given
    event — just which ExtraItem (size/gender/color variant); unlike
    accommodation there's no room type or roommates to pick, since each
    catalog entry already represents one specific t-shirt variant."""
    event_id = serializers.PrimaryKeyRelatedField(queryset=Event.objects.all())
    extra_item_id = serializers.PrimaryKeyRelatedField(queryset=ExtraItem.objects.all())

    def validate(self, attrs):
        event = attrs['event_id']
        extra_item = attrs['extra_item_id']

        if getattr(extra_item, 'tshirt_type', None) is None:
            raise serializers.ValidationError({
                'extra_item_id': 'This extra item is not a t-shirt.'
            })
        if not event.available_extra_items.filter(pk=extra_item.pk).exists():
            raise serializers.ValidationError({
                'extra_item_id': 'This t-shirt is not available for this event.'
            })
        if extra_item.expiration_date <= timezone.now():
            raise serializers.ValidationError({
                'extra_item_id': 'This t-shirt is no longer available (expired).'
            })
        return attrs


class AcsiExtraItemUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ['id', 'first_name', 'last_name', 'acsi_expiration_date']


class AcsiExtraItemSerializer(serializers.ModelSerializer):
    """A contribution carrying the ACSI Membership extra item, annotated with
    event_start_date/event_name (the earliest linked event)."""
    user = AcsiExtraItemUserSerializer(read_only=True)
    event_start_date = serializers.DateTimeField(read_only=True)
    event_name = serializers.CharField(read_only=True)

    class Meta:
        model = Contribution
        fields = ['id', 'user', 'event_start_date', 'event_name']


class ContributionEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = ['id', 'name']


class ContributionPartnerSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ['id', 'first_name', 'last_name', 'email']


class ContributionAdminListSerializer(serializers.ModelSerializer):
    """One row per contribution for the admin Contributions tab — flattened
    fields (full_name, plan, event) rather than nested objects, since this
    is a browsing/filtering table, not a form."""
    full_name = serializers.SerializerMethodField()
    email = serializers.CharField(source='user.email', read_only=True)
    phone = serializers.CharField(source='user.phone', read_only=True)
    plan = serializers.CharField(source='membership.name', read_only=True, default=None)
    event = serializers.SerializerMethodField()

    class Meta:
        model = Contribution
        fields = ['id', 'user', 'full_name', 'email', 'phone', 'date', 'event', 'plan', 'status']

    def get_full_name(self, obj):
        return f"{obj.user.first_name} {obj.user.last_name}".strip()

    def get_event(self, obj):
        names = [event.name for event in obj.events.all()]
        return ", ".join(names) if names else None


class ContributionSerializer(serializers.ModelSerializer):
    events = ContributionEventSerializer(many=True, read_only=True)
    event_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Event.objects.all(), source='events',
        write_only=True, required=False,
    )
    membership = serializers.PrimaryKeyRelatedField(read_only=True, allow_null=True)
    membership_id = serializers.PrimaryKeyRelatedField(
        queryset=Membership.objects.all(), source='membership',
        write_only=True, required=False, allow_null=True,
    )
    upgraded_from = serializers.PrimaryKeyRelatedField(read_only=True, allow_null=True)
    discounts = DiscountSerializer(many=True, read_only=True)
    discount_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Discount.objects.all(), source='discounts',
        write_only=True, required=False,
    )
    extra_items = ExtraItemSerializer(many=True, read_only=True)
    extra_item_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=ExtraItem.objects.all(), source='extra_items',
        write_only=True, required=False,
    )
    discounted_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    partner = ContributionPartnerSerializer(read_only=True)
    partner_id = serializers.PrimaryKeyRelatedField(
        queryset=get_user_model().objects.all(), source='partner',
        write_only=True, required=False, allow_null=True,
    )

    class Meta:
        model = Contribution
        fields = [
            'id', 'status', 'amount', 'user',
            'events', 'event_ids', 'membership', 'membership_id',
            'start_date', 'end_date', 'upgraded_from',
            'discounts', 'discount_ids', 'extra_items', 'extra_item_ids', 'discounted_amount',
            'notes', 'partner', 'partner_id', 'partner_email',
        ]
        read_only_fields = ['start_date', 'end_date', 'upgraded_from']

    def validate(self, attrs):
        membership = attrs.get('membership', self.instance.membership if self.instance else None)
        if 'events' in attrs:
            events = attrs['events']
        elif self.instance:
            events = list(self.instance.events.all())
        else:
            events = []
        # A free-choice festival's `events` legitimately holds the
        # festival itself plus every chosen child class (see
        # FreeFestivalContributionSerializer.create()) — unlike every
        # other contribution kind, where `events` is just the one thing
        # being booked. _validate_membership_events assumes the latter
        # shape, so admin editing one of these (the Prenotazioni card's
        # add/remove-event affordance) is a deliberate override, exempt
        # from it entirely, rather than trying to make that shared,
        # student-booking-path check understand this shape too.
        is_free_festival = any(e.multi_events and e.free for e in events)
        if membership and not is_free_festival:
            _validate_membership_events(membership, events, field='event_ids')
        return attrs

    def create(self, validated_data):
        events = validated_data.pop('events', [])
        discounts = validated_data.pop('discounts', [])
        extra_items = validated_data.pop('extra_items', [])
        contribution = Contribution.objects.create(**validated_data)
        contribution.events.set(events)
        contribution.discounts.set(discounts)
        contribution.extra_items.set(extra_items)
        _create_tshirt_collections(contribution, extra_items)
        if contribution.membership:
            first_event = events[0] if events else None
            start_date, end_date = service._contribution_date_range(
                contribution.membership, first_event, contribution.user,
            )
            if start_date is None:
                start_date = timezone.now()
            if end_date is None and contribution.membership.duration:
                end_date = start_date + relativedelta(months=contribution.membership.duration)
            contribution.start_date = start_date
            update_fields = ['start_date']
            if end_date:
                contribution.end_date = end_date
                update_fields.append('end_date')
            contribution.save(update_fields=update_fields)
        return contribution

    def update(self, instance, validated_data):
        events = validated_data.pop('events', None)
        discounts = validated_data.pop('discounts', None)
        extra_items = validated_data.pop('extra_items', None)
        old_status = instance.status
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if old_status != ContributionStatus.PAYED and instance.status == ContributionStatus.PAYED:
            from booking.utils import send_payment_emails
            send_payment_emails([instance])

        if discounts is not None:
            instance.discounts.set(discounts)

        if extra_items is not None:
            instance.extra_items.set(extra_items)
            _create_tshirt_collections(instance, extra_items)

        if events is not None:
            old_events = set(instance.events.all())
            new_events = set(events)
            festival = next((e for e in old_events | new_events if e.multi_events and e.free), None)
            added_children, removed_children, waiting_child_ids = set(), set(), set()
            if festival is not None:
                added_children = {e for e in new_events - old_events if e.event_set.first() == festival}
                removed_children = {e for e in old_events - new_events if e.event_set.first() == festival}
                # Read before instance.events.set() below — otherwise a
                # newly-added child's own available_spot would count this
                # contribution against itself (see Event.available_spot).
                waiting_child_ids = {c.id for c in added_children if c.available_spot <= 0}

            instance.events.set(events)

            if festival is not None:
                # A free-choice festival's chosen classes are individual
                # Booking rows (see FreeFestivalContributionSerializer.
                # create()), not just this M2M — the admin "add/remove
                # events" card (FestivalManagePage) must keep both in sync.
                for child in added_children:
                    Booking.objects.get_or_create(
                        user=instance.user, event=child,
                        defaults={
                            'contribution': instance,
                            'status': BookingStatus.WAITING if child.id in waiting_child_ids else BookingStatus.ACCEPTED,
                        },
                    )
                if removed_children:
                    Booking.objects.filter(
                        user=instance.user, event__in=removed_children, contribution=instance,
                    ).delete()
            elif instance.status == ContributionStatus.CONFIRMED:
                sync_bookings(
                    instance.user,
                    added_events=new_events - old_events,
                    removed_events=old_events - new_events,
                )

        return instance


class ContributionUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ['first_name', 'last_name', 'email']


class ContributionOverviewTwinSerializer(serializers.ModelSerializer):
    user = ContributionUserSerializer(read_only=True)
    role = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Contribution
        fields = ['id', 'user', 'status', 'date', 'role']


class ContributionOverviewSerializer(ContributionOverviewTwinSerializer):
    twin_contribution = serializers.SerializerMethodField()

    class Meta(ContributionOverviewTwinSerializer.Meta):
        fields = ContributionOverviewTwinSerializer.Meta.fields + ['twin_contribution']

    def get_twin_contribution(self, obj):
        twin = obj.original_contribution or next(iter(obj.twin_contributions.all()), None)
        if twin is None:
            return None
        return ContributionOverviewTwinSerializer(twin).data


class LinkedContributionSerializer(serializers.ModelSerializer):
    """Embedded representation of a related contribution (possibly owned by another user)."""
    events = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    membership = MembershipSerializer(read_only=True)
    discounts = DiscountSerializer(many=True, read_only=True)
    extra_items = ExtraItemSerializer(many=True, read_only=True)
    discounted_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    stripe_payment_enabled = serializers.BooleanField(read_only=True)
    role = serializers.StringRelatedField(read_only=True)
    partner = serializers.StringRelatedField(read_only=True)
    user_email = serializers.EmailField(source='user.email', read_only=True)

    class Meta:
        model = Contribution
        fields = ['id', 'status', 'amount', 'discounted_amount', 'remaining_amount',
                  'stripe_payment_enabled', 'events',
                  'membership', 'discounts', 'extra_items', 'role', 'partner', 'user_email']


class FreeFestivalEventEntrySerializer(serializers.Serializer):
    """One entry of `event_ids` when booking a free-choice festival
    (event.multi_events=True, event.free=True) — unlike the fixed-choice
    case (one level + role + partner for everything), the student picks
    these children individually, each with its own role and partner."""
    event_id = serializers.PrimaryKeyRelatedField(queryset=Event.objects.all())
    role_id = serializers.PrimaryKeyRelatedField(
        queryset=PartnerRole.objects.all(), required=False, allow_null=True,
    )
    partner_id = serializers.PrimaryKeyRelatedField(
        queryset=get_user_model().objects.filter(is_active=True), required=False, allow_null=True,
    )
    # The frontend resolves partner_id client-side as the student types an
    # email, but still sends the raw email alongside it — if resolution
    # never succeeded (typo, unregistered account), partner_id arrives
    # null while this still carries what was typed, so it isn't silently
    # dropped (same rule as UserContributionSerializer.partner_email).
    partner_email = serializers.EmailField(required=False, allow_blank=True, allow_null=True)

    def validate(self, attrs):
        partner_email = attrs.get('partner_email')
        partner = attrs.get('partner_id')
        user = self.context["request"].user
        # Checked directly on the raw email first, before any lookup —
        # self.context['request'].user is a *different* in-memory instance
        # than whatever `partner` resolves to below (fetched by a separate
        # query), so this doesn't depend on that resolution or on model
        # __eq__/pk-equality succeeding at all.
        if partner_email and user.email and partner_email.strip().lower() == user.email.strip().lower():
            raise serializers.ValidationError({
                'partner_id': "you can't add yourself as partner"
            })
        if partner_email and not partner:
            # No account registered with this email is no longer rejected
            # here — the student can name anyone by email; partner_id
            # stays null and partner_email alone carries the invite,
            # resolved later if/when that person registers themselves
            # (see FreeFestivalContributionSerializer.create() and
            # booking/register.py's existing partner_email-only admin
            # rendering).
            partner = get_user_model().objects.filter(
                email__iexact=partner_email, is_active=True,
            ).first()
            if partner is not None:
                attrs['partner_id'] = partner
        if partner and partner == self.context["request"].user:
            raise serializers.ValidationError({
                'partner_id': "you can't add yourself as partner"
            })
        # Each entry only needs its own event_id/partner_id to check this —
        # doing it here (rather than once over the whole event_ids list)
        # means DRF's list serializer validates every entry independently
        # and reports errors per index, so the response can say which
        # chosen class is the problem instead of one flat message for the
        # whole list.
        child_event = attrs['event_id']
        role = attrs.get('role_id')
        user = self.context["request"].user
        # Unlike the base single-event serializer (gated on
        # event_type.partners > 1), this is gated on whether the child
        # actually has partner roles defined at all — a class with none
        # never requires one. Exception: if the user already holds a role
        # for this class (e.g. they were paired in as someone else's
        # partner and are now registering themselves), omitting role_id
        # here just confirms that existing booking rather than making a
        # fresh choice, so it isn't required again.
        if child_event.event_type.partner_roles.exists() and not role:
            existing_own_booking = Booking.objects.filter(user=user, event=child_event).first()
            if not (existing_own_booking and existing_own_booking.role_id is not None):
                raise serializers.ValidationError({
                    'role_id': 'For this event, you must specify a role.'
                })
        if service._validate_double_registrations(user=user, event=child_event):
            raise serializers.ValidationError({
                'event_id': 'User already registered for this event.'
            })
        if partner:
            # The submitter may already hold their own booking for this
            # class — pre-seeded by someone else naming them as partner
            # earlier. Confirming it with that same partner is fine, but
            # create()'s merge never overwrites an existing partner, so
            # switching to a different one here has to be rejected up
            # front instead of being silently kept as-is.
            existing_own_booking = Booking.objects.filter(user=user, event=child_event).first()
            if (
                existing_own_booking
                and existing_own_booking.partner_id is not None
                and existing_own_booking.partner_id != partner.pk
            ):
                raise serializers.ValidationError({
                    'partner_id': 'You are already paired with a different partner for this event.'
                })
            # A partner who already independently holds a booking for this
            # event isn't automatically rejected — only when that existing
            # booking already has its own partner. A same-role clash (e.g.
            # two Leaders) is no longer rejected either — the submitter's
            # own role for this entry is auto-corrected to whichever role
            # actually complements the partner's, so pairing always
            # succeeds rather than erroring (any remaining anomaly is left
            # for admin to resolve, same as elsewhere in this flow).
            # Pushing the partner past their own plan's class limit for
            # this festival is likewise left as an anomaly for admin,
            # rather than blocked here. Either way the new booking never
            # merges into the partner's own (see
            # FreeFestivalContributionSerializer.create()).
            existing_partner_booking = Booking.objects.filter(user=partner, event=child_event).first()
            if existing_partner_booking:
                # Already paired with the submitter themselves (e.g. the
                # submitter pre-seeded this partner earlier, and is now
                # confirming it from their own registration) is a match,
                # not a conflict — only someone else's pairing blocks it.
                if (
                    existing_partner_booking.partner_id is not None
                    and existing_partner_booking.partner_id != user.pk
                ):
                    raise serializers.ValidationError({
                        'partner_id': 'Partner already has a partner for this event.'
                    })
                if existing_partner_booking.role_id is not None and role:
                    complementary_role = (
                        child_event.event_type.partner_roles.exclude(pk=existing_partner_booking.role_id).first()
                    )
                    if complementary_role is not None and role.pk != complementary_role.pk:
                        attrs['role_id'] = complementary_role
        return attrs


class UserContributionSerializer(serializers.ModelSerializer):
    # Whether this serializer accepts / requires a fixed-choice festival
    # event (multi_events=True, free=False). The base serializer rejects
    # that shape — book it through FestivalContributionSerializer
    # (POST .../book-festival/) instead, which flips both flags.
    allows_multi_event_festival = False
    requires_multi_event_festival = False
    # Same idea for a free-choice festival (multi_events=True, free=True) —
    # book it through FreeFestivalContributionSerializer
    # (POST .../book-free-festival/) instead.
    allows_free_festival = False
    requires_free_festival = False

    membership = MembershipSerializer(read_only=True)
    membership_id = serializers.PrimaryKeyRelatedField(
        queryset=Membership.objects.all(), source='membership', write_only=True,
    )
    events = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    event_id = serializers.PrimaryKeyRelatedField(
        queryset=Event.objects.all(), write_only=True, required=False, allow_null=True,
    )
    upgraded_from = serializers.PrimaryKeyRelatedField(read_only=True, allow_null=True)
    original_contribution = LinkedContributionSerializer(read_only=True, allow_null=True)
    twin_contributions = LinkedContributionSerializer(many=True, read_only=True)
    partner_email = serializers.EmailField(required=False)
    partner_id = serializers.PrimaryKeyRelatedField(
        queryset=get_user_model().objects.filter(is_active=True), write_only=True, required=False,
        source="partner"
    )
    partner = serializers.StringRelatedField(read_only=True)
    role_id = serializers.PrimaryKeyRelatedField(write_only=True, required=False, queryset=PartnerRole.objects.all(), source='role')
    role = serializers.StringRelatedField(read_only=True)
    level_id = serializers.PrimaryKeyRelatedField(
        queryset=Level.objects.all(), source='level', write_only=True, required=False, allow_null=True,
    )
    level = serializers.StringRelatedField(read_only=True)
    discounts = DiscountSerializer(many=True, read_only=True)
    discounted_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    stripe_payment_enabled = serializers.BooleanField(read_only=True)
    user_email = serializers.EmailField(source='user.email', read_only=True)
    extra_items = ExtraItemSerializer(many=True, read_only=True)

    class Meta:
        model = Contribution
        fields = [
            'id', 'status', 'user_email', 'membership', 'membership_id', 'events', 'event_id',
            'amount', 'start_date', 'end_date', 'upgraded_from', 'original_contribution',
            'twin_contributions', 'partner_email',
            'partner_id', 'role_id', 'role', 'partner',
            'level_id', 'level',
            'discounts', 'discounted_amount', 'remaining_amount', 'stripe_payment_enabled', 'extra_items',
        ]
        read_only_fields = ['id', 'status', 'amount', 'start_date', 'end_date', 'upgraded_from',
                            'original_contribution', 'twin_contributions']

    def validate_event_id(self, event_id):
        if service._validate_double_registrations(user=self.context["request"].user, event=event_id):
                raise serializers.ValidationError(
                    "User already registered for this event."
                )
        return event_id

    def validate_partner_id(self, partner_id):
        if self.context["request"].user == partner_id:
            raise serializers.ValidationError("you can't add yourself as partner")
        return partner_id


    def validate(self, attrs):
        membership = attrs['membership']
        event = attrs.get('event_id')
        role = attrs.get('role')
        partner_email = attrs.get('partner_email')
        # partner_id is declared with source="partner", so DRF stores it under 'partner'
        partner = attrs.get('partner')
        if partner_email and not partner:
            # A partner named only by email must already be a registered,
            # activated user — no more deferred "invite by email" linking.
            partner = get_user_model().objects.filter(
                email__iexact=partner_email, is_active=True,
            ).first()
            if partner is None:
                raise serializers.ValidationError({
                    'partner_email': 'No active account is registered with this email.'
                })
            if partner == self.context["request"].user:
                raise serializers.ValidationError("you can't add yourself as partner")
            attrs['partner'] = partner
        if membership.couple and not (partner or partner_email):
            raise serializers.ValidationError(
                f"To use the '{membership.name}' plan you need to add a valid partner email."
            )
        if self.instance is None and not membership.is_available:
            raise serializers.ValidationError({
                'membership_id': f"Membership '{membership.name}' is not available for booking."
            })
        if event:
            is_fixed_festival = event.multi_events and not event.free
            is_free_festival = event.multi_events and event.free
            if is_fixed_festival and not self.allows_multi_event_festival:
                raise serializers.ValidationError({
                    'event_id': (
                        'This is a multi-event festival with a fixed level choice — '
                        'book it through the festival booking endpoint.'
                    )
                })
            if self.requires_multi_event_festival and not is_fixed_festival:
                raise serializers.ValidationError({
                    'event_id': 'This endpoint only books multi-event festivals with a fixed level choice.'
                })
            if is_free_festival and not self.allows_free_festival:
                raise serializers.ValidationError({
                    'event_id': (
                        'This is a multi-event free-choice festival — '
                        'book it through the free festival booking endpoint.'
                    )
                })
            if self.requires_free_festival and not is_free_festival:
                raise serializers.ValidationError({
                    'event_id': 'This endpoint only books multi-event free-choice festivals.'
                })
            _validate_membership_events(membership, [event])
            if self.instance is None:
                window = _recurring_children_window(self.context["request"].user, membership, event)
                if window is not None and len(window) < membership.max_events:
                    raise serializers.ValidationError({
                        'event_id': (
                            f"Membership '{membership.name}' covers {membership.max_events} "
                            f"classes, but only {len(window)} are left in this event — "
                            "out of event boundaries."
                        )
                    })
            if not is_free_festival and not membership.events_only:
                # Role/partner are per-child for a free festival (each
                # event_ids entry carries its own role_id) — and an
                # events_only plan (e.g. a "Party Pass") never books any
                # child that needs one — so neither is required here.
                if event.event_type.partners > 1:
                    if not role:
                        raise serializers.ValidationError("For this event, you must specify a role.")
                else:
                    if partner_email or partner:
                        raise serializers.ValidationError("This event does not need a partner.")
            if partner:
                if service._validate_double_registrations(user=partner, event=event):
                    raise serializers.ValidationError(
                        "Partner already registered for this event."
                    )
        if self.instance is None and membership.duration:
            season_end = SiteSettings.load().season_end
            if season_end:
                projected_end = (timezone.now() + relativedelta(months=membership.duration)).date()
                if projected_end > season_end:
                    raise serializers.ValidationError({
                        'membership_id': (
                            f"This membership would end after the season closes on {season_end}. "
                            "Please upgrade an existing membership instead."
                        )
                    })

        return attrs

    def _create_contribution_shell(self, validated_data, event):
        """Shared preamble for every booking path: compute amount + the
        membership's date range, create the bare Contribution row."""
        membership = validated_data['membership']
        validated_data['amount'] = Decimal(membership.contribution)
        start_date, end_date = service._contribution_date_range(membership, event, validated_data['user'])
        if start_date:
            validated_data.update({"start_date": start_date})
        if end_date:
            validated_data.update({"end_date": end_date})
        return Contribution.objects.create(**validated_data)

    def create(self, validated_data):
        event = validated_data.pop('event_id', None)
        contribution = self._create_contribution_shell(validated_data, event)

        # create partner contribution
        if event:
            contribution.events.add(event)
            service._maybe_add_acsi_extra_item(contribution, event)
            if contribution.partner:
                partner_contribution = service._create_partner_contribution(contribution, contribution.partner)
                service._maybe_add_acsi_extra_item(partner_contribution, event)
                service._apply_couple_discount(contribution, partner_contribution)
                service._send_contribution_email(partner_contribution)
            service._send_contribution_email(
                contribution,
            )
            if service.waiting_list(contribution):
                contribution.status = ContributionStatus.WAITING
                contribution.save()
                if contribution.partner:
                    partner_contribution.status = ContributionStatus.WAITING
                    partner_contribution.save()
            elif event.block_payment:
                # Payment is blocked for this event — hold the contribution
                # for manual approval instead of auto-accepting, and don't
                # send the acceptance email yet.
                contribution.status = ContributionStatus.APPROVING
                contribution.save()
                if contribution.partner:
                    partner_contribution.status = ContributionStatus.APPROVING
                    partner_contribution.save()
                if event.multi_events and not event.free and contribution.level_id:
                    from .tasks import promote_waiting_for_level
                    promote_waiting_for_level.delay(event.id, contribution.level_id)
            else:
                contribution.status = ContributionStatus.ACCEPTED
                contribution.save()
                service._dispatch_change_status_email(
                    contribution_id=contribution.id,
                    user_id=contribution.user.id,
                    old_status=ContributionStatus.RECEIVED,
                    new_status=ContributionStatus.ACCEPTED,
                )
                if contribution.partner:
                    partner_contribution.status = ContributionStatus.ACCEPTED
                    partner_contribution.save()
                    service._dispatch_change_status_email(
                        contribution_id=partner_contribution.id,
                        user_id=partner_contribution.user.id,
                        old_status=ContributionStatus.RECEIVED,
                        new_status=ContributionStatus.ACCEPTED,
                    )
                if event.multi_events and not event.free and contribution.level_id:
                    from .tasks import promote_waiting_for_level
                    promote_waiting_for_level.delay(event.id, contribution.level_id)

            # Booking rows are created immediately, regardless of the
            # status the contribution ends up in (ACCEPTED or WAITING) —
            # the admin register page + Consolidate handle cleaning up
            # no-shows/non-payers, not a payment/status gate.
            book_events_for_contribution(contribution)

        return contribution

    def update(self, instance, validated_data):
        old_status = instance.status
        super().update(instance, validated_data)
        if "status" in validated_data:
            if old_status != validated_data["status"]:
                service._dispatch_change_status_email(
                    contribution_id=instance.id,
                    user_id=instance.user.id,
                    old_status=instance.status,
                    new_status=validated_data["status"],
                )
        return instance


class FestivalContributionSerializer(UserContributionSerializer):
    """Case 3 — festival, fixed choice: level + role + partner chosen once,
    applied to every child event at that level. event_id and level_id are
    both mandatory here (optional on the base serializer), and the target
    event must be a multi_events, non-free festival."""
    allows_multi_event_festival = True
    requires_multi_event_festival = True

    event_id = serializers.PrimaryKeyRelatedField(
        queryset=Event.objects.all(), write_only=True,
    )
    level_id = serializers.PrimaryKeyRelatedField(
        queryset=Level.objects.all(), source='level', write_only=True,
        required=False, allow_null=True,
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        membership = attrs['membership']
        if not membership.events_only and attrs.get('level') is None:
            raise serializers.ValidationError({'level_id': 'This field is required.'})
        return attrs


class FreeFestivalContributionSerializer(UserContributionSerializer):
    """Case 4 — festival, free choice: the student picks which child
    events to attend themselves (event_ids), each with its own role.
    event_id and event_ids are both mandatory here (optional/absent on
    the base serializer), and the target event must be a multi_events,
    free festival."""
    allows_free_festival = True
    requires_free_festival = True

    event_id = serializers.PrimaryKeyRelatedField(
        queryset=Event.objects.all(), write_only=True,
    )
    event_ids = FreeFestivalEventEntrySerializer(many=True, write_only=True)
    # Optional — a student isn't required to request accommodation. Bills
    # the chosen extra item (adds it to contribution.extra_items) and
    # assigns a room — see FreeFestivalContributionSerializer.create().
    accommodation = AccommodationSelectionSerializer(write_only=True, required=False)
    # Optional — bills the chosen t-shirt extra item the same way
    # accommodation does, plus a TShirtCollection tracking row (see
    # FreeFestivalContributionSerializer.create()).
    tshirt = TShirtSelectionSerializer(write_only=True, required=False)

    class Meta(UserContributionSerializer.Meta):
        fields = UserContributionSerializer.Meta.fields + ['event_ids', 'accommodation', 'tshirt']

    def validate(self, attrs):
        attrs = super().validate(attrs)
        membership = attrs['membership']
        # The student picks exactly max_events events themselves. fix_events
        # are separate and additional — booked on top, not counted against
        # this number. An events_only membership (e.g. a "Party Pass") has
        # max_events=0 — it skips class selection entirely, booking only
        # its own fix_events — so an empty event_ids list there is
        # correct, not an oversight; the count check below already covers
        # both cases without a separate "must choose" rejection.
        chosen = attrs.get('event_ids') or []
        if len(chosen) != membership.max_events:
            raise serializers.ValidationError({
                'event_ids': (
                    f"Membership '{membership.name}' requires exactly "
                    f"{membership.max_events} event(s), got {len(chosen)}."
                )
            })
        # A booking pre-seeded by someone else naming this user as partner
        # (contribution=None — see create() below) still counts as a class
        # this user already attends. Omitting it from this submission isn't
        # "I'm not going there", it's just never telling the backend to
        # carry it into this new Contribution — which would otherwise let
        # this registration add max_events MORE classes on top of it.
        festival = attrs['event_id']
        chosen_event_ids = {e['event_id'].id for e in chosen}
        pre_seeded_ids = set(
            Booking.objects.filter(
                user=self.context['request'].user, event__in=festival.events.all(), contribution__isnull=True,
            ).values_list('event_id', flat=True)
        )
        missing = pre_seeded_ids - chosen_event_ids
        if missing:
            raise serializers.ValidationError({
                'event_ids': (
                    "You're already booked for some of this festival's classes "
                    "(added as someone else's partner) — include them in your selection."
                )
            })
        # Double-registration (student or partner) is checked per entry —
        # see FreeFestivalEventEntrySerializer.validate() — so each
        # offending chosen class is reported on its own, not just the
        # first one found across the whole list.
        accommodation = attrs.get('accommodation')
        if accommodation:
            accommodation_extra_item = accommodation['extra_item_id']
            accommodation_type = accommodation_extra_item.accommodation_type
            room_type = accommodation['type']
            # A "friends" request can seat someone who hasn't registered yet
            # (see create() below) — if that's already happened to this
            # user, they're not asking for a new room at all, just
            # confirming one they're already in, so none of the
            # availability checks below apply to them.
            already_seated = room_type == AccomodationRoomType.FRIENDS and AccommodationRoom.objects.filter(
                extra_item=accommodation_extra_item, event=attrs['event_id'],
                type=AccomodationRoomType.FRIENDS, users=self.context['request'].user,
            ).exists()
            if accommodation_type.occupants_per_room > 1 and room_type in (
                AccomodationRoomType.MIXED, AccomodationRoomType.MALE,
                AccomodationRoomType.FEMALE, AccomodationRoomType.FRIENDS,
            ) and not already_seated:
                # Checked up front, before any Contribution row exists, so a
                # fully-booked accommodation type cleanly rejects the whole
                # registration instead of billing an extra item for a room
                # that can never be created (create() just joins/creates
                # once this has already guaranteed one is available). Friends
                # always get a brand new room of their own — they never join
                # another group's — so only overall availability applies.
                has_space = room_type != AccomodationRoomType.FRIENDS and (
                    AccommodationRoom.objects
                    .filter(extra_item=accommodation_extra_item, event=attrs['event_id'], type=room_type)
                    .annotate(occupant_count=Count('users'))
                    .filter(occupant_count__lt=accommodation_type.occupants_per_room)
                    .exists()
                )
                if not has_space:
                    existing_count = AccommodationRoom.objects.filter(extra_item=accommodation_extra_item).count()
                    if existing_count >= accommodation_type.available_rooms:
                        raise serializers.ValidationError({
                            'accommodation': 'No rooms available for this accommodation type.'
                        })
        return attrs

    def create(self, validated_data):
        # All-or-nothing: a failure anywhere in here (e.g. the notification
        # dispatch at the very end) must not leave a Contribution/Booking
        # behind from the writes earlier in this same call — see the
        # kombu/redis VersionMismatch incident this guards against.
        with transaction.atomic():
            event = validated_data.pop('event_id', None)
            event_ids = validated_data.pop('event_ids', [])
            accommodation = validated_data.pop('accommodation', None)
            tshirt = validated_data.pop('tshirt', None)
            membership = validated_data['membership']
            contribution = self._create_contribution_shell(validated_data, event)

            if accommodation:
                # Closes the race between validate()'s "roommate not yet
                # seated" check and the room creation below: without this,
                # two concurrent friends-room requests naming the same
                # not-yet-seated roommate can each pass validate() before
                # either commits, then both create a room and add that
                # roommate, seating them in two rooms for the same event.
                # Held for the rest of this transaction, released on
                # commit/rollback — no manual unlock needed.
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(%s, %s)",
                        [ACCOMMODATION_ROOM_LOCK_NAMESPACE, event.id],
                    )
                accommodation_extra_item = accommodation['extra_item_id']
                contribution.extra_items.add(accommodation_extra_item)
                occupants_per_room = accommodation_extra_item.accommodation_type.occupants_per_room
                # Single-occupancy (e.g. "Singola") has no one to share the
                # room with, so it's unambiguous who goes in it — handle that
                # simple case immediately.
                if occupants_per_room == 1:
                    room = AccommodationRoom.objects.create(extra_item=accommodation_extra_item, event=event)
                    room.users.add(contribution.user)
                elif accommodation['type'] in (
                    AccomodationRoomType.MIXED, AccomodationRoomType.MALE, AccomodationRoomType.FEMALE,
                ):
                    # Join any existing room of this same type for this
                    # extra_item/event that still has a free bed; only create a
                    # new one (still capped by the type's available_rooms, same
                    # as the admin-created path) when every existing one is
                    # full or none exist yet. A "friends" room still only
                    # bills the item above — matching those occupants together
                    # stays a manual admin step.
                    room_type = accommodation['type']
                    room = (
                        AccommodationRoom.objects
                        .filter(extra_item=accommodation_extra_item, event=event, type=room_type)
                        .annotate(occupant_count=Count('users'))
                        .filter(occupant_count__lt=occupants_per_room)
                        .order_by('id')
                        .first()
                    )
                    if room is None:
                        room = AccommodationRoom.objects.create(
                            extra_item=accommodation_extra_item, event=event, type=room_type,
                        )
                    room.users.add(contribution.user)
                elif accommodation['type'] == AccomodationRoomType.FRIENDS:
                    # A roommate listed by someone else's earlier "friends"
                    # registration is already seated here (see the elif branch
                    # below from their point of view) — joining that same
                    # room, never a second one, is what validate() already
                    # checked availability for.
                    existing_room = AccommodationRoom.objects.filter(
                        extra_item=accommodation_extra_item, event=event,
                        type=AccomodationRoomType.FRIENDS, users=contribution.user,
                    ).first()
                    if existing_room is None:
                        roommates = accommodation.get('roommates', [])
                        # Re-check each roommate here, now serialized by the
                        # advisory lock above — validate() ran before any
                        # lock was held, so a second request naming the same
                        # roommate can have passed that check while this one
                        # was still mid-flight. Same check/message as
                        # AccommodationSelectionSerializer.validate().
                        for roommate in roommates:
                            if AccommodationRoom.objects.filter(event=event, users=roommate).exists():
                                raise serializers.ValidationError({
                                    'accommodation': {
                                        'roommate_emails': (
                                            f'"{roommate.email}" is already assigned to a room for this event.'
                                        )
                                    }
                                })
                        room = AccommodationRoom.objects.create(
                            extra_item=accommodation_extra_item, event=event, type=AccomodationRoomType.FRIENDS,
                        )
                        room.users.add(contribution.user, *roommates)
                        if roommates:
                            service._notify_accommodation_friends(contribution.user, roommates, event)

            if tshirt:
                tshirt_extra_item = tshirt['extra_item_id']
                contribution.extra_items.add(tshirt_extra_item)
                _create_tshirt_collections(contribution, [tshirt_extra_item])

            service.maybe_add_acsi_extra_item_for_free_festival(contribution, event)

            # The parent festival stays on contribution.events (same as every
            # other case) — that's what already_booked/get_booked_by and the
            # frontend's "my bookings" match against on the festival's own
            # card — alongside the chosen children and fix_events, each
            # getting its own Booking with its own role.
            fix_events = list(membership.fix_events.all()) if membership else []
            chosen_events = [entry['event_id'] for entry in event_ids]
            contribution.events.add(event, *chosen_events, *fix_events)
            # One Contribution covers every chosen event, so even a single
            # full class puts the whole registration on the waiting list, not
            # just that class — but Booking.status is per class, so only the
            # actually-full one(s) are flagged there.
            waiting_events = service._free_festival_waiting_events(chosen_events)
            waiting_event_ids = {waiting_event.id for waiting_event in waiting_events}
            contribution.status = ContributionStatus.WAITING if waiting_events else ContributionStatus.ACCEPTED
            contribution.save()
            partner_events: dict = {}
            for entry in event_ids:
                child_event = entry['event_id']
                role = entry.get('role_id')
                partner = entry.get('partner_id')
                partner_email = entry.get('partner_email') or None
                booking_status = (
                    BookingStatus.WAITING if child_event.id in waiting_event_ids else BookingStatus.ACCEPTED
                )
                # Case 1: whoever is named here hasn't registered for this
                # event themselves yet (as far as this submission knows) —
                # only partner_email is ever stored, never the partner FK,
                # regardless of whether the email happened to resolve to an
                # account (partner_id may arrive resolved client-side, but
                # that's not the same as that person having registered for
                # THIS event). The FK and couple=True are only set once
                # that person independently registers for this same event
                # too — case 2, the inviter_booking lookup below.
                partner_identifier_email = partner_email or (partner.email if partner else None)
                # The partner isn't being charged — just paired on this one
                # child event. Only computable when both a role and a named
                # partner were actually given (a binary role set is assumed,
                # same as everywhere else in this codebase).
                partner_role = (
                    child_event.event_type.partner_roles.exclude(pk=role.pk).first()
                    if role and partner_identifier_email else None
                )
                student_booking, student_created = Booking.objects.get_or_create(
                    user=contribution.user,
                    event=child_event,
                    defaults={
                        "role": role,
                        "partner_role": partner_role,
                        "partner_email": partner_identifier_email,
                        "contribution": contribution,
                        "status": booking_status,
                        "couple": False,
                    },
                )
                if not student_created:
                    # A stray Booking for this (user, event) pair can already
                    # exist outside this contribution (e.g. left over from an
                    # earlier registration, or because this user was paired in
                    # as someone else's partner) — get_or_create's defaults
                    # are silently ignored in that case, so the role/partner
                    # this registration asked for has to be applied explicitly
                    # too. But never clobber a role/partner this booking
                    # already has — e.g. a partner who already holds "Follower"
                    # from an earlier pairing must not have it overwritten
                    # just because their own later registration resubmits
                    # this same class with a different role_id (mirrors the
                    # same guard on partner_booking below).
                    student_booking.contribution = contribution
                    student_booking.status = booking_status
                    if role and student_booking.role_id is None:
                        student_booking.role = role
                    if (
                        partner_identifier_email and student_booking.partner_id is None
                        and not student_booking.partner_email
                    ):
                        student_booking.partner_email = partner_identifier_email
                        if partner_role and student_booking.partner_role_id is None:
                            student_booking.partner_role = partner_role
                    student_booking.save()
                # Someone else may have already named this user as their
                # partner by email (see
                # TestFreeFestivalUnresolvedPartnerEmailIsAccepted) before
                # this user ever registered. This user's own registration
                # is what resolves that invite — link both bookings as a
                # couple, the same bidirectional pairing
                # book_events_for_contribution does elsewhere. Never
                # clobbers a partner this booking already has.
                if student_booking.partner_id is None:
                    inviter_candidates = list(Booking.objects.filter(
                        event=child_event, partner_email__iexact=contribution.user.email,
                    ).exclude(user=contribution.user)[:2])
                    # More than one person independently named this user as
                    # their partner — picking one over the other would be
                    # an arbitrary guess, not a real resolution, so leave
                    # all of them unpaired rather than merge with whichever
                    # happens to come first.
                    inviter_booking = inviter_candidates[0] if len(inviter_candidates) == 1 else None
                    # This user's own submission wins over someone else's
                    # standing invite — naming a different partner here
                    # (even one that never resolves to an account) means
                    # this registration isn't what resolves that invite;
                    # leave both sides exactly as submitted.
                    if inviter_booking and student_booking.partner_email and (
                        student_booking.partner_email.lower() != inviter_booking.user.email.lower()
                    ):
                        inviter_booking = None
                    if inviter_booking:
                        inviter_booking.partner = contribution.user
                        inviter_booking.couple = True
                        inviter_booking.save(update_fields=['partner', 'couple'])
                        student_booking.partner = inviter_booking.user
                        student_booking.couple = True
                        update_fields = ['partner', 'couple']
                        # This user picked their own role independently of
                        # the invite — if it clashes with the inviter's
                        # (same role), correct it to the complementary one,
                        # same as validate() already does when a partner is
                        # named directly (TestFreeFestivalIncongruentRoleIsAutoCorrected).
                        if (
                            student_booking.role_id is not None
                            and student_booking.role_id == inviter_booking.role_id
                        ):
                            complementary_role = (
                                child_event.event_type.partner_roles
                                .exclude(pk=inviter_booking.role_id).first()
                            )
                            if complementary_role is not None:
                                student_booking.role = complementary_role
                                update_fields.append('role')
                        student_booking.save(update_fields=update_fields)
                if partner_identifier_email:
                    # No Booking is created or merged for the partner here —
                    # this endpoint only ever creates a Booking for the
                    # booker's own registration. The partner is just
                    # notified by email below, even if partner_id never
                    # resolved to an account (keyed by email, not by a
                    # resolved User — see service._notify_free_festival_partners);
                    # if/when they register themselves for this same event,
                    # their own Booking is what reconciles the pairing
                    # (surfaced to admin via booking/register.py's
                    # partner_email matching), not anything written from
                    # this side.
                    partner_events.setdefault(partner_identifier_email, []).append((child_event, partner_role))
            for fix_event in fix_events:
                Booking.objects.get_or_create(
                    user=contribution.user,
                    event=fix_event,
                    defaults={"contribution": contribution},
                )
            # Unlike the fixed-choice path (book_events_for_contribution
            # always books the parent, regardless of level), nothing else
            # here creates a Booking for the festival/parent event itself
            # — needed for check-in at the festival entrance (not a
            # specific class) and for the partner-availability check on
            # /api/auth/check-email/, both of which key off a Booking
            # existing on the parent event id.
            Booking.objects.get_or_create(
                user=contribution.user,
                event=event,
                defaults={
                    "contribution": contribution,
                    "status": BookingStatus.WAITING if waiting_events else BookingStatus.ACCEPTED,
                },
            )
            if partner_events:
                service._notify_free_festival_partners(contribution.user, event, partner_events)
            if waiting_events:
                service._notify_free_festival_waiting_list(contribution, waiting_events)
            else:
                service._dispatch_change_status_email(
                    contribution_id=contribution.id,
                    user_id=contribution.user.id,
                    old_status=ContributionStatus.RECEIVED,
                    new_status=ContributionStatus.ACCEPTED,
                )
            return contribution
