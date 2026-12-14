from django.db import models
from django.db.models import Count, F, IntegerField, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from colorfield.fields import ColorField
from event.models import EventType, Event

class MembershipType(models.TextChoices):
    SINGLE = "single", "Single"
    MONTHLY = "monthly", "Monthly"
    QUARTER = "quarter", "Quarter"
    YEAR = "year", "Year"


def available_memberships(qs):
    """
    Restrict qs to memberships whose booking window covers now, and that
    haven't sold out their max_packs cap (checked regardless of booking window).
    Memberships sharing a pack_group tag share one combined cap: a
    contribution on ANY membership in the group counts against all of them.
    Student-facing only: staff keep seeing (and assigning) old memberships.
    """
    from booking.models import ContributionStatus

    now = timezone.now()
    qs = qs.filter(
        Q(start_date__isnull=True) | Q(start_date__lte=now),
        Q(end_date__isnull=True) | Q(end_date__gte=now),
    )

    # Contributions, and the cap, across every membership sharing this row's
    # pack_group — so a sibling doesn't need to repeat the same max_packs
    # itself, it's just taken from whichever member(s) declare it. When
    # pack_group is null, OuterRef('pack_group') is NULL too, so the
    # `pack_group=NULL` comparison matches nothing and both subqueries are
    # NULL for that row — falling back to the row's own values below.
    group_contributions = Membership.objects.filter(
        pack_group=OuterRef("pack_group")
    ).values("pack_group").annotate(
        total=Count("contributions", filter=~Q(contributions__status=ContributionStatus.CANCELLED))
    ).values("total")
    group_cap = Membership.objects.filter(
        pack_group=OuterRef("pack_group")
    ).values("pack_group").annotate(cap=Max("max_packs")).values("cap")

    qs = qs.annotate(
        own_contributions=Count(
            "contributions", filter=~Q(contributions__status=ContributionStatus.CANCELLED)
        ),
        group_contributions=Subquery(group_contributions, output_field=IntegerField()),
        group_cap=Subquery(group_cap, output_field=IntegerField()),
    )
    qs = qs.annotate(
        effective_contributions=Coalesce("group_contributions", "own_contributions"),
        effective_cap=Coalesce("group_cap", "max_packs"),
    )
    qs = qs.filter(
        Q(effective_cap__isnull=True) | Q(effective_cap=0) | Q(effective_contributions__lt=F("effective_cap"))
    )

    # A row tagged unlocks_after_pack_group stays hidden until the referenced
    # group's own combined cap is reached (or hidden forever if that group
    # doesn't exist, or has no cap of its own to ever be "full").
    referenced_group_contributions = Membership.objects.filter(
        pack_group=OuterRef("unlocks_after_pack_group")
    ).values("pack_group").annotate(
        total=Count("contributions", filter=~Q(contributions__status=ContributionStatus.CANCELLED))
    ).values("total")
    referenced_group_cap = Membership.objects.filter(
        pack_group=OuterRef("unlocks_after_pack_group")
    ).values("pack_group").annotate(cap=Max("max_packs")).values("cap")

    qs = qs.annotate(
        referenced_group_contributions=Subquery(referenced_group_contributions, output_field=IntegerField()),
        referenced_group_cap=Subquery(referenced_group_cap, output_field=IntegerField()),
    )
    return qs.filter(
        Q(unlocks_after_pack_group__isnull=True) | (
            Q(referenced_group_cap__isnull=False) & ~Q(referenced_group_cap=0)
            & Q(referenced_group_contributions__gte=F("referenced_group_cap"))
        )
    )


class Membership(models.Model):
    name = models.CharField(max_length=100)
    type = models.CharField(max_length=20, choices=MembershipType.choices, default=MembershipType.SINGLE)
    contribution = models.IntegerField(default=0)
    color = ColorField(format="hex", null=True, blank=True)
    max_events = models.IntegerField(default=1, null=True, blank=True)
    duration = models.IntegerField(default=0, verbose_name="duration (months)")
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    fix_events = models.ManyToManyField(Event, blank=True, related_name='included_in_memberships')
    only_cash = models.BooleanField(default=False)
    couple = models.BooleanField(default=False)
    max_packs = models.IntegerField(null=True, blank=True)
    pack_group = models.CharField(
        max_length=100, null=True, blank=True,
        help_text=(
            "Memberships sharing this tag share one combined max_packs cap "
            "(e.g. several differently-priced 'early bird' packs capped at "
            "30 contributions in total). Convention: give every membership "
            "in the group the same max_packs number — it's the shared total "
            "for the whole group, not a per-pack limit; it only needs to be "
            "set on one of them to take effect, but keeping them in sync "
            "avoids confusion."
        ),
    )
    unlocks_after_pack_group = models.CharField(
        max_length=100, null=True, blank=True,
        help_text=(
            "Hidden/unbookable until the named pack_group's combined "
            "max_packs cap is reached, then becomes available (e.g. a "
            "normal-price pack that only appears once an 'early bird' "
            "pack_group sells out)."
        ),
    )
    events_only = models.BooleanField(
        default=False,
        help_text=(
            "For a fixed-choice festival (e.g. a 'Party Pass'): book only this "
            "membership's fix_events, skipping the usual level-based class "
            "expansion. level_id isn't required when booking it."
        ),
    )

    class Meta:
        verbose_name = "Pack"
        verbose_name_plural = "Packs"

    def __str__(self):
        return self.name

    @property
    def is_available(self):
        """
        True when now falls inside the booking window (null bounds are open)
        and, if max_packs is set, it hasn't been reached yet. Memberships
        sharing a pack_group tag share one combined cap.
        """
        now = timezone.now()
        if self.start_date and self.start_date > now:
            return False
        if self.end_date and self.end_date < now:
            return False
        if self.pack_group:
            cap, count = self._pack_group_cap_and_count(self.pack_group)
        else:
            from booking.models import ContributionStatus
            cap = self.max_packs
            count = self.contributions.exclude(status=ContributionStatus.CANCELLED).count()
        if cap and count >= cap:
            return False
        if self.unlocks_after_pack_group and not self._pack_group_is_full(self.unlocks_after_pack_group):
            return False
        return True

    @staticmethod
    def _pack_group_cap_and_count(pack_group):
        """
        (cap, non_cancelled_count) for a pack_group: the cap is taken from
        whichever member(s) of the group declare max_packs (so a sibling
        doesn't need to repeat the same number itself), and the count
        covers contributions across every member of the group.
        """
        from booking.models import Contribution, ContributionStatus
        cap = Membership.objects.filter(pack_group=pack_group).aggregate(cap=Max("max_packs"))["cap"]
        count = Contribution.objects.filter(membership__pack_group=pack_group).exclude(
            status=ContributionStatus.CANCELLED
        ).count()
        return cap, count

    @classmethod
    def _pack_group_is_full(cls, pack_group):
        """Whether a pack_group's combined max_packs cap has been reached.
        A nonexistent or uncapped group never counts as full."""
        cap, count = cls._pack_group_cap_and_count(pack_group)
        return bool(cap) and count >= cap


class MembershipRule(models.Model):
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT)
    event_type = models.ForeignKey(EventType, on_delete=models.PROTECT)
    max_events = models.IntegerField(default=1)


class Discount(models.Model):
    name = models.CharField(max_length=10)
    name_ext = models.CharField(max_length=100)
    description = models.TextField()
    rate = models.IntegerField(null=True, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

