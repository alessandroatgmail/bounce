import { useState, useEffect, useCallback } from 'react';
import { authFetch, authFetchFile, apiUrl } from '../../lib/api';

const BASE = '/api/events/events/';

export interface EventMembership {
  id: number;
  name: string;
  type: string;
  contribution: number;
  color: string | null;
  max_events: number;
  duration: number;
  couple: boolean;
  // Bonus events bundled with the plan regardless of what's picked (e.g. a
  // festival party) — shown pre-selected and locked in the schedule.
  fix_events: { id: number; name: string }[];
  // True for a plan that only books its own fix_events (e.g. a "Party
  // Pass") — no class level/role selection applies to it at all.
  events_only: boolean;
}

// Mirrors backend AccomodationRoomType choices exactly (values, including
// the odd "all males"/"females" spelling, are what the API expects).
export type AccommodationRoomType = 'friends' | 'all males' | 'females' | 'mixed';

export interface EventExtraItem {
  id: number;
  name: string;
  name_it: string;
  name_en: string;
  value: string;
  description: string | null;
  description_en: string | null;
  description_en_it: string | null;
  // Present only for an accommodation-type extra item (see
  // AccommodationType on the backend) — null for a plain one (e.g. ACSI).
  accommodation_type: {
    id: number;
    location: { id: number; name: string; address: string; city: { id: number; name: string } };
    occupants_per_room: number;
    available_rooms: number;
  } | null;
  // Present only for a t-shirt extra item (see TShirtType on the backend)
  // — null for a plain one (e.g. ACSI) or an accommodation.
  tshirt_type: {
    id: number;
    size: string;
    gender: 'M' | 'F' | 'unisex';
    color: string;
  } | null;
}

export interface EventItem {
  id: number;
  name: string;
  name_it: string;
  name_en: string;
  status: string;
  event_type: { id: number; name: string; frequency: string; partners: number; partner_roles: { id: number; name: string }[] };
  type: string;
  start_date: string;
  end_date: string;
  duration: number;
  room: { id: number; name: string; location: { id: number; name: string; city: { id: number; name: string } } };
  capacity: number;
  level: { id: number; name: string } | null;
  artists: { id: number; full_name: string }[];
  genres: { id: number; name: string }[];
  styles: { id: number; name: string }[];
  events: number[];
  info: string | null;
  info_it: string | null;
  info_en: string | null;
  color: string | null;
  image: string | null;
  effective_image: string | null;
  accepted_roles: { id: number; name: string }[];
  memberships: EventMembership[];
  available_extra_items: EventExtraItem[];
  warning_threshold: number;
  extras: number;
  payment_days: number;
  multi_events: boolean;
  free: boolean;
  block_payment: boolean;
  from_email: string;
  children_levels: { id: number; name: string; colors: Record<string, string> }[];
  already_booked: boolean;
  booked_by: string | null;
  available_spot: number;
  // Set when someone else already listed the current user as a "friends"
  // roommate (see FreeFestivalContributionSerializer.create()) before
  // they registered themselves — the frontend pre-fills and locks the
  // accommodation choice to match instead of asking again.
  accommodation_assignment: {
    extra_item_id: number;
    type: AccommodationRoomType;
    roommates: { email: string; first_name: string; last_name: string }[];
  } | null;
  // Set when the viewer has no ACSI card, or theirs expires before this
  // event — billed automatically on registration (see
  // FreeFestivalContributionSerializer.create()), so the frontend shows
  // it as a fixed line item rather than letting the student pick it.
  required_acsi_extra_item: EventExtraItem | null;
  // Earliest future start_date among this event's attached memberships,
  // reported even when `memberships` above is empty — lets the frontend
  // show "opens on <date>" instead of a dead Join button. Null when
  // nothing is scheduled to open later (e.g. a plan is already bookable,
  // or everything attached is permanently sold out).
  next_membership_opens_at: string | null;
}

// Lightweight shape of a child event (a festival session, or one occurrence
// of a weekly class) as returned nested under EventDetail's "events" field
// by GET /api/events/events/<id>/detail/. Every field EventItem has too, so
// an EventItem[] (e.g. from useEvents) can stand in wherever EventSimple[]
// is expected.
export interface EventSimple {
  id: number;
  name: string;
  name_it: string;
  name_en: string;
  start_date: string;
  end_date: string;
  color: string | null;
  event_type: { id: number; name: string; frequency: string; partners: number; partner_roles: { id: number; name: string }[] };
  level: { id: number; name: string } | null;
  room: { id: number; name: string; location: { id: number; name: string; city: { id: number; name: string } } };
  styles: { id: number; name: string }[];
  artists: { id: number; full_name: string }[];
  // True if the current user already has a Booking for this specific
  // child event, regardless of whether a Contribution backs it — e.g. a
  // free-festival partner pairing never gets one of its own.
  already_booked: boolean;
  info: string | null;
  info_it: string | null;
  info_en: string | null;
}

// Shape returned by GET /api/events/events/<id>/detail/ — same as EventItem,
// except "events" comes back fully resolved (EventSimple[]) instead of bare
// ids, so the student/public detail page doesn't need to separately fetch
// and filter the entire events table to render a festival/weekly schedule.
export interface EventDetail extends Omit<EventItem, 'events'> {
  events: EventSimple[];
}

export interface EventPayload {
  name: string;
  name_it?: string;
  name_en?: string;
  status: string;
  event_type_id: number;
  type: string;
  start_date: string;
  end_date: string;
  duration: number;
  room_id: number;
  capacity: number;
  level_id?: number | null;
  artist_ids?: number[];
  genre_ids?: number[];
  style_ids?: number[];
  info?: string | null;
  info_it?: string | null;
  info_en?: string | null;
  color?: string | null;
  payment_days?: number;
  warning_threshold?: number;
  extras?: number;
  accepted_role_ids?: number[];
  membership_ids?: number[];
  available_extra_item_ids?: number[];
  multi_events?: boolean;
  free?: boolean;
  block_payment?: boolean;
  from_email?: string;
  event_ids?: number[];
}

export function useEvents(token: string | null, queryString?: string) {
  const [events, setEvents] = useState<EventItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const accumulated: EventItem[] = [];
      let url: string | null = queryString ? `${BASE}?${queryString}` : BASE;
      while (url) {
        const res = token
          ? await authFetch(url, token)
          : await fetch(apiUrl(url), { headers: { 'Content-Type': 'application/json' } });
        if (!res.ok) throw new Error(`${res.status}`);
        const data = await res.json();
        if (Array.isArray(data)) {
          accumulated.push(...data);
          url = null;
        } else {
          accumulated.push(...data.results);
          url = data.next
            ? new URL(data.next).pathname + new URL(data.next).search
            : null;
        }
      }
      setEvents(accumulated);
    } catch {
      setError('Failed to load events.');
    } finally {
      setLoading(false);
    }
  }, [token, queryString]);

  useEffect(() => { fetchAll(); }, [fetchAll]);

  const create = useCallback(async (data: EventPayload): Promise<number> => {
    if (!token) throw new Error('Not authenticated');
    const res = await authFetch(BASE, token, { method: 'POST', body: JSON.stringify(data) });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(JSON.stringify(body));
    }
    const created: EventItem = await res.json();
    await fetchAll();
    return created.id;
  }, [token, fetchAll]);

  const update = useCallback(async (id: number, data: EventPayload): Promise<void> => {
    if (!token) return;
    const res = await authFetch(`${BASE}${id}/`, token, { method: 'PUT', body: JSON.stringify(data) });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(JSON.stringify(body));
    }
    await fetchAll();
  }, [token, fetchAll]);

  const uploadImage = useCallback(async (id: number, file: File): Promise<void> => {
    if (!token) return;
    const form = new FormData();
    form.append('image', file);
    const res = await authFetchFile(`${BASE}${id}/`, token, form);
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(JSON.stringify(body));
    }
    await fetchAll();
  }, [token, fetchAll]);

  const remove = useCallback(async (id: number): Promise<void> => {
    if (!token) return;
    const res = await authFetch(`${BASE}${id}/`, token, { method: 'DELETE' });
    if (!res.ok) throw new Error(`${res.status}`);
    await fetchAll();
  }, [token, fetchAll]);

  return { events, loading, error, refetch: fetchAll, create, update, uploadImage, remove };
}
