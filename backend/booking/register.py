"""
Event register: build the attendee grid for an event and consolidate it
into Booking rows.

The grid (build_register) is a view over the Booking model: bookings are
created automatically when a contribution becomes payed (see
booking.utils.add_payed_bookings) and written directly by the admin
register page through the staff bookings API, so the parent event's
bookings are always up to date. It powers GET /api/events/register/.
Consolidation (consolidate_register) replicates the parent's bookings
onto all its children — triggered from the register page or
automatically before the event starts (see
booking.tasks.consolidate_upcoming_parent_events).
"""
from collections import defaultdict
from typing import TypedDict

from django.contrib.auth import get_user_model
from django.db import transaction

from event.models import Event
from .models import Booking, BookingStatus, Contribution, ContributionStatus


def _member_cell(contribution):
    user = contribution.user
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "status": contribution.status,
        "contribution_id": contribution.id,
        "registered_at": contribution.date,
    }


def _email_only_cell(email):
    return {
        "id": None,
        "email": email,
        "first_name": None,
        "last_name": None,
        "status": None,
        "contribution_id": None,
    }


class ConsolidateError(ValueError):
    """Base class for invalid consolidation payloads."""


class CoupleSplitError(ConsolidateError):
    """A consolidation payload places the two members of a real couple
    (twin contributions) in different rows."""


class PayedMemberRemovalError(ConsolidateError):
    """A consolidation payload asks to remove a user who has a payed
    contribution for the event."""


def _booking_cell(booking, payed_user_ids):
    user = booking.user
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "status": ContributionStatus.PAYED if user.id in payed_user_ids else None,
        "contribution_id": None,
        "attended": booking.attended,
    }

class Student(TypedDict):
    """Represents a single member of the couple."""
    id: int
    email: str
    first_name: str
    last_name: str
    status: str | None            # can be "payed" or None
    contribution_id: int | None   # currently None, presumably an int when set
    attended: bool

class RegisterStudents(TypedDict):
    couple: bool
    members: dict[str, Student]

class RegisterDict(TypedDict):
    consolidated: bool
    event_id: int
    parent: bool
    can_consolidate: bool
    roles: list[str]
    rows: list[RegisterStudents]



def rows_from_bookings(event: Event) -> RegisterDict:
    """
    """


def _rows_from_bookings(event, bookings, roles):
    """Build the grid rows from Booking records, pairing members through
    their mutual partner_email. Users holding a payed contribution for the
    event keep status 'payed' on their cell — they cannot be removed from
    the register.

    A partner referenced by partner_email but not booked yet (couple mate
    who has not payed) is shown with their role and contribution status
    while it is payed/accepted/waiting; a partner with no account at all
    is shown as an email-only cell."""
    payed_user_ids = set(
        Contribution.objects.filter(
            events=event, status=ContributionStatus.PAYED,
        ).values_list("user_id", flat=True)
    )

    def role_of(booking):
        return booking.role.name if booking.role else "unknown"

    for booking in bookings:
        if role_of(booking) not in roles:
            roles.append(role_of(booking))

    by_email = {b.user.email: b for b in bookings}

    # Partners referenced by email but without a booking.
    missing_emails = {
        b.partner_email for b in bookings
        if b.partner_email and b.partner_email not in by_email
    }
    visible_statuses = {
        ContributionStatus.PAYED,
        ContributionStatus.ACCEPTED,
        ContributionStatus.WAITING,
    }
    pending_partners, registered_emails = {}, set()
    if missing_emails:
        for c in (
            Contribution.objects
            .filter(events=event, user__email__in=missing_emails)
            .select_related("user", "role")
            .order_by("date", "id")
        ):
            if c.status in visible_statuses:
                pending_partners.setdefault(c.user.email, c)
        registered_emails = set(
            get_user_model().objects
            .filter(email__in=missing_emails)
            .values_list("email", flat=True)
        )

    rows, consumed = [], set()
    for booking in bookings:
        if booking.id in consumed:
            continue
        consumed.add(booking.id)
        members = {name: None for name in roles}
        members[role_of(booking)] = _booking_cell(booking, payed_user_ids)

        mate = by_email.get(booking.partner_email) if booking.partner_email else None
        if mate:
            if mate.id not in consumed and members[role_of(mate)] is None:
                consumed.add(mate.id)
                members[role_of(mate)] = _booking_cell(mate, payed_user_ids)
        elif booking.partner_email:
            partner_c = pending_partners.get(booking.partner_email)
            if partner_c:
                cell = _member_cell(partner_c)
                preferred = partner_c.role.name if partner_c.role else None
            elif booking.partner_email not in registered_emails:
                # No account at all: only the email is known.
                cell = _email_only_cell(booking.partner_email)
                preferred = None
            else:
                # Registered but no visible contribution (e.g. cancelled).
                cell = None
                preferred = None
            if cell:
                if preferred not in members or members.get(preferred) is not None:
                    preferred = next((n for n in roles if members[n] is None), None)
                if preferred:
                    members[preferred] = cell

        rows.append({"couple": booking.couple, "members": members})
    return rows


def build_register(event):
    """
    Return the attendee grid {event_id, roles, rows, parent, consolidated}
    for an event.

    ``parent`` is False when the event is a child of another event — with
    one exception: a child of a multi_events festival (a level class or a
    fix_events social) is treated as its own parent, since each of those
    is independently editable rather than only reachable by consolidating
    down from somewhere else.
    ``can_consolidate`` is narrower than ``parent``: only a genuine
    top-level event (no parent at all) can consolidate its bookings down
    onto children. A multi_events festival's own child events are
    ``parent`` (editable) but never ``can_consolidate`` — they're leaves,
    there's nothing beneath them to push bookings onto.
    ``consolidated`` is True when the event has Booking records. The rows
    come straight from the bookings (see _rows_from_bookings) — an event
    without bookings has an empty register, since paying is what books a
    user in.
    """
    roles = [r.name for r in event.event_type.partner_roles.all()]
    parent_event = event.event_set.first()
    is_parent = parent_event is None or parent_event.multi_events
    # A free festival's one Contribution spans every class the student
    # chose, so Contribution.status goes WAITING as soon as ANY of them
    # is full — even classes that still have room (see the Booking.status
    # field comment on the model). Only this booking path keeps
    # Booking.status meaningfully per-class, so only here do we show that
    # instead of the festival-wide Contribution.status.
    is_free_festival_child = bool(parent_event and parent_event.multi_events and parent_event.free)

    bookings = list(
        Booking.objects.filter(event=event)
        .select_related("user", "role")
        .order_by("id")
    )
    if roles:
        rows = _get_rows_by_sql(event.id, use_booking_status=is_free_festival_child)
    else:
        # This event's own type declares no partner roles (e.g. a
        # fix_events "social" bundled with a festival pass, or any other
        # no-partner event) — role pairing doesn't apply, so skip it
        # entirely and just list whoever is registered, one row per
        # contribution, driven by their contribution status.
        rows = _get_roster_rows(event.id)
        roles = ["Member"] if rows else []
    return {
        "event_id": event.id,
        "roles": roles,
        # "rows": _rows_from_bookings(event, bookings, roles),
        "rows": rows,
        "parent": is_parent,
        "can_consolidate": parent_event is None,
        "consolidated": bool(bookings),
    }

def _empty_count_bucket():
    return {"total": 0, "confirmed": 0, "waiting": 0}


def _tally(bucket, status):
    bucket["total"] += 1
    if status == BookingStatus.CONFIRMED:
        bucket["confirmed"] += 1
    elif status == BookingStatus.WAITING:
        bucket["waiting"] += 1


def build_register_summary(festival):
    """Per-child-class registration recap for the admin Festival Register
    tab: one row per direct child of `festival`, counts read straight from
    Booking.status — kept in sync with each booking's own contribution by
    Contribution.save() (payed -> confirmed, cancelled -> cancelled).

    total/leader/follower count individual bookings, excluding cancelled.
    couples counts real pairs (two mutually-partnered Booking rows with
    couple=True), not individual rows: a pair is dropped from every count
    if either side is cancelled, counted "confirmed" only when BOTH sides
    are confirmed, and "waiting" when AT LEAST ONE side is waiting — the
    surviving side of a dropped pair still counts on its own in its
    leader/follower bucket, same as any other non-cancelled booking.
    """
    child_ids = list(festival.events.values_list("id", flat=True))

    summary = {
        cid: {
            "total": _empty_count_bucket(),
            "leader": _empty_count_bucket(),
            "follower": _empty_count_bucket(),
            "couples": _empty_count_bucket(),
        }
        for cid in child_ids
    }

    couple_pairs = defaultdict(lambda: defaultdict(list))

    for booking in Booking.objects.filter(event_id__in=child_ids).select_related("role"):
        row = summary[booking.event_id]
        if booking.status != BookingStatus.CANCELLED:
            _tally(row["total"], booking.status)
            role_name = booking.role.name if booking.role else None
            if role_name == "Leader":
                _tally(row["leader"], booking.status)
            elif role_name == "Follower":
                _tally(row["follower"], booking.status)

        if booking.couple and booking.partner_id:
            key = frozenset({booking.user_id, booking.partner_id})
            couple_pairs[booking.event_id][key].append(booking)

    for event_id, pairs in couple_pairs.items():
        couples = summary[event_id]["couples"]
        for pair in pairs.values():
            if len(pair) != 2 or any(b.status == BookingStatus.CANCELLED for b in pair):
                continue
            couples["total"] += 1
            if all(b.status == BookingStatus.CONFIRMED for b in pair):
                couples["confirmed"] += 1
            if any(b.status == BookingStatus.WAITING for b in pair):
                couples["waiting"] += 1

    return [{"event_id": cid, **summary[cid]} for cid in child_ids]


def register(event):
    roles = event.event_type.partner_roles.all().values_list("name", flat=True)
    return {
        "event_id": event.id,
        "roles": roles,
        "rows": [],
        "parent": None,
        "consolidated": None,
    }


def consolidate_register(event, rows=None, removed_user_ids=None):
    """
    Replicate the parent event's bookings onto all its children.

    The parent's Booking rows are the always-up-to-date source of truth:
    paying creates them (booking.utils.add_payed_bookings) and the admin
    register page writes them directly through the staff bookings API.
    Consolidation is therefore a plain rebuild — every booking of every
    child event is deleted, then recreated as a copy of a parent booking
    (user, role, partner, partner_email, partner_role, contribution and
    couple flag).

    ``rows`` and ``removed_user_ids`` are accepted for backward
    compatibility with older callers and ignored: the grid payload no
    longer drives consolidation.

    Returns (created, deleted) counts.
    """

    if event.multi_events and not event.free:
        return 0, 0
    children = list(event.events.all())
    if event.event_set.first():
        if event.event_set.first().multi_events and not event.free:
            children = event.event_set.first().events.filter(level=event.level)
    if not children:
        return 0, 0

    parent_bookings = list(Booking.objects.filter(event=event))
    with transaction.atomic():
        deleted, _ = Booking.objects.filter(event__in=children).delete()
        copies = [
            Booking(
                user_id=booking.user_id,
                event=child,
                role_id=booking.role_id,
                partner_id=booking.partner_id,
                partner_email=booking.partner_email,
                partner_role_id=booking.partner_role_id,
                contribution_id=booking.contribution_id,
                couple=booking.couple,
            )
            for child in children
            for booking in parent_bookings
        ]
        Booking.objects.bulk_create(copies)
    return len(copies), deleted

def _get_roster_rows(event_id):
    """One row per booking, no role pairing — for events whose own type
    declares no partner roles. Read from Booking rather than
    Contribution.events: a festival's fix_events children get a Booking
    at registration time (book_events_for_contribution) without ever
    being added to the contribution's own `events` M2M, so filtering on
    Contribution.events would miss them entirely. Status comes from the
    linked Contribution (accepted/waiting/payed/...), not just
    payed-or-not, so the grid still shows who's pending vs. confirmed."""
    visible_statuses = {
        ContributionStatus.PAYED, ContributionStatus.ACCEPTED, ContributionStatus.WAITING,
    }
    bookings = (
        Booking.objects
        .filter(event_id=event_id, contribution__status__in=visible_statuses)
        .select_related("contribution__user")
        .order_by("id")
    )
    return [
        {"couple": False, "members": {"Member": _member_cell(b.contribution)}}
        for b in bookings
    ]


def _get_rows_by_sql(event_id, use_booking_status=False):
    from django.db import connection
    import json
    import psycopg2.extras

    query = """
    WITH couples AS (
        SELECT
            bb.id  AS booking_id,
            bb.couple,
            bb.event_id,
            bb.attended,
            bb.user_id,
            bb.role_id,
            bb.partner_id,
            bb.partner_email,
            bb.partner_role_id,
            bb.contribution_id AS contribution_id,
            bb.status AS booking_status,
            bb2.id      AS partner_booking_id,
            bb2.role_id AS partner_actual_role_id,
            bb2.contribution_id AS partner_contribution_id,
            bb2.status AS partner_booking_status,
            bb.attended as partner_attended
        FROM booking_booking bb
        LEFT JOIN booking_booking bb2
            ON bb.partner_id = bb2.user_id
            AND bb2.event_id = bb.event_id
        WHERE bb.event_id = %(event_id)s
          AND (
              bb.partner_id IS NULL
              OR bb.user_id < bb.partner_id
              OR bb2.id IS NULL
          )
    )
    SELECT
        c.couple,
        COALESCE(r1.name, 'unknown_role') AS role1_name,
        COALESCE(
            r2.name,
            CASE r1.name
                WHEN 'Leader'   THEN 'Follower'
                WHEN 'Follower' THEN 'Leader'
                ELSE 'unknown_role'
            END
        ) AS role2_name,
        c.booking_status,
        c.partner_booking_status,
        jsonb_build_object(
            COALESCE(r1.name, 'unknown_role'),
            jsonb_build_object(
                'id',                  u1.id,
                'email',               u1.email,
                'first_name',          u1.first_name,
                'last_name',           u1.last_name,
                'contribution_id',     co1.id,
                'attended',             c.attended,
                'status',              co1.status,
                'registered_at',       co1.date
            )
        )
        ||
        CASE
            WHEN c.partner_id IS NULL AND NULLIF(c.partner_email, '') IS NULL
                THEN jsonb_build_object(
            -- Partner role unknown: infer it as the opposite of the main role.
            -- Roles are guaranteed to be either 'Leader' or 'Follower'.
            COALESCE(
                r2.name,                          -- use the real role if we have it
                CASE r1.name
                    WHEN 'Leader'   THEN 'Follower'
                    WHEN 'Follower' THEN 'Leader'
                    ELSE 'unknown_role'           -- safety net: r1.name NULL or unexpected
                END
            ),
            NULL
        )
            ELSE jsonb_build_object(
                    COALESCE(
                    r2.name,                          -- use the real role if we have it
                    CASE r1.name
                        WHEN 'Leader'   THEN 'Follower'
                        WHEN 'Follower' THEN 'Leader'
                        ELSE 'unknown_role'           -- safety net: r1.name NULL or unexpected
                    END
                ),
                jsonb_build_object(
                    'id',                  u2.id,
                    'email',         	   coalesce(u2.email, c.partner_email),
                    'first_name',          u2.first_name,
                    'last_name',           u2.last_name,
                    'status',              co2.status,
                    'contribution_id',     co2.id,
                    'attended',             c.partner_attended,
                    'registered_at',       co2.date
                )
            )
        END AS members
    FROM couples c
    LEFT JOIN users_user u1
        ON u1.id = c.user_id
    LEFT JOIN event_partnerrole r1
        ON r1.id = c.role_id
    LEFT JOIN booking_contribution co1
        ON co1.id = c.contribution_id
    LEFT JOIN users_user u2
        ON u2.id = c.partner_id
    LEFT JOIN event_partnerrole r2
        ON r2.id = COALESCE(c.partner_actual_role_id, c.partner_role_id)
    LEFT JOIN booking_contribution co2
        ON co2.id = c.partner_contribution_id;
    """

    with connection.cursor() as cursor:
        cursor.execute(query, {"event_id": event_id})
        psycopg2.extras.register_default_jsonb(
            conn_or_curs=cursor.cursor,  # the underlying psycopg2 cursor
            loads=json.loads,
        )
        cursor.execute(query, {"event_id": event_id})
        columns = [col[0] for col in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]

    # role1_name/role2_name/booking_status/partner_booking_status are only
    # fetched to let use_booking_status swap the right member cell's
    # status in Python — jsonb_build_object can't see sibling plain
    # columns, so they can't be substituted inside the query itself.
    for row in rows:
        role1, role2 = row.pop("role1_name"), row.pop("role2_name")
        booking_status, partner_booking_status = row.pop("booking_status"), row.pop("partner_booking_status")
        if use_booking_status:
            members = row["members"]
            if members.get(role1) is not None:
                members[role1]["status"] = booking_status
            if members.get(role2) is not None:
                members[role2]["status"] = partner_booking_status
    return rows
