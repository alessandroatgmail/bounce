from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth import get_user_model
from django.db.models import Count, Sum
from django.utils import timezone
from event.models import Event, PartnerRole, Location
from membership.models import Membership, Discount

class ContributionStatus(models.TextChoices):
    RECEIVED = "received", "Received"
    ACCEPTED = "accepted", "Accepted"
    CONFIRMED = "confirmed", "Confirmed"
    PAYED = "payed", "Payed"
    CANCELLED = "cancelled", "Cancelled"
    WAITING = "waiting", "Waiting"
    APPROVING = "approving", "Approving"


class ExtraItem(models.Model):
    name = models.CharField(max_length=100)
    name_it = models.CharField(max_length=100)
    name_en = models.CharField(max_length=100)
    value = models.DecimalField(decimal_places=2, max_digits=10)
    description = models.TextField(null=True, blank=True)
    description_en = models.TextField(null=True, blank=True)
    description_en_it = models.TextField(null=True, blank=True)
    expiration_date = models.DateTimeField(default=datetime(2027, 12, 31, tzinfo=dt_timezone.utc))


class AccommodationType(models.Model):
    """
    Side-table extension of a specific ExtraItem row: the ExtraItem carries
    the billable price, this carries the hotel/room-type/capacity details.
    A plain ExtraItem (e.g. ACSI Membership) has no AccommodationType.
    """
    extra_item = models.OneToOneField(ExtraItem, on_delete=models.CASCADE, related_name='accommodation_type')
    location = models.ForeignKey(Location, on_delete=models.CASCADE, related_name='accommodation_type')
    occupants_per_room = models.IntegerField()
    available_rooms = models.IntegerField()

    def __str__(self):
        return f"{self.extra_item.name} - {self.location.name}"


class TShirtGender(models.TextChoices):
    MALE = "M", "Male"
    FEMALE = "F", "Female"
    UNISEX = "unisex", "Unisex"


class TShirtType(models.Model):
    """
    Side-table extension of a specific ExtraItem row, the same pattern as
    AccommodationType: the ExtraItem carries the billable price, this
    carries the t-shirt's size/gender/color details.
    """
    extra_item = models.OneToOneField(ExtraItem, on_delete=models.CASCADE, related_name='tshirt_type')
    size = models.CharField(max_length=10)
    gender = models.CharField(max_length=10, choices=TShirtGender.choices)
    color = models.CharField(max_length=50)

    def __str__(self):
        return f"{self.extra_item.name} - {self.size}/{self.gender}/{self.color}"

class Contribution(models.Model):

    status = models.CharField(max_length=20, choices=ContributionStatus.choices, default=ContributionStatus.RECEIVED)
    amount = models.DecimalField(decimal_places=2, max_digits=10)
    user = models.ForeignKey(get_user_model(), on_delete=models.PROTECT)
    date = models.DateTimeField(default=timezone.now)
    accepted_date = models.DateTimeField(null=True, blank=True)
    events = models.ManyToManyField(Event, blank=True, related_name='contributions')
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='contributions')
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    upgraded_from = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True)
    role = models.ForeignKey(PartnerRole, on_delete=models.PROTECT, null=True, blank=True)
    partner_email = models.EmailField(null=True, blank=True,)
    partner = models.ForeignKey(get_user_model(), on_delete=models.PROTECT,
                                null=True, blank=True, related_name='partner_contributions')
    level = models.ForeignKey("event.level", on_delete=models.PROTECT, null=True, blank=True)
    original_contribution = models.ForeignKey(
            "self", on_delete=models.PROTECT,
            null=True, blank=True, related_name='twin_contributions'
    )
    discounts = models.ManyToManyField(Discount, blank=True, related_name='contributions')
    extra_items = models.ManyToManyField(ExtraItem, blank=True, related_name='contributions')
    notes = models.TextField(null=True, blank=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._previous_status = self.status

    def __str__(self):
        membership_name = self.membership.name if self.membership else "No membership"
        if self.events.exists():
            return f"{self.user.email} - {membership_name} - {self.events.first().name}"
        else:
            return f"{self.user.email} - {membership_name}"

    def save(self, *args, **kwargs):

        is_confirmation = (
            self.status == ContributionStatus.CONFIRMED
            and self._previous_status != ContributionStatus.CONFIRMED
        )
        is_payment = (
            self.status == ContributionStatus.PAYED
            and self._previous_status != ContributionStatus.PAYED
        )
        was_accepted_now_cancelled = (
            self._previous_status in (ContributionStatus.ACCEPTED, ContributionStatus.APPROVING)
            and self.status == ContributionStatus.CANCELLED
        )
        is_now_accepted = (
            self.status == ContributionStatus.ACCEPTED
            and self._previous_status != ContributionStatus.ACCEPTED
        )

        if is_now_accepted:
            self.accepted_date = timezone.now()
            update_fields = kwargs.get('update_fields')
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'accepted_date'}

        super().save(*args, **kwargs)

        if is_confirmation:
            from booking.utils import sync_bookings
            sync_bookings(self.user, added_events=list(self.events.all()), removed_events=[])

        if is_payment:
            # A free festival's Bookings (every chosen class, plus
            # fix_events) are already created in full at registration
            # time (see FreeFestivalContributionSerializer.create()) —
            # add_payed_bookings's book_events_for_contribution picks
            # contribution.events.first() to decide what to book, and
            # that M2M also holds the festival itself unordered among
            # the chosen events; landing on the festival makes it treat
            # the whole thing as an ordinary recurring class and book
            # every one of its children, not just the ones chosen. So
            # paying only ever confirms the existing Bookings here, never
            # creates new ones.
            if not self.events.filter(multi_events=True, free=True).exists():
                from booking.utils import add_payed_bookings
                add_payed_bookings(self)
            Booking.objects.filter(contribution=self).update(status=BookingStatus.CONFIRMED)

        if was_accepted_now_cancelled:
            Booking.objects.filter(contribution=self).update(status=BookingStatus.CANCELLED)
            event = self.events.first()
            if event:
                from booking.tasks import notify_next_waiting, promote_waiting_for_level
                notify_next_waiting.delay(event.id, self.role_id)
                if event.multi_events and not event.free and self.level_id:
                    promote_waiting_for_level.delay(event.id, self.level_id)
            # A cancelled "friends" roommate leaves a bed admin needs to
            # reassign by hand (AccommodationRoomViewSet already lets them
            # pick anyone via user_ids) — the rest of the room just needs
            # to be told that friend didn't pay.
            friend_rooms = AccommodationRoom.objects.filter(
                users=self.user, type=AccomodationRoomType.FRIENDS, event__in=self.events.all(),
            )
            for room in friend_rooms:
                room.users.remove(self.user)
                from booking.tasks import notify_roommates_of_cancelled_friend
                notify_roommates_of_cancelled_friend.delay(room.id, self.user.id)

        self._previous_status = self.status

    @property
    def discounted_event_amount(self):
        """The event amount after discounts, excluding extra items."""
        new_amount = self.amount
        for discount in self.discounts.all():
            if discount.rate:
                new_amount = new_amount * (100 - discount.rate) / 100
            if discount.amount:
                new_amount -= discount.amount
        return new_amount

    @property
    def discounted_amount(self):
        new_amount = self.discounted_event_amount
        for extra_item in self.extra_items.all():
            new_amount += extra_item.value
        return new_amount

    @property
    def has_shared_transaction(self):
        """True if any transaction linked to this contribution is also
        linked to another contribution, making its split ambiguous."""
        from payments.models import Transaction
        transaction_ids = list(self.transactions.values_list('pk', flat=True))
        return Transaction.objects.filter(pk__in=transaction_ids).annotate(
            n_contributions=Count('contributions', distinct=True)
        ).filter(n_contributions__gt=1).exists()

    @property
    def paid_amount(self):
        """Sum of all transactions linked to this contribution, regardless
        of status — a pending cash/bank transaction must still reduce what's
        left to pay, or an admin would have to delete it to free up Stripe."""
        return self.transactions.aggregate(total=Sum('amount_total'))['total'] or Decimal('0')

    @property
    def remaining_amount(self):
        return self.discounted_amount - self.paid_amount

    @property
    def stripe_payment_enabled(self):
        """Stripe is only offered when every transaction on this
        contribution is exclusively its own (never shared with another
        contribution) and there's still a positive balance left to pay."""
        return not self.has_shared_transaction and self.remaining_amount > 0


class TShirtCollection(models.Model):
    """Tracks pickup of a t-shirt billed on a contribution: one row per
    (contribution, tshirt) pair, created automatically when the t-shirt's
    ExtraItem is added to the contribution."""
    contribution = models.ForeignKey(Contribution, on_delete=models.CASCADE, related_name='tshirt_collections')
    tshirt = models.ForeignKey(TShirtType, on_delete=models.CASCADE, related_name='collections')
    collect = models.BooleanField(default=False)
    date_collect = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('contribution', 'tshirt')

    def __str__(self):
        return f"{self.contribution} - {self.tshirt}"


class AccomodationRoomType(models.TextChoices):
    FRIENDS = "friends", "Friends"
    MALE = "all males", "All males"
    FEMALE = "females", "Females"
    MIXED = "mixed", "Mixed"

class AccommodationRoom(models.Model):
    """
    One physical room instance allocated for a specific event: which
    accommodation ExtraItem (room type) it is, and the group of
    Contributions (occupants) sharing it. Stays always span the full
    event date range, so there's no per-night granularity here.
    """
    extra_item = models.ForeignKey(ExtraItem, on_delete=models.PROTECT, related_name='accommodation_rooms')
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='accommodation_rooms')
    users = models.ManyToManyField(get_user_model(), blank=True, related_name='accommodation_rooms')
    type = models.CharField(max_length=20, choices=AccomodationRoomType.choices, default=AccomodationRoomType.MIXED)

    def __str__(self):
        return f"{self.extra_item.name} - {self.event.name}"

    def save(self, *args, **kwargs):
        if self._state.adding:
            accommodation_type = getattr(self.extra_item, 'accommodation_type', None)
            if accommodation_type is not None:
                existing_count = AccommodationRoom.objects.filter(extra_item=self.extra_item).count()
                if existing_count >= accommodation_type.available_rooms:
                    raise ValidationError(
                        f"Only {accommodation_type.available_rooms} room(s) available for this accommodation type."
                    )
        super().save(*args, **kwargs)


def _validate_room_capacity(sender, instance, action, pk_set, **kwargs):
    if action != 'pre_add' or kwargs.get('reverse'):
        return
    accommodation_type = getattr(instance.extra_item, 'accommodation_type', None)
    if accommodation_type is None:
        return
    current_count = instance.users.count()
    if current_count + len(pk_set) > accommodation_type.occupants_per_room:
        raise ValidationError(
            f"This room only fits {accommodation_type.occupants_per_room} occupant(s)."
        )


models.signals.m2m_changed.connect(_validate_room_capacity, sender=AccommodationRoom.users.through)


class RegistrationLog(models.Model):
    """Raw capture of a registration POST (my-memberships create,
    book-festival, book-free-festival), written before any
    validation/processing runs — a fallback to retrieve exactly what was
    submitted if the request gets rejected or something downstream fails.
    Kept even if the user is later deleted, unlike every other FK here.
    """
    user = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, blank=True, related_name='registration_logs')
    endpoint = models.CharField(max_length=50)
    body = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    # Raw HTTP_USER_AGENT / HTTP_REFERER off request.META — which device/
    # browser and which page the request actually came from, to tell a
    # stuck mobile client apart from a genuine reachable code path without
    # guessing from the body alone.
    user_agent = models.TextField(null=True, blank=True)
    referer = models.TextField(null=True, blank=True)
    # Filled in right after the request finishes — null still means "the
    # process never got back here" (e.g. an unhandled 500), not "pending",
    # since this view always runs synchronously.
    status_code = models.IntegerField(null=True, blank=True)
    errors = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.endpoint} - {self.user} - {self.created_at}"


class BookingStatus(models.TextChoices):
    ACCEPTED = "accepted", "Accepted"
    WAITING = "waiting", "Waiting"
    CONFIRMED = "confirmed", "Confirmed"
    CANCELLED = "cancelled", "Cancelled"


class Booking(models.Model):
    user = models.ForeignKey(get_user_model(), on_delete=models.PROTECT,
                             related_name="bookings")
    event = models.ForeignKey(Event, on_delete=models.PROTECT)
    role = models.ForeignKey(PartnerRole, on_delete=models.PROTECT, null=True, blank=True)
    partner = models.ForeignKey(get_user_model(), on_delete=models.PROTECT, null=True, blank=True)
    contribution = models.ForeignKey(Contribution, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="partner_contribution")
    partner_email = models.EmailField(null=True, blank=True)
    partner_role = models.ForeignKey(PartnerRole,
                                     on_delete=models.PROTECT,
                                     null=True, blank=True, related_name='partner_role')
    attended = models.BooleanField(default=False)
    # Per-class status, distinct from Contribution.status — a free
    # festival's one Contribution spans several chosen classes, so
    # whether *this* specific class is full needs its own flag. Only the
    # free-festival booking path sets this to WAITING for now; every
    # other booking path leaves it at the default.
    status = models.CharField(max_length=20, choices=BookingStatus.choices, default=BookingStatus.ACCEPTED)
    # True when the pairing comes from a real couple booking (twin
    # contributions): these pairs must never be split when re-arranging
    # the register.
    couple = models.BooleanField(default=False)

    class Meta:
        # A user can never hold two bookings for the same event.
        constraints = [
            models.UniqueConstraint(
                fields=["user", "event"], name="unique_booking_user_event"
            ),
        ]