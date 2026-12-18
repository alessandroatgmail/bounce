from django.db import transaction
from django.db.models import Count, Min, Q
from django.utils import timezone
from datetime import date

from dateutil.relativedelta import relativedelta

from .models import AccommodationRoom, Booking, Contribution, ContributionStatus, ExtraItem
from membership.models import Membership, Discount

from django.contrib.auth import get_user_model
from utils.tasks import  send_email, send_email_to_address
from event.models import Event, Frequency
from .tasks import notify_roommates_of_cancelled_friend, send_email_accept_email
from .utils import book_events_for_contribution, _recurring_children_window

def _create_partner_contribution(original: Contribution, partner: get_user_model()) -> Contribution:
    """
    Creates a mirrored contribution for the partner user,
    swapping user and partner fields.
    """
    with transaction.atomic():
        partner_contribution = Contribution.objects.create(
            user=partner,
            partner=original.user,
            membership=original.membership,
            amount=original.amount,
            start_date=original.start_date,
            end_date=original.end_date,
            original_contribution=original,
            role = original.events.first().event_type.partner_roles.all().exclude(pk=original.role.pk).first(),
            level=original.level,
            # copia gli altri campi rilevanti
        )
        # link the same events
        partner_contribution.events.set(original.events.all())
        book_events_for_contribution(partner_contribution)
    return partner_contribution

def create_partner_contributions_for_user(user) -> list[Contribution]:
    """
    Activation hook: mirror onto a freshly activated user every
    contribution that named their email as partner while they had no
    account yet.

    Each mirrored contribution carries the booker as partner, the
    opposite role, the same events/membership and the booker's status —
    except payed, which maps to accepted (the new partner still has to
    pay). Cancelled contributions are ignored. Contributions that
    already have a partner or a twin are skipped, so the hook is
    idempotent.
    """
    originals = (
        Contribution.objects
        .filter(partner_email__iexact=user.email, partner__isnull=True)
        .exclude(status=ContributionStatus.CANCELLED)
        .filter(twin_contributions__isnull=True)
        .select_related("role")
    )
    mirrored = []
    for original in originals:
        if original.role_id is None or not original.events.exists():
            continue
        contribution = _create_partner_contribution(original, user)
        contribution.status = (
            ContributionStatus.ACCEPTED
            if original.status == ContributionStatus.PAYED
            else original.status
        )
        contribution.save(update_fields=["status"])
        mirrored.append(contribution)

    if mirrored:
        from django.conf import settings
        event_names = []
        for contribution in mirrored:
            for event in contribution.events.all():
                if event.name not in event_names:
                    event_names.append(event.name)
        send_email.delay(
            user.id,
            template='partner_events_booked_email',
            context={
                'first_name': user.first_name,
                'events': event_names,
                'url': settings.FRONTEND_URL + '/student',
            },
        )
    return mirrored


def _send_contribution_email(contribution: Contribution)->None:

    if contribution.events.exists():
        if contribution.role:
            if contribution.original_contribution:
                template = "booking_twin_email"
            else:
                template = "booking_email"
        else:
            template = "booking_single_email"

        # The partner's own contribution (mirrored record) lives on
        # whichever side of the original_contribution/twin_contributions
        # pair this one isn't.
        partner_contribution = contribution.original_contribution or contribution.twin_contributions.first()

        from django.conf import settings
        event = contribution.events.first()

        context = {
                "name": f"{contribution.user.first_name} {contribution.user.last_name}",
                "partner_user": f"{contribution.partner.first_name} {contribution.partner.last_name}" \
                    if contribution.partner else None,
                "partner": f"{contribution.partner.first_name} {contribution.partner.last_name}" \
                    if contribution.partner else None,
                "event_name": event.name,
                "role": contribution.role.name if contribution.role else None,
                "partner_role": partner_contribution.role.name if partner_contribution and partner_contribution.role else None,
                "event_link": f"{settings.FRONTEND_URL.rstrip('/')}/events/{event.id}",
            }
        send_email.delay(
            contribution.user.id,
            template=template,
            context=context,
        )

def _notify_free_festival_partners(booker, festival, partner_events: dict) -> None:
    """One email per partner named across a free festival's event_ids,
    not one per event — same "one email however many events" rule as
    create_partner_contributions_for_user's activation hook. Keyed by
    the partner's email — the identifier actually given in the request
    — rather than a resolved User, since this endpoint accepts naming a
    partner purely by email even when nobody is registered with it yet
    (see TestFreeFestivalUnresolvedPartnerEmailIsAccepted); sent via
    send_email_to_address since there may be no account/user_id to send
    through. When that email does belong to an active account, its
    first_name personalizes the greeting; otherwise it's left blank.
    Value is a list of (event, partner_role) — partner_role being the
    role THIS partner was booked as for that event (may be None), so the
    email can say what they'll be dancing, not just where.
    festival_id/festival_name identify the parent festival these child
    events belong to — a partner can be registered for more than one
    free festival, so naming only the child class(es) doesn't tell them
    apart."""
    from django.conf import settings

    User = get_user_model()
    booker_name = f"{booker.first_name} {booker.last_name}".strip()
    for email, events in partner_events.items():
        partner_user = User.objects.filter(email__iexact=email).first()
        send_email_to_address.delay(
            email,
            template='free_festival_partner_added_email',
            context={
                'first_name': partner_user.first_name if partner_user else '',
                'booker_name': booker_name,
                'festival_id': festival.id,
                'festival_name': festival.name,
                'events': [
                    {'name': event.name, 'role': role.name if role else None}
                    for event, role in events
                ],
                'url': settings.FRONTEND_URL + '/student',
            },
            language=partner_user.language if partner_user else 'it',
        )

def _notify_accommodation_friends(booker, roommates: list, event: Event) -> None:
    """One email per roommate named on a "friends" accommodation room,
    telling them who added them and for which event — same "resolved
    account only" rule as the rest of this booking: an unresolved
    roommate_email never reaches this far since validate() already
    requires each one to match an active account."""
    from django.conf import settings

    booker_name = f"{booker.first_name} {booker.last_name}".strip()
    for roommate in roommates:
        send_email.delay(
            roommate.id,
            template='accommodation_friends_room_added_email',
            context={
                'first_name': roommate.first_name,
                'booker_name': booker_name,
                'event_name': event.name,
                'url': settings.FRONTEND_URL + '/student',
            },
        )

def _free_festival_waiting_events(events: list[Event]) -> list[Event]:
    """Which of these chosen child events are already at capacity —
    available_spot <= 0 means no room left. fix_events are deliberately
    excluded: they're booked unconditionally regardless of capacity (see
    book_events_for_contribution), same as everywhere else in this
    codebase. The single-event/fixed-festival path's waiting_list() isn't
    reused here — it assumes one event per contribution, which doesn't
    hold for a free festival spanning several independent child events."""
    return [event for event in events if event.available_spot <= 0]

def _notify_free_festival_waiting_list(contribution: Contribution, waiting_events: list[Event]) -> None:
    """Names specifically which chosen class(es) are full, not just that
    *something* pushed the registration to the waiting list."""
    from django.conf import settings

    send_email.delay(
        contribution.user.id,
        template='free_festival_waiting_list_email',
        context={
            'first_name': contribution.user.first_name,
            'events': [event.name for event in waiting_events],
            'url': settings.FRONTEND_URL + '/student',
        },
    )

def _contribution_date_range(membership: Membership, event: Event, user) -> tuple[date | None, date | None]:
    start_date = None
    end_date = None
    if event:
        window = _recurring_children_window(user, membership, event)
        if window:
            # The membership only pays for these occurrences — start the
            # contribution on the first one actually being booked (not the
            # series' own start, which would be wrong for a later purchase
            # continuing partway through it) and end on the last one.
            start_date = max(window[0].start_date, timezone.now())
            end_date = window[-1].end_date
        elif membership.duration:
            start_date = max(event.start_date, timezone.now())
            end_date = min(start_date + relativedelta(months=membership.duration),
                                        event.end_date)
        else:
            start_date = max(event.start_date, timezone.now())
            end_date = event.end_date

    return start_date, end_date

def _maybe_add_acsi_extra_item(contribution: Contribution, event: Event) -> None:
    """Attach the ACSI membership extra item unless the user already holds
    an ACSI card that is still valid on the event's start date — a missing
    or expired card both mean the membership still needs to be purchased.
    Weekly courses are exempt: no ACSI card is required for those.
    """
    if event.event_type.frequency == Frequency.WEEKLY:
        return
    user = contribution.user
    has_valid_card = (
        user.acsi
        and user.acsi_expiration_date
        and user.acsi_expiration_date >= event.start_date.date()
    )
    if not has_valid_card:
        acsi_item = ExtraItem.objects.filter(name='ACSI Membership').first()
        if acsi_item:
            contribution.extra_items.add(acsi_item)

def user_requires_acsi(user, event: Event) -> bool:
    """True when the user has no ACSI card, or theirs expires before this
    event — weekly courses are exempt, no card is required for those."""
    if event.event_type.frequency == Frequency.WEEKLY:
        return False
    return not (
        user.acsi
        and user.acsi_expiration_date
        and user.acsi_expiration_date >= event.start_date.date()
    )

def acsi_extra_item_for_event(event: Event) -> ExtraItem | None:
    """The ACSI membership ExtraItem covering the full year the event falls
    in. ACSI cards are reissued annually (a new ExtraItem each year,
    expiring 31/12 of its own year), so the right one to bill depends on
    when the event actually happens, not a fixed name match."""
    year = event.start_date.year
    return ExtraItem.objects.filter(
        name__icontains='ACSI', expiration_date__date=date(year, 12, 31),
    ).first()

def maybe_add_acsi_extra_item_for_free_festival(contribution: Contribution, event: Event) -> None:
    """Free-festival (case 4) counterpart to _maybe_add_acsi_extra_item:
    same "missing or soon-to-expire card" condition, but looks up the
    year-specific ACSI ExtraItem instead of a fixed name match (see
    acsi_extra_item_for_event)."""
    if not user_requires_acsi(contribution.user, event):
        return
    acsi_item = acsi_extra_item_for_event(event)
    if acsi_item:
        contribution.extra_items.add(acsi_item)

def _dispatch_change_status_email(contribution_id: int, user_id: int, old_status: str, new_status: str) -> None:
    if new_status == ContributionStatus.ACCEPTED:
        send_email_accept_email.delay(user_id=user_id, contribution_id=contribution_id)

def _validate_double_registrations(user, event):
    """Block a second contribution for the same (user, event) pair — except
    for a genuinely recurring, non-festival event (a weekly/monthly class
    that was actually expanded into a series of children), which can be
    paid for one billing period at a time across separate contributions."""
    if (
        not event.multi_events
        and event.event_type.frequency != Frequency.SINGLE
        and event.events.exists()
    ):
        return False
    return Contribution.objects.filter(user=user,
                                   events=event).exists()

#################################################
######             DISCOUNT RULES           #####
#################################################

def _apply_couple_discount(*contributions: Contribution) -> None:
    """Grant the COUPLE discount to contributions booked as a couple."""
    couple_discount = Discount.objects.filter(name='COUPLE').first()
    if not couple_discount:
        return
    for contribution in contributions:
        contribution.discounts.add(couple_discount)

#################################################
######             STATUS RULES             #####
#################################################


def waiting_list(contribution: Contribution) -> bool:
    from booking.tasks import send_waiting_list_for_role_email, send_waiting_list_max_email
    partner_contribution = contribution.twin_contributions.first()
    if contribution.events.exists():
        if not _check_max_capacity(contribution):
            send_waiting_list_max_email.delay(contribution.user.id, contribution.id)
            if partner_contribution:
                send_waiting_list_max_email.delay(partner_contribution.user.id, partner_contribution.id)
            return True
        if partner_contribution:
            # A couple booking adds exactly one of each role together, so
            # it can never worsen the leader/follower balance — only
            # capacity (already checked above) gates it, not the
            # role-accepted/extras imbalance checks below.
            return False
        if _check_need_role(contribution):
            if not _check_role_accepted(contribution):
                send_waiting_list_for_role_email.delay(contribution.user.id, contribution.id)
                if partner_contribution:
                    send_waiting_list_for_role_email.delay(partner_contribution.user.id, partner_contribution.id)
                return True


            if not _check_extras(contribution):
                send_waiting_list_for_role_email.delay(contribution.user.id, contribution.id)
                if partner_contribution:
                    send_waiting_list_for_role_email.delay(partner_contribution.user.id, partner_contribution.id)
                return True
            # elif contribution.events.first().multi_events and contribution.events.first().free:
            #     # check waiting list if festival and free
            #     pass
            else:
                # check waiting list for normal regular class

                pass
    return False

def _festival_child_event(contribution: Contribution, event: Event):
    """The child event role/capacity checks are based on, for a
    fixed-choice festival contribution: level-matched normally, or the
    membership's own fix_events when this plan skips class selection
    entirely (events_only, e.g. a "Party Pass")."""
    if contribution.membership and contribution.membership.events_only:
        return contribution.membership.fix_events.first()
    return event.events.filter(level=contribution.level).first()

def _check_need_role(contribution: Contribution) -> bool:
    event = contribution.events.first()
    if event.multi_events and not event.free:
        event = _festival_child_event(contribution, event)
    if event:
        if event.event_type.partner_roles.count() > 0:
            return True
    return False

def _check_role_accepted(contribution: Contribution) -> bool:
    event = contribution.events.first()
    if event.multi_events and not event.free:
        event = _festival_child_event(contribution, event)
    if event:
        if event.event_type.partner_roles.all().exists():
            if contribution.role:
                if contribution.role not in event.accepted_roles.all():
                    return False
    return True

def _check_max_capacity(contribution: Contribution) -> bool:

    if contribution.events.exists():
        event = contribution.events.first()
        if event.multi_events and not event.free:
            level_event = _festival_child_event(contribution, event)
            return bool(level_event and level_event.available_spot)
        return bool(event.available_spot)
    return False

def _check_extras(contribution: Contribution) -> bool:
    """
    Check if under extra role
    """
    if contribution.events.first():
        event=contribution.events.first()
        if not contribution.role:
            return True
        if not event.multi_events:
            event = contribution.events.first()
        elif event.multi_events and not event.free:
            event = _festival_child_event(contribution, event)
        elif event.multi_events and event.free:
            event = event.events.first()
        else:
            event=None

        roles = event.role_count

        if contribution.role.name not in roles.keys():
            return True
        else:
            min_key = min(roles, key=roles.get)
            max_key = max(roles, key=roles.get)
            # A role tied with the minimum IS a minority role: joining it
            # never widens the gap between the roles.
            if roles[contribution.role.name] == roles[min_key]:
                return True
            else:
                if roles[max_key] < roles[min_key] + event.extras:
                    return True
    return False


def cancel_contribution(contribution: Contribution) -> None:
    """Admin-triggered cancellation (as opposed to the self-service destroy
    or the payment-expiry task, neither of which this touches): marks the
    contribution CANCELLED and deletes every Booking tied to it (its own
    registration on the event/festival and on each chosen child event) —
    outright deletion, not a status flip, since `delete_contribution` right
    after this needs nothing left referencing the contribution via the
    PROTECT'd `contribution` FK.

    Also cleans up what the model's own cancellation hook doesn't: a
    Booking where this user was named as someone else's partner (that
    booking stays — the primary registrant didn't cancel anything — only
    the `partner`/`partner_email` fields are cleared), and any
    accommodation room this user is still sitting in — a single-occupancy
    room is always deleted outright since an empty one serves no purpose;
    any other room (friends or a shared admin-assigned one) just loses
    this occupant, with the remaining roommate(s) notified — unless this
    was the room's last occupant too, in which case it's deleted the same
    way, rather than left behind still counting against available_rooms
    for nobody.

    Only ever safe for a free-choice festival contribution (multi_events
    and free) — the Booking-deleting/room-cleanup logic above was built
    and tested against that shape; a regular membership or fixed-choice
    festival contribution is rejected rather than silently mishandled.
    """
    if not contribution.events.filter(multi_events=True, free=True).exists():
        raise ValueError('Only a free-festival contribution can be cancelled through this endpoint.')

    contribution.status = ContributionStatus.CANCELLED
    contribution.save(update_fields=['status'])

    events = contribution.events.all()

    Booking.objects.filter(contribution=contribution).delete()
    Booking.objects.filter(partner=contribution.user, event__in=events).update(
        partner=None, partner_email=None,
    )

    rooms = AccommodationRoom.objects.filter(users=contribution.user, event__in=events)
    for room in rooms:
        accommodation_type = getattr(room.extra_item, 'accommodation_type', None)
        if accommodation_type and accommodation_type.occupants_per_room == 1:
            room.delete()
            continue
        room.users.remove(contribution.user)
        if room.users.count() == 0:
            room.delete()
        else:
            notify_roommates_of_cancelled_friend.delay(room.id, contribution.user.id)


def delete_contribution(contribution: Contribution) -> None:
    """Permanently removes a contribution. Only ever safe to call once it's
    CANCELLED and `cancel_contribution` has already cleared out whatever
    else PROTECTs it (its own Bookings) — guarded explicitly here rather
    than trusted to the caller, since a hard delete can't be undone."""
    if contribution.status != ContributionStatus.CANCELLED:
        raise ValueError('Only a cancelled contribution can be permanently deleted.')
    contribution.delete()






