import { Fragment, lazy, Suspense, useMemo, useState, useEffect, useCallback, useRef, forwardRef, useImperativeHandle } from 'react';
import { useParams, useNavigate, useLocation, Navigate } from 'react-router';
import { toast } from 'sonner';
import { ArrowLeft, ChevronDown, ChevronUp, Loader2, CheckCircle, AlertCircle, Lock, Info } from 'lucide-react';
import { apiUrl, authFetch } from '../../lib/api';
import { useAuth } from '../contexts/AuthContext';
import { useLanguage } from '../contexts/LanguageContext';
import { type AccommodationRoomType, type EventDetail, type EventSimple } from '../hooks/useEvents';
import { useFestivalDays, type FestivalDay, type FestivalRoom } from '../hooks/useFestivalDays';
import { useCommunicationsForUser } from '../hooks/useCommunicationsForUser';
import type { Communication } from '../hooks/useCommunications';
import { CommunicationConsentDialog } from '../components/CommunicationConsentDialog';
import { RegistrationResultDialog } from '../components/RegistrationResultDialog';
import type { FreeFestivalRegistrationResult } from '../lib/freeFestivalRegistration';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '../components/ui/alert-dialog';
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '../components/ui/accordion';
import { Button } from '../components/ui/button';
import { Label } from '../components/ui/label';
import { PartnerEmailInput } from '../components/PartnerEmailInput';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../components/ui/select';
import { MapLink, formatLocation } from '../components/EventScheduleTable';
import { AVAILABILITY_DOT_CLASS } from '../../lib/availabilityColors';

// Only needed once the student moves past the schedule step, so it's
// loaded on demand rather than bundled into this page's main chunk.
const FestivalExtraSteps = lazy(() => import('../components/FestivalExtraSteps'));

// Sentinel role value meaning "let me pick a role for each class
// individually" instead of one role applied to every selection.
const FLEXIBLE_ROLE = '__flexible__';

// Whether (and how) a partner applies across the classes a student picks:
// no partner at all, one partner shared by every class, or a separate one
// chosen per class.
type PartnerChoice = 'solo' | 'shared' | 'per_event';

function formatDate(dateStr: string, opts: Intl.DateTimeFormatOptions, locale = 'en-GB') {
  const [y, m, d] = dateStr.slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(locale, opts);
}

function eventsOverlap(a: EventSimple, b: EventSimple): boolean {
  return new Date(a.start_date).getTime() < new Date(b.end_date).getTime()
    && new Date(a.end_date).getTime() > new Date(b.start_date).getTime();
}

// ── Day grid (interactive) ────────────────────────────────────────────────────
// Same room-header (name + map-pin/address) and ClassCard look as the
// read-only EventScheduleTable on the event detail page, laid out as a day ×
// room × start-time table (desktop) / room accordion (mobile) instead of a
// proportional time axis — just made interactive (click to select/deselect,
// Lock icon for fix_events/already-booked partner slots, dimmed when blocked
// by a time conflict or the membership's max_events cap) and carrying the
// per-role availability dots.

function ScheduleClassCard({
  ev,
  isFixed,
  isSelected,
  isDisabled,
  colors,
  onToggle,
  showRoom = false,
}: {
  ev: EventSimple;
  isFixed: boolean;
  isSelected: boolean;
  isDisabled: boolean;
  colors: Record<string, string> | undefined;
  onToggle: () => void;
  // The room is otherwise conveyed by the accordion/column it sits under
  // (room-grouped mobile accordion, or the desktop table's room header) —
  // only the time-grouped mobile view (see DayScheduleGrid) needs it on
  // the card itself, since several rooms share that view's section.
  showRoom?: boolean;
}) {
  const { t, language } = useLanguage();
  const it = language === 'it';
  // description shows on hover on desktop (plain title tooltip, below) and
  // via an explicit tap-to-expand toggle on mobile (no hover there) — see
  // the ChevronDown button below, which stopPropagation()s so tapping it
  // doesn't also toggle this class's selection.
  const description = (it ? ev.info_it : ev.info_en) || ev.info || '';
  const [expanded, setExpanded] = useState(false);
  const tooltip = [
    ev.name,
    `${ev.start_date.slice(11, 16)}–${ev.end_date.slice(11, 16)}`,
    ev.styles.length > 0 ? ev.styles.map(s => s.name).join(', ') : null,
    ev.level?.name,
    ev.artists.length > 0 ? ev.artists.map(a => a.full_name).join(', ') : null,
    colors ? Object.entries(colors)
      .map(([role, color]) => `${role === 'default' ? t('festival.schedule.availability') : role}: ${color}`)
      .join(', ') : null,
    description || null,
  ].filter(Boolean).join('\n');

  return (
    <div
      title={tooltip}
      onClick={() => !isFixed && onToggle()}
      className={[
        'relative rounded-lg p-2 text-black text-xs shadow-sm h-full transition-all',
        isFixed ? 'cursor-not-allowed' : isDisabled ? 'opacity-35 cursor-not-allowed' : 'cursor-pointer hover:brightness-110 active:scale-[0.98]',
        isSelected ? 'ring-2 ring-white ring-offset-1 ring-offset-transparent brightness-110' : '',
      ].join(' ')}
      style={{ backgroundColor: ev.color ?? '#e67e22' }}
    >
      {isFixed ? (
        <Lock className="absolute top-1.5 right-1.5 size-3 text-white drop-shadow" />
      ) : isSelected && (
        <CheckCircle className="absolute top-1.5 right-1.5 size-3 text-white drop-shadow" />
      )}
      {description && (
        <button
          type="button"
          onClick={e => { e.stopPropagation(); setExpanded(v => !v); }}
          className={`md:hidden absolute top-1.5 right-6 drop-shadow ${expanded ? 'text-white' : 'text-white/80 hover:text-white'}`}
          aria-label={expanded ? t('festival.schedule.hideDetails') : t('festival.schedule.showDetails')}
        >
          <Info className="size-4" />
        </button>
      )}
      <div className="font-medium truncate leading-tight pr-4">{ev.name}</div>
      <div className="opacity-90 text-[11px] mt-0.5">
        {ev.start_date.slice(11, 16)}–{ev.end_date.slice(11, 16)}
        {ev.styles.length > 0 && ` · ${ev.styles.map(s => s.name).join(', ')}`}
        {ev.level && ` · ${ev.level.name}`}
      </div>
      {showRoom && (
        <div className="opacity-90 text-[11px] flex items-center gap-1 truncate">
          <span className="truncate">{ev.room.name}</span>
          <MapLink location={ev.room.location} className="text-white/80 hover:text-white" />
        </div>
      )}
      {ev.artists.length > 0 && (
        <div className="opacity-80 text-[11px] truncate">{ev.artists.map(a => a.full_name).join(', ')}</div>
      )}
      {description && expanded && (
        <div className="md:hidden opacity-90 text-[11px] mt-1.5 pt-1.5 border-t border-white/25 whitespace-pre-line">
          {description}
        </div>
      )}
      {colors && Object.keys(colors).length > 0 && (
        <div className="flex items-center gap-1.5 mt-1 overflow-hidden">
          {Object.entries(colors).map(([role, color]) => (
            <span key={role} className="flex items-center gap-0.5 flex-shrink-0">
              <span className={`size-1.5 rounded-full flex-shrink-0 ${AVAILABILITY_DOT_CLASS[color] ?? 'bg-gray-300'}`} />
              <span className="text-[9px] leading-none opacity-80 truncate">
                {role === 'default' ? t('festival.schedule.availability') : role}
              </span>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

function DayScheduleGrid({
  day,
  dayEvents,
  selectedEventIds,
  fixedEventIds,
  blockedEventIds,
  canSelectMore,
  onToggleEvent,
  availability,
}: {
  day: FestivalDay;
  dayEvents: EventSimple[];
  selectedEventIds: Set<number>;
  fixedEventIds: Set<number>;
  blockedEventIds: Set<number>;
  canSelectMore: boolean;
  onToggleEvent: (id: number) => void;
  // event_id -> { role name (or "default" when the event type has no
  // partner roles) -> "green"|"yellow"|"orange"|"red" }, from
  // GET .../children-availability/. Missing entry = not loaded yet, or
  // not a free-choice festival.
  availability: Record<number, Record<string, string>>;
}) {
  const { t } = useLanguage();

  // One row per distinct start time that day, same as EventScheduleTable —
  // this is a day × room × start-time table, not a proportional time axis,
  // so two classes sharing a start time in the same room (shouldn't happen
  // on a sane schedule) would collide into a single cell.
  const times = useMemo(
    () => [...new Set(dayEvents.map(e => e.start_date.slice(11, 16)))].sort(),
    [dayEvents],
  );

  // One section per distinct start time, each listing every room's class at
  // that time. Rooms within a time slot are just alphabetical; there's no
  // room ordering elsewhere to match.
  const timesWithEvents = useMemo(
    () => times
      .map(time => ({
        time,
        events: dayEvents
          .filter(e => e.start_date.slice(11, 16) === time)
          .sort((a, b) => a.room.name.localeCompare(b.room.name)),
      }))
      .filter(t => t.events.length > 0),
    [times, dayEvents],
  );

  if (day.rooms.length === 0) {
    return <p className="text-sm text-gray-400 py-8 text-center">{t('festival.schedule.noRooms')}</p>;
  }

  const cardFor = (ev: EventSimple, showRoom = false) => {
    const isFixed = fixedEventIds.has(ev.id);
    const isSelected = isFixed || selectedEventIds.has(ev.id);
    const isDisabled = !isFixed && !isSelected && (!canSelectMore || blockedEventIds.has(ev.id));
    return (
      <ScheduleClassCard
        key={ev.id}
        ev={ev}
        isFixed={isFixed}
        isSelected={isSelected}
        isDisabled={isDisabled}
        colors={availability[ev.id]}
        onToggle={() => onToggleEvent(ev.id)}
        showRoom={showRoom}
      />
    );
  };

  return (
    <div>
      {/* Desktop / tablet: day × room × start-time table */}
      <div className="hidden md:block overflow-x-auto">
        <div
          className="grid gap-2"
          style={{ gridTemplateColumns: `72px repeat(${day.rooms.length}, minmax(150px, 1fr))` }}
        >
          <div />
          {day.rooms.map((fr: FestivalRoom) => (
            <div key={fr.id} className="min-w-0 px-2 py-1.5 rounded bg-[#2b2b2b] text-white text-center">
              <div className="text-sm font-medium flex items-center justify-center gap-1">
                <span>{fr.room.name}</span>
                <MapLink location={fr.room.location} />
              </div>
              <div className="text-xs opacity-75 whitespace-normal break-words">{formatLocation(fr.room.location)}</div>
            </div>
          ))}

          {times.map(time => (
            <Fragment key={time}>
              <div className="flex items-center justify-end pr-1 text-xs text-gray-500">
                {time}
              </div>
              {day.rooms.map((fr: FestivalRoom) => {
                const ev = dayEvents.find(e => e.room.id === fr.room.id && e.start_date.slice(11, 16) === time);
                return <div key={`${time}-${fr.id}`}>{ev && cardFor(ev)}</div>;
              })}
            </Fragment>
          ))}
        </div>
      </div>

      {/* Mobile: time accordion, one section per start time, every room's
          class at that time listed together (room shown on each card). */}
      <Accordion type="multiple" defaultValue={timesWithEvents.map(t => `time-${t.time}`)} className="md:hidden">
        {timesWithEvents.map(({ time, events }) => (
          <AccordionItem key={time} value={`time-${time}`}>
            <AccordionTrigger className="text-sm text-gray-700">
              <span className="font-medium">{time}</span>
            </AccordionTrigger>
            <AccordionContent>
              <div className="space-y-2">
                {events.map(ev => cardFor(ev, true))}
              </div>
            </AccordionContent>
          </AccordionItem>
        ))}
      </Accordion>
    </div>
  );
}

// A free-choice festival's children can each have their own event type —
// whether a class needs a role (and which roles) must be read off that
// specific child, never off the parent festival's own event_type, which
// may differ or have none at all.
function eventHasRoles(ev: EventSimple): boolean {
  // Mirrors the backend's own rule exactly (see
  // FreeFestivalEventEntrySerializer.validate()): only partner_roles
  // being defined matters — the separate `partners` count field isn't
  // checked there, and may be 0 on a child event's type even when its
  // partner_roles are set.
  return ev.event_type.partner_roles.length > 0;
}

// Whether the accommodation step has anything to show at all — either a
// room to pick, or an already-locked assignment from a friend (see
// AlloggioStep/FestivalExtraSteps). Shared between RegistrationPanel's own
// "continue" button and the main step state machine below, so both agree
// on whether that step exists for this festival.
function hasAccommodationStep(festival: EventDetail): boolean {
  return festival.available_extra_items.some(i => i.accommodation_type !== null) || !!festival.accommodation_assignment;
}

// Whether the "other extras" step (t-shirt + the ACSI notice) has anything
// to show — a t-shirt to pick, or a required ACSI membership the student
// should see before recap even if there's nothing to choose there.
function hasItemsStep(festival: EventDetail): boolean {
  return festival.available_extra_items.some(i => i.tshirt_type !== null) || !!festival.required_acsi_extra_item;
}

// ── Registration panel (controlled) ──────────────────────────────────────────

// Exposed so the parent can also trigger the same validated "continue" from
// a second button placed after the day schedule — the day picker lives
// outside this component, so a plain prop can't reach the handler here.
export interface RegistrationPanelHandle {
  continue: () => void;
}

const RegistrationPanel = forwardRef<RegistrationPanelHandle, {
  festival: EventDetail;
  accessToken: string | null;
  selectedMembershipId: string;
  onMembershipChange: (v: string) => void;
  selectedRoleId: string;
  onRoleChange: (v: string) => void;
  maxEvents: number | null;
  selectedEvents: EventSimple[];
  perEventRoleIds: Record<number, string>;
  onPerEventRoleChange: (eventId: number, roleId: string) => void;
  sharedPartner: boolean;
  partnerChoice: PartnerChoice;
  onPartnerChoiceChange: (choice: PartnerChoice) => void;
  partnerEmail: string;
  onPartnerEmailChange: (v: string) => void;
  perEventPartnerEmails: Record<number, string>;
  onPerEventPartnerEmailChange: (eventId: number, email: string) => void;
  // Owned by the parent (not local state here) so the per-class detail
  // rows — which show these same errors — can be rendered further down
  // the page, after the day schedule, via PartnerSelectionSection.
  perEventErrors: Record<number, string>;
  onPerEventErrorsChange: (errors: Record<number, string>) => void;
  onContinue: () => void;
}>(function RegistrationPanel({
  festival,
  accessToken,
  selectedMembershipId,
  onMembershipChange,
  selectedRoleId,
  onRoleChange,
  maxEvents,
  selectedEvents,
  perEventRoleIds,
  onPerEventRoleChange,
  sharedPartner,
  partnerChoice,
  onPartnerChoiceChange,
  partnerEmail,
  onPartnerEmailChange,
  perEventPartnerEmails,
  onPerEventPartnerEmailChange,
  onPerEventErrorsChange,
  onContinue,
}, ref) {
  const { t, language } = useLanguage();
  const { user } = useAuth();
  // Shown preemptively off the whole festival's children, not just the
  // currently selected ones — otherwise this scaffolding (role picker,
  // "same partner" toggle) would pop in and out as the selection changes.
  const hasRoles = festival.events.some(eventHasRoles);
  // The single role picked once (non-flexible mode) needs a role list too
  // — the union of every selectable child's own roles, since the parent
  // festival's own event_type may not carry any of its own.
  const roleOptions = useMemo(() => {
    const byId = new Map<number, { id: number; name: string }>();
    for (const ev of festival.events) {
      if (!eventHasRoles(ev)) continue;
      for (const r of ev.event_type.partner_roles) byId.set(r.id, r);
    }
    return Array.from(byId.values());
  }, [festival.events]);
  const hasMemberships = festival.memberships.length > 0;
  const isFlexible = selectedRoleId === FLEXIBLE_ROLE;
  const selectedCount = selectedEvents.length;

  // The popup list, plus a per-event map (owned by the parent — see
  // PartnerSelectionSection) so the specific offending row can also be
  // flagged in red — both client-side checks (unresolved partner email)
  // and backend-reported errors (already-booked partner, missing role,
  // plan limit, …) feed into the same two pieces of state instead of
  // separate ad-hoc error UIs.
  const [dialogErrors, setDialogErrors] = useState<string[]>([]);

  const remaining = maxEvents !== null ? maxEvents - selectedCount : null;
  const hasSelectedAll = maxEvents === null || selectedCount >= maxEvents;
  // Only the selected classes that actually have roles need one picked —
  // a roleless class in the mix must never block registration.
  // Already-booked events don't need a role decision here at all — their
  // role was set by the earlier pairing and no picker is shown for them.
  const anySelectedHasRoles = selectedEvents.some(ev => !ev.already_booked && eventHasRoles(ev));
  const allPerEventRolesSet = selectedEvents.every(
    ev => ev.already_booked || !eventHasRoles(ev) || !!perEventRoleIds[ev.id],
  );
  const roleSatisfied = !anySelectedHasRoles || (isFlexible ? allPerEventRolesSet : !!selectedRoleId);

  // The button is never disabled — every requirement below is instead
  // surfaced as a readable list in the error dialog on click, so the
  // student always sees exactly what's still missing instead of just a
  // greyed-out button. Only a client-side pre-check here — the actual
  // submission still happens from the recap step (see
  // FestivalSchedulePage's own handleRegister), once extras (if any) have
  // also been chosen.
  const handleContinue = () => {
    setDialogErrors([]);
    onPerEventErrorsChange({});

    const errors: string[] = [];

    if (hasMemberships && !selectedMembershipId) {
      errors.push(language === 'it' ? 'Seleziona un piano per continuare.' : 'Select a plan to continue.');
    }

    if (!hasSelectedAll && remaining !== null && remaining > 0) {
      errors.push(language === 'it'
        ? `Seleziona ancora ${remaining} ${remaining === 1 ? 'lezione' : 'lezioni'} per continuare.`
        : `Select ${remaining} more ${remaining === 1 ? 'class' : 'classes'} to continue.`);
    }

    if (anySelectedHasRoles) {
      if (isFlexible) {
        if (!allPerEventRolesSet) {
          errors.push(language === 'it'
            ? 'Seleziona un ruolo per ogni lezione scelta.'
            : 'Select a role for each class you chose.');
        }
      } else if (!selectedRoleId) {
        errors.push(language === 'it' ? 'Seleziona il tuo ruolo.' : 'Select your role.');
      }
    }

    const missingPartnerEvents = selectedEvents.filter(ev => {
      // Already booked here as someone else's partner — no partner input
      // is ever collected or sent for it, so it can't be the one missing
      // a partner either.
      if (ev.already_booked) return false;
      const email = sharedPartner ? partnerEmail : (perEventPartnerEmails[ev.id] ?? '');
      return partnerChoice === 'shared' && email.trim().length === 0;
    });
    // Caught here too, not just server-side — same comparison the backend
    // falls back to (FreeFestivalEventEntrySerializer.validate() in
    // backend/booking/serializers.py), so the student sees it immediately
    // on "Continua" instead of only after the final submit round-trip.
    const selfPartnerEvents = partnerChoice === 'solo' || !user?.email ? [] : selectedEvents.filter(ev => {
      if (ev.already_booked) return false;
      const email = sharedPartner ? partnerEmail : (perEventPartnerEmails[ev.id] ?? '');
      return email.trim().toLowerCase() === user.email.trim().toLowerCase();
    });
    const perEventMessages: Record<number, string> = {};
    if (missingPartnerEvents.length > 0) {
      const message = t('festival.registration.partnerEmailRequired');
      missingPartnerEvents.forEach(ev => { perEventMessages[ev.id] = message; });
      errors.push(...missingPartnerEvents.map(ev => `${ev.name}: ${message}`));
    }
    if (selfPartnerEvents.length > 0) {
      const message = t('festival.registration.partnerEmailSelf');
      selfPartnerEvents.forEach(ev => { perEventMessages[ev.id] = message; });
      errors.push(...selfPartnerEvents.map(ev => `${ev.name}: ${message}`));
    }
    if (Object.keys(perEventMessages).length > 0) {
      onPerEventErrorsChange(perEventMessages);
    }

    if (errors.length > 0) {
      setDialogErrors(errors);
      return;
    }

    onContinue();
  };

  useImperativeHandle(ref, () => ({
    continue: handleContinue,
  }), [handleContinue]);

  if (festival.already_booked) {
    return (
      <div className="flex items-center gap-2 px-4 py-3 bg-green-50 border border-green-200 rounded-lg text-sm text-green-800">
        <CheckCircle className="size-4 text-green-600 flex-shrink-0" />
        {t('festival.registration.alreadyBooked')}
      </div>
    );
  }

  return (
    <>
    <div className="border rounded-lg p-4 bg-gray-50 space-y-3">
      <h2 className="text-sm font-semibold text-[#2b2b2b] uppercase tracking-wide">{t('festival.registration.title')}</h2>
      <div className="flex flex-wrap gap-3 items-end">
        {hasMemberships && (
          <div className="space-y-1.5">
            <label className="text-xs text-gray-500">{t('festival.registration.membership')}</label>
            <Select value={selectedMembershipId} onValueChange={onMembershipChange}>
              <SelectTrigger className="min-w-48">
                <SelectValue placeholder={t('festival.registration.selectMembership')} />
              </SelectTrigger>
              <SelectContent>
                {festival.memberships.map(m => (
                  <SelectItem key={m.id} value={String(m.id)}>
                    {m.name}{m.contribution > 0 ? ` — €${m.contribution}` : ''}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
        {hasRoles && (
          <div className="space-y-1.5">
            <label className="text-xs text-gray-500">{t('festival.registration.role')}</label>
            <Select value={selectedRoleId} onValueChange={onRoleChange}>
              <SelectTrigger className="min-w-40">
                <SelectValue placeholder={t('festival.registration.selectRole')} />
              </SelectTrigger>
              <SelectContent>
                {roleOptions.map(r => (
                  <SelectItem key={r.id} value={String(r.id)}>{r.name}</SelectItem>
                ))}
                <SelectItem value={FLEXIBLE_ROLE}>{t('festival.registration.flexibleRole')}</SelectItem>
              </SelectContent>
            </Select>
          </div>
        )}
      </div>
      {/* No "Continua" button here anymore — "Con chi partecipi?" (and its
          per-class details) moved below the schedule, so this top card no
          longer ends the set of things to fill in before continuing; the
          single Continua button is the one after the day schedule now. */}
      {!!selectedMembershipId && remaining !== null && remaining > 0 && (
        <p className="text-xs text-amber-600">
          {language === 'it'
            ? `Seleziona ancora ${remaining} ${remaining === 1 ? 'lezione' : 'lezioni'} per iscriverti`
            : `Select ${remaining} more ${remaining === 1 ? 'event' : 'events'} to register`}
        </p>
      )}
      {/* "Con chi partecipi?" (and its per-class details) now renders
          after the day schedule instead of here — see
          PartnerSelectionSection. */}
    </div>
    <AlertDialog open={dialogErrors.length > 0} onOpenChange={open => !open && setDialogErrors([])}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <AlertCircle className="size-5 text-red-500" />
            {t('festival.registration.errorDialogTitle')}
          </AlertDialogTitle>
          <AlertDialogDescription asChild>
            <ul className="list-disc pl-5 space-y-1 text-left">
              {dialogErrors.map((message, idx) => <li key={idx}>{message}</li>)}
            </ul>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogAction onClick={() => setDialogErrors([])}>
            OK
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
    </>
  );
});

// Split out of RegistrationPanel so the whole "who's your partner" question
// (choice + shared email + per-class details) renders after the day
// schedule instead of above it — the student picks classes first, then
// decides who they're paired with, right below the list they're already
// looking at. All this state (partnerChoice, perEventErrors, etc.) is
// owned by the parent, so RegistrationPanel.handleContinue and this
// component share one source of truth.
function PartnerSelectionSection({
  festival,
  accessToken,
  selectedEvents,
  perEventRoleIds,
  onPerEventRoleChange,
  partnerChoice,
  onPartnerChoiceChange,
  partnerEmail,
  onPartnerEmailChange,
  sharedPartner,
  isFlexible,
  perEventPartnerEmails,
  onPerEventPartnerEmailChange,
  perEventErrors,
}: {
  festival: EventDetail;
  accessToken: string | null;
  selectedEvents: EventSimple[];
  perEventRoleIds: Record<number, string>;
  onPerEventRoleChange: (eventId: number, roleId: string) => void;
  partnerChoice: PartnerChoice;
  onPartnerChoiceChange: (choice: PartnerChoice) => void;
  partnerEmail: string;
  onPartnerEmailChange: (v: string) => void;
  sharedPartner: boolean;
  isFlexible: boolean;
  perEventPartnerEmails: Record<number, string>;
  onPerEventPartnerEmailChange: (eventId: number, email: string) => void;
  perEventErrors: Record<number, string>;
}) {
  const { t, language } = useLanguage();
  const hasRoles = festival.events.some(eventHasRoles);
  if (!hasRoles) return null;
  // Only the rows that actually have something to show — a role picker,
  // a per-class partner input, or an error — so a roleless class doesn't
  // render an empty row next to the ones that do.
  const detailRows = selectedEvents.filter(ev =>
    !!perEventErrors[ev.id]
    || (!ev.already_booked && ((isFlexible && eventHasRoles(ev)) || (hasRoles && !sharedPartner))),
  );

  return (
    <div className="border rounded-lg p-4 bg-gray-50 space-y-3">
      <p className="text-sm font-medium text-[#2b2b2b]">{t('festival.registration.partnerQuestion')}</p>
      <div className="flex flex-col gap-1.5 md:flex-row">
        {([
          ['solo', 'festival.registration.partnerSolo', 'festival.registration.partnerSoloDesc'],
          ['shared', 'festival.registration.partnerShared', 'festival.registration.partnerSharedDesc'],
          ['per_event', 'festival.registration.partnerPerEvent', 'festival.registration.partnerPerEventDesc'],
        ] as [PartnerChoice, string, string][]).map(([choice, titleKey, descKey]) => (
          <label
            key={choice}
            className={[
              'flex items-start gap-2.5 rounded-xl border p-2.5 cursor-pointer transition-colors md:flex-1',
              partnerChoice === choice ? 'border-[#2b2b2b] bg-[#2b2b2b]/5' : 'border-gray-200 hover:bg-gray-50',
            ].join(' ')}
          >
            <input
              type="radio"
              name="free-festival-partner-choice"
              className="mt-0.5"
              checked={partnerChoice === choice}
              onChange={() => onPartnerChoiceChange(choice)}
            />
            <span>
              <span className="block text-sm font-medium text-[#2b2b2b]">{t(titleKey)}</span>
              <span className="block text-xs text-gray-500">{t(descKey)}</span>
            </span>
          </label>
        ))}
      </div>
      {partnerChoice === 'shared' && (
        <>
          <div className="flex items-start gap-1.5 rounded-md bg-orange-100 p-2.5">
            <Info className="size-4 flex-shrink-0 text-red-800 mt-0.5" />
            <p className="text-xs text-red-800">{t('festival.registration.partnerNote')}</p>
          </div>
          <div className="max-w-sm">
            {/* Still looks the email up live and shows whether that person
                is registered — purely informational now, since the backend
                is the sole authority on resolving the email and only ever
                links the partner's own Booking once they register
                themselves. */}
            <PartnerEmailInput
              value={partnerEmail}
              onChange={onPartnerEmailChange}
              onResolved={() => {}}
              accessToken={accessToken}
              language={language}
              eventId={festival.id}
              notFoundMessage={t('festival.registration.partnerEmailNoAccount')}
            />
          </div>
        </>
      )}
      {/* Gated on detailRows alone, NOT on !sharedPartner — a flexible
          role still needs a per-class picker even with "Stesso partner",
          since role and partner choice are independent. (Regression:
          this list used to be gated on !sharedPartner too, which hid the
          role picker entirely for flexible+shared and left "Continua"
          permanently failing with "select a role for each class" with no
          way to satisfy it — caught by Chrome testing.) */}
      {detailRows.length > 0 && (
        <div className="space-y-2">
          {/* There's no single shared email box here for this note to sit
              next to, so it belongs right above the per-class list it
              explains — only relevant for "Partner diversi" though, since
              a flexible-role-only row (shared partner) has no partner
              input to name. */}
          {!sharedPartner && (
            <div className="flex items-start gap-1.5 rounded-md bg-orange-100 p-2.5">
              <Info className="size-4 flex-shrink-0 text-red-800 mt-0.5" />
              <p className="text-xs text-red-800">{t('festival.registration.partnerNote')}</p>
            </div>
          )}
          <p className="text-xs font-medium text-gray-500 uppercase tracking-wide">
            {t('festival.registration.detailsPerClass')}
          </p>
          <div className="space-y-1.5">
            {detailRows.map(ev => (
              <div key={ev.id} className="space-y-1">
                {/* Stacked (one row each for name, role, partner) rather
                    than packed into a single flex row — on a narrow screen
                    a shared row squeezed the role/partner inputs in next
                    to the class name, truncating the name down to
                    nothing. */}
                <div className="flex flex-col gap-1.5 bg-white border rounded-md px-3 py-2">
                  <span className="text-sm text-[#2b2b2b] font-medium">
                    {ev.name} — {ev.start_date.slice(11, 16)}
                  </span>
                  {isFlexible && eventHasRoles(ev) && (
                    <Select
                      value={perEventRoleIds[ev.id] ?? ''}
                      onValueChange={v => onPerEventRoleChange(ev.id, v)}
                    >
                      <SelectTrigger className="w-full h-8 text-xs">
                        <SelectValue placeholder={t('festival.registration.selectRole')} />
                      </SelectTrigger>
                      <SelectContent>
                        {ev.event_type.partner_roles.map(r => (
                          <SelectItem key={r.id} value={String(r.id)}>{r.name}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  )}
                  {hasRoles && !sharedPartner && (
                    <PartnerEmailInput
                      value={perEventPartnerEmails[ev.id] ?? ''}
                      onChange={email => onPerEventPartnerEmailChange(ev.id, email)}
                      onResolved={() => {}}
                      accessToken={accessToken}
                      language={language}
                      eventId={ev.id}
                      notFoundMessage={t('festival.registration.partnerEmailNoAccount')}
                    />
                  )}
                </div>
                {perEventErrors[ev.id] && (
                  <p className="text-xs text-red-600 pl-1">{perEventErrors[ev.id]}</p>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

export function FestivalSchedulePage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const { user, accessToken } = useAuth();
  const { t, language } = useLanguage();
  const locale = language === 'it' ? 'it-IT' : 'en-GB';

  const festivalId = id ? Number(id) : null;
  const { days, loading: loadingDays } = useFestivalDays(accessToken, festivalId);

  // A single multi-events festival (plus its already-resolved children) via
  // the dedicated detail endpoint — not the whole events table paged in and
  // filtered client-side, which doesn't scale as the table grows.
  const [festival, setFestival] = useState<EventDetail | null>(null);
  const [loadingFestival, setLoadingFestival] = useState(true);

  const fetchFestival = useCallback(async () => {
    if (!festivalId) {
      setFestival(null);
      setLoadingFestival(false);
      return;
    }
    setLoadingFestival(true);
    try {
      const res = accessToken
        ? await authFetch(`/api/events/events/${festivalId}/detail/`, accessToken)
        : await fetch(apiUrl(`/api/events/events/${festivalId}/detail/`));
      if (!res.ok) throw new Error(`${res.status}`);
      setFestival(await res.json());
    } catch {
      setFestival(null);
    } finally {
      setLoadingFestival(false);
    }
  }, [festivalId, accessToken]);

  useEffect(() => { fetchFestival(); }, [fetchFestival]);

  // Per-child-event traffic-light availability (green/yellow/orange/red
  // per role, or a single "default" entry for roleless events) — [] for
  // anything that isn't a free-choice festival, so this is always safe to
  // fetch alongside the festival detail above.
  const [availability, setAvailability] = useState<Record<number, Record<string, string>>>({});

  const fetchAvailability = useCallback(async () => {
    if (!festivalId) {
      setAvailability({});
      return;
    }
    try {
      const res = accessToken
        ? await authFetch(`/api/events/events/${festivalId}/children-availability/`, accessToken)
        : await fetch(apiUrl(`/api/events/events/${festivalId}/children-availability/`));
      if (!res.ok) throw new Error(`${res.status}`);
      const data: { event_id: number; colors: Record<string, string> }[] = await res.json();
      setAvailability(Object.fromEntries(data.map(d => [d.event_id, d.colors])));
    } catch {
      setAvailability({});
    }
  }, [festivalId, accessToken]);

  useEffect(() => { fetchAvailability(); }, [fetchAvailability]);

  const [openDays, setOpenDays] = useState<Set<number>>(new Set());
  const initializedRef = useRef(false);

  // Flow: schedule (pick classes) -> extras (only when the festival has
  // available_extra_items) -> recap (review + confirm), submitted from
  // handleRegister below.
  const [step, setStep] = useState<'schedule' | 'accommodation' | 'items' | 'recap'>('schedule');
  const [selectedAccommodationExtraItemId, setSelectedAccommodationExtraItemId] = useState<number | ''>('');
  const [accommodationRoomType, setAccommodationRoomType] = useState<AccommodationRoomType | ''>('');
  const [roommateEmails, setRoommateEmails] = useState<string[]>([]);
  // Explicit "I don't want a room" opt-out — see FestivalExtraSteps.
  const [declineAccommodation, setDeclineAccommodation] = useState(false);
  const [selectedTshirtExtraItemId, setSelectedTshirtExtraItemId] = useState<number | ''>('');
  const [registerStatus, setRegisterStatus] = useState<'idle' | 'loading' | 'success' | 'error'>('idle');
  // Set once registration succeeds — drives RegistrationResultDialog below
  // (waiting/accepted/pay now), shown before navigating anywhere away.
  const [registrationResult, setRegistrationResult] = useState<FreeFestivalRegistrationResult | null>(null);
  const [registerErrors, setRegisterErrors] = useState<string[]>([]);
  const { fetchFor: fetchCommunications } = useCommunicationsForUser(accessToken);
  const [consentOpen, setConsentOpen] = useState(false);
  const [consentCommunications, setConsentCommunications] = useState<Communication[]>([]);
  // Consents tied to the chosen accommodation/t-shirt extra item — shown
  // inline under that item's own section in FestivalExtraSteps, not in the
  // popup above (that one's left for event/plan-level consents only).
  const [accommodationCommunications, setAccommodationCommunications] = useState<Communication[]>([]);
  const [tshirtCommunications, setTshirtCommunications] = useState<Communication[]>([]);
  const [extraItemConsentChecks, setExtraItemConsentChecks] = useState<Record<number, boolean>>({});

  useEffect(() => {
    if (!selectedAccommodationExtraItemId) { setAccommodationCommunications([]); return; }
    fetchCommunications({ extraItem: selectedAccommodationExtraItemId }).then(setAccommodationCommunications);
  }, [selectedAccommodationExtraItemId, fetchCommunications]);

  useEffect(() => {
    if (!selectedTshirtExtraItemId) { setTshirtCommunications([]); return; }
    fetchCommunications({ extraItem: selectedTshirtExtraItemId }).then(setTshirtCommunications);
  }, [selectedTshirtExtraItemId, fetchCommunications]);

  const handleToggleCommunicationCheck = (id: number, checked: boolean) =>
    setExtraItemConsentChecks(prev => ({ ...prev, [id]: checked }));

  // Someone else already listed this student as a "friends" roommate —
  // their own accommodation choice is pre-filled (and locked, in
  // FestivalExtraSteps) to match instead of asking them to pick again.
  useEffect(() => {
    const assignment = festival?.accommodation_assignment;
    if (!assignment) return;
    setSelectedAccommodationExtraItemId(assignment.extra_item_id);
    setAccommodationRoomType(assignment.type);
    setRoommateEmails(assignment.roommates.map(r => r.email));
  }, [festival]);

  // Selection state
  const [selectedMembershipId, setSelectedMembershipId] = useState('');
  const [selectedRoleId, setSelectedRoleId] = useState('');
  // Lets the second "continue" button below the day picker trigger the
  // same validated handler as the one inside RegistrationPanel.
  const registrationPanelRef = useRef<RegistrationPanelHandle>(null);
  const [selectedEventIds, setSelectedEventIds] = useState<Set<number>>(new Set());
  // Per-class role, only used when selectedRoleId === FLEXIBLE_ROLE.
  const [perEventRoleIds, setPerEventRoleIds] = useState<Record<number, string>>({});
  // Partner: no partner at all, one shared across every chosen event, or
  // one per event — mirrors the role/flexible-role split above.
  const [partnerChoice, setPartnerChoice] = useState<PartnerChoice>('shared');
  const sharedPartner = partnerChoice !== 'per_event';
  const [partnerEmail, setPartnerEmail] = useState('');
  const [perEventPartnerEmails, setPerEventPartnerEmails] = useState<Record<number, string>>({});
  // Lifted out of RegistrationPanel so the per-class role/partner rows can
  // be rendered further down the page, after the day schedule, while still
  // sharing the same error state RegistrationPanel.handleContinue fills in.
  const [perEventErrors, setPerEventErrors] = useState<Record<number, string>>({});

  const handlePartnerChoiceChange = (choice: PartnerChoice) => {
    setPartnerChoice(choice);
    if (choice === 'solo') {
      // Nothing to show while solo, and nothing left over to resubmit if
      // the student picked solo after already typing a shared partner.
      setPartnerEmail('');
    }
  };

  // Open first day once loaded
  useEffect(() => {
    if (days.length > 0 && !initializedRef.current) {
      initializedRef.current = true;
      setOpenDays(new Set([days[0].id]));
    }
  }, [days]);

  // Reset event selection when membership changes
  useEffect(() => {
    setSelectedEventIds(new Set());
    setPerEventRoleIds({});
    setPerEventPartnerEmails({});
  }, [selectedMembershipId]);

  // Already resolved by the detail endpoint — no separate full-table
  // fetch/filter needed to find this festival's children.
  const childEvents = festival?.events ?? [];

  // Events the viewer already has a Booking for — typically because
  // someone else named them as a partner on a free-festival entry, which
  // never gets its own Contribution. Shown pre-selected and locked (like
  // fix_events), but unlike fix_events these DO count toward max_events
  // and DO get resubmitted, so the backend can link them to the real
  // Contribution this registration creates (see
  // FreeFestivalContributionSerializer.create()'s merge-on-existing-row
  // handling).
  const alreadyBookedEventIds = useMemo(
    () => new Set(childEvents.filter(e => e.already_booked).map(e => e.id)),
    [childEvents],
  );

  // Re-add already-booked events after the reset above (same dependency,
  // so this runs right after it) and whenever the festival data itself
  // first reports them — the viewer never gets to start without them.
  useEffect(() => {
    if (alreadyBookedEventIds.size === 0) return;
    setSelectedEventIds(prev => {
      const next = new Set(prev);
      alreadyBookedEventIds.forEach(id => next.add(id));
      return next;
    });
  }, [alreadyBookedEventIds, selectedMembershipId]);

  // Derive max_events from the selected membership (null = unlimited).
  const selectedMembership = useMemo(
    () => festival?.memberships.find(m => String(m.id) === selectedMembershipId) ?? null,
    [festival, selectedMembershipId],
  );

  // fix_events (bundled with the plan, e.g. a festival party) are shown
  // pre-selected and locked — the student can't remove them, and they
  // don't need to be (re)submitted: the backend adds them automatically.
  const fixedEventIds = useMemo(
    () => new Set(selectedMembership?.fix_events.map(e => e.id) ?? []),
    [selectedMembership],
  );
  const fixedChildEvents = useMemo(
    () => childEvents.filter(e => fixedEventIds.has(e.id)),
    [childEvents, fixedEventIds],
  );

  // What the grid renders as locked (Lock icon, not clickable) — both
  // fix_events and already-booked-as-partner events, even though only
  // the latter is part of selectedEventIds/the submitted payload.
  const lockedEventIds = useMemo(
    () => new Set([...fixedEventIds, ...alreadyBookedEventIds]),
    [fixedEventIds, alreadyBookedEventIds],
  );

  const selectedEvents = useMemo(
    () => childEvents.filter(e => selectedEventIds.has(e.id)),
    [childEvents, selectedEventIds],
  );

  // What the recap shows: everything the student picked themselves, plus
  // fix_events — bundled with the plan and never part of
  // selectedEventIds/the submitted payload (the backend adds them on its
  // own), but still part of what they're signing up for.
  const recapEvents = useMemo(
    () => [...fixedChildEvents, ...selectedEvents],
    [fixedChildEvents, selectedEvents],
  );

  // Events that conflict in time with any currently selected OR fixed event
  const blockedEventIds = useMemo(() => {
    const occupying = [...selectedEvents, ...fixedChildEvents];
    const blocked = new Set<number>();
    for (const ev of childEvents) {
      if (selectedEventIds.has(ev.id) || fixedEventIds.has(ev.id)) continue;
      if (occupying.some(sel => eventsOverlap(ev, sel))) blocked.add(ev.id);
    }
    return blocked;
  }, [childEvents, selectedEventIds, selectedEvents, fixedChildEvents, fixedEventIds]);

  // max_events is how many the student picks themselves — fix_events are
  // additional, booked on top, never counted against this number.
  const maxEvents: number | null = selectedMembership?.max_events ?? null;
  const remaining: number | null = maxEvents === null ? null : maxEvents - selectedEventIds.size;
  // Can select more if: unlimited (null), or remaining > 0
  const canSelectMore = remaining === null || remaining > 0;
  // Show the counter only when a membership is chosen (or the festival has no memberships)
  const showCounter = !!selectedMembershipId || (festival?.memberships.length === 0);

  const toggleDay = (dayId: number) =>
    setOpenDays(prev => {
      const next = new Set(prev);
      next.has(dayId) ? next.delete(dayId) : next.add(dayId);
      return next;
    });

  const toggleEvent = (eventId: number) => {
    if (alreadyBookedEventIds.has(eventId)) return;
    if (selectedEventIds.has(eventId)) {
      setSelectedEventIds(prev => {
        const next = new Set(prev);
        next.delete(eventId);
        return next;
      });
      setPerEventRoleIds(prev => {
        const { [eventId]: _removed, ...rest } = prev;
        return rest;
      });
      setPerEventPartnerEmails(prev => {
        const { [eventId]: _removed, ...rest } = prev;
        return rest;
      });
      setPerEventPartnerIds(prev => {
        const { [eventId]: _removed, ...rest } = prev;
        return rest;
      });
      return;
    }
    if (blockedEventIds.has(eventId)) return;
    if (!canSelectMore) {
      toast.error(t('festival.schedule.maxEventsError'));
      return;
    }
    setSelectedEventIds(prev => new Set(prev).add(eventId));
  };

  const handlePerEventPartnerEmailChange = (eventId: number, email: string) =>
    setPerEventPartnerEmails(prev => ({ ...prev, [eventId]: email }));

  const handlePerEventRoleChange = (eventId: number, roleId: string) =>
    setPerEventRoleIds(prev => ({ ...prev, [eventId]: roleId }));

  // Gate in front of handleRegister: any Communication tied to this
  // festival or the chosen plan must be flagged by the student first —
  // extra-item-level consents are already handled inline, in the extras
  // step itself (FestivalExtraSteps won't let the student past it
  // otherwise), so they're not re-asked here. No matches means nothing to
  // show, so registration proceeds immediately instead of popping an
  // empty dialog.
  const extraItemConsentIds = [...accommodationCommunications, ...tshirtCommunications].map(c => c.id);

  const handleRegisterClick = async () => {
    if (!festival) return;
    const communications = await fetchCommunications({
      event: festival.id,
      plan: selectedMembershipId ? Number(selectedMembershipId) : '',
    });
    if (communications.length === 0) {
      handleRegister(extraItemConsentIds);
      return;
    }
    setConsentCommunications(communications);
    setConsentOpen(true);
  };

  // The actual submission, now triggered from the recap step's confirm
  // button rather than directly off the schedule step — role/partner
  // unresolved-email checks already ran in RegistrationPanel.handleContinue
  // before the student could get here. consentCommunicationIds (flagged in
  // the dialog gated by handleRegisterClick above) are saved against the
  // contribution this call creates, once registration itself has succeeded.
  const handleRegister = async (consentCommunicationIds: number[] = []) => {
    if (!accessToken || !festival) return;
    setRegisterErrors([]);
    setRegisterStatus('loading');
    const selectedAccommodation = festival.available_extra_items.find(
      item => item.id === selectedAccommodationExtraItemId,
    );
    // The room-type selector is hidden for a single-occupancy accommodation
    // (there's no one to share it with), so accommodationRoomType is never
    // set in that case — the backend still requires some type on the
    // payload, but single-occupancy rooms are assigned before type is even
    // looked at, so any valid value works here.
    const effectiveRoomType = selectedAccommodation && selectedAccommodation.accommodation_type!.occupants_per_room === 1
      ? 'mixed'
      : accommodationRoomType;
    const { submitFreeFestivalRegistration } = await import('../lib/freeFestivalRegistration');
    const result = await submitFreeFestivalRegistration({
      accessToken,
      festivalId: festival.id,
      selectedEvents,
      selectedMembershipId,
      selectedRoleId,
      isFlexible: selectedRoleId === FLEXIBLE_ROLE,
      perEventRoleIds,
      sharedPartner,
      partnerEmail,
      perEventPartnerEmails,
      accommodationExtraItemId: selectedAccommodationExtraItemId,
      accommodationRoomType: effectiveRoomType,
      roommateEmails,
      tshirtExtraItemId: selectedTshirtExtraItemId,
    });
    if (!result.ok) {
      // A partner-conflict class (e.g. the partner maxed out their own
      // plan in the meantime — only discoverable at submit time, see
      // submitFreeFestivalRegistration) is deselected rather than left
      // for the student to resubmit as-is, since resubmitting unchanged
      // would just fail the same way again. Sent back to the schedule
      // step to pick a replacement, now short of their max_events count.
      if (result.failedEventIds.length > 0) {
        setSelectedEventIds(prev => {
          const next = new Set(prev);
          result.failedEventIds.forEach(id => next.delete(id));
          return next;
        });
        setStep('schedule');
      }
      // Re-fetch the festival so any class a partner has, in the meantime,
      // added the student to (already_booked flips true) shows up — the
      // existing alreadyBookedEventIds effect below picks it up and adds
      // it to selectedEventIds on its own; nothing the student already
      // typed for their other classes is touched by this.
      fetchFestival();
      const messages = result.messages.length > 0 ? result.messages : [t('festival.registration.error')];
      setRegisterErrors(result.hasPartnerConflict ? [t('festival.registration.partnerConflictError'), ...messages] : messages);
      setRegisterStatus('error');
      return;
    }
    if (consentCommunicationIds.length > 0) {
      const { saveConsents } = await import('../lib/saveConsents');
      await saveConsents({
        accessToken,
        communicationIds: consentCommunicationIds,
        contributionId: result.contribution.id,
      });
    }
    setRegisterStatus('success');
    // Navigation now happens from the result dialog's own buttons
    // (handlePayLater/handlePayNow below), not immediately here — the
    // student needs to see the waiting/accepted outcome first.
    setRegistrationResult(result.contribution);
  };

  const handlePayLater = () => {
    setRegistrationResult(null);
    navigate('/events');
  };

  const handlePayNow = () => {
    if (!registrationResult || !festival) return;
    const contribution = registrationResult;
    setRegistrationResult(null);
    navigate('/checkout', {
      state: {
        items: [{
          id: contribution.id,
          eventName: festival.name,
          membershipName: contribution.membership?.name ?? '—',
          payerEmail: contribution.user_email,
          payerRole: contribution.role,
          partnerEmail: null,
          partnerRole: null,
          amount: contribution.amount,
          discounted_amount: contribution.discounted_amount,
          remaining_amount: contribution.remaining_amount,
          start_date: contribution.start_date,
          end_date: contribution.end_date,
          discounts: contribution.discounts,
          extra_items: contribution.extra_items,
        }],
      },
    });
  };

  if (!user) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }

  if (loadingFestival || loadingDays) {
    return (
      <div className="flex justify-center py-24">
        <Loader2 className="size-6 animate-spin text-[#e67e22]" />
      </div>
    );
  }

  if (!festival) {
    return (
      <div className="container mx-auto px-4 py-12 text-center text-gray-500">
        {t('festival.schedule.notFound')}
      </div>
    );
  }

  return (
    <div className="container mx-auto px-4 py-8 space-y-6">
      {/* Header */}
      <div className="flex items-center gap-4">
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            // Steps nest inside this one page (schedule -> accommodation ->
            // items -> recap, skipping whichever of the middle two don't
            // apply to this festival) — only leaving the first one actually
            // leaves the page itself; from any of the others, this button
            // just steps back one, same as each step's own "Back" button.
            if (step === 'recap') {
              setStep(hasItemsStep(festival) ? 'items' : hasAccommodationStep(festival) ? 'accommodation' : 'schedule');
            } else if (step === 'items') {
              setStep(hasAccommodationStep(festival) ? 'accommodation' : 'schedule');
            } else if (step === 'accommodation') {
              setStep('schedule');
            } else {
              navigate(-1);
            }
          }}
        >
          <ArrowLeft className="size-4 mr-1" /> {t('festival.schedule.back')}
        </Button>
        <div>
          <h1 className="text-2xl font-bold text-[#2b2b2b]">{festival.name}</h1>
          <p className="text-sm text-gray-500">
            {formatDate(festival.start_date, { day: 'numeric', month: 'long', year: 'numeric' }, locale)}
            {' – '}
            {formatDate(festival.end_date, { day: 'numeric', month: 'long', year: 'numeric' }, locale)}
          </p>
        </div>
      </div>

      {step === 'schedule' && (
        <>
          {/* Availability legend */}
          {Object.keys(availability).length > 0 && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-500">
              <span className="flex items-center gap-1">
                <span className="size-2 rounded-full bg-green-600" />
                {t('festival.schedule.availabilityLegendGreen')}
              </span>
              <span className="flex items-center gap-1">
                <span className="size-2 rounded-full bg-yellow-500" />
                {t('festival.schedule.availabilityLegendYellow')}
              </span>
              <span className="flex items-center gap-1">
                <span className="size-2 rounded-full bg-orange-500" />
                {t('festival.schedule.availabilityLegendOrange')}
              </span>
              <span className="flex items-center gap-1">
                <span className="size-2 rounded-full bg-red-600" />
                {t('festival.schedule.availabilityLegendRed')}
              </span>
            </div>
          )}

          {/* Registration */}
          <RegistrationPanel
            ref={registrationPanelRef}
            festival={festival}
            accessToken={accessToken}
            selectedMembershipId={selectedMembershipId}
            onMembershipChange={setSelectedMembershipId}
            selectedRoleId={selectedRoleId}
            onRoleChange={setSelectedRoleId}
            maxEvents={maxEvents}
            selectedEvents={selectedEvents}
            perEventRoleIds={perEventRoleIds}
            onPerEventRoleChange={handlePerEventRoleChange}
            sharedPartner={sharedPartner}
            partnerChoice={partnerChoice}
            onPartnerChoiceChange={handlePartnerChoiceChange}
            partnerEmail={partnerEmail}
            onPartnerEmailChange={setPartnerEmail}
            perEventPartnerEmails={perEventPartnerEmails}
            onPerEventPartnerEmailChange={handlePerEventPartnerEmailChange}
            onPerEventErrorsChange={setPerEventErrors}
            onContinue={() => setStep(
              hasAccommodationStep(festival) ? 'accommodation' : hasItemsStep(festival) ? 'items' : 'recap',
            )}
          />

          {/* Event selection counter */}
          {showCounter && maxEvents !== null && (
            <div className="flex items-center gap-3 px-4 py-3 border rounded-lg bg-white">
              <span className="text-sm text-gray-600">{t('festival.schedule.eventsSelected')}</span>
              <span className="font-semibold text-[#2b2b2b]">
                {selectedEventIds.size} / {maxEvents}
              </span>
              <div className="flex-1 h-1.5 bg-gray-100 rounded-full overflow-hidden">
                <div
                  className="h-full bg-[#e67e22] rounded-full transition-all"
                  style={{ width: `${Math.min((selectedEventIds.size / maxEvents) * 100, 100)}%` }}
                />
              </div>
              {remaining === 0 && (
                <span className="text-xs text-amber-600 font-medium">{t('festival.schedule.maxReached')}</span>
              )}
            </div>
          )}

          {/* Days accordion */}
          {days.length === 0 ? (
            <p className="text-center text-gray-400 py-12">{t('festival.schedule.noSchedule')}</p>
          ) : (
            <div className="space-y-3">
              {days.map(day => {
                const dayEvents = childEvents.filter(e => e.start_date.slice(0, 10) === day.date);
                const daySelected = dayEvents.filter(e => selectedEventIds.has(e.id)).length;
                const isOpen = openDays.has(day.id);
                return (
                  <div key={day.id} className="border rounded-lg overflow-hidden">
                    <button
                      className="w-full flex items-center justify-between px-4 py-3 bg-gray-50 hover:bg-gray-100 transition-colors text-left"
                      onClick={() => toggleDay(day.id)}
                    >
                      <div className="flex items-center gap-3">
                        <span className="font-semibold text-[#2b2b2b]">
                          {formatDate(day.date, { weekday: 'long', day: 'numeric', month: 'long' }, locale)}
                        </span>
                        <span className="text-sm text-gray-400">
                          {dayEvents.length} {dayEvents.length === 1 ? t('festival.schedule.event') : t('festival.schedule.events')}
                        </span>
                        {daySelected > 0 && (
                          <span className="text-xs font-medium text-[#e67e22]">
                            {daySelected} {t('festival.schedule.selected')}
                          </span>
                        )}
                      </div>
                      {isOpen
                        ? <ChevronUp className="size-4 text-gray-400 flex-shrink-0" />
                        : <ChevronDown className="size-4 text-gray-400 flex-shrink-0" />}
                    </button>
                    {isOpen && (
                      <div className="p-4">
                        <DayScheduleGrid
                          day={day}
                          dayEvents={dayEvents}
                          selectedEventIds={selectedEventIds}
                          fixedEventIds={lockedEventIds}
                          blockedEventIds={blockedEventIds}
                          canSelectMore={canSelectMore}
                          onToggleEvent={toggleEvent}
                          availability={availability}
                        />
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <PartnerSelectionSection
            festival={festival}
            accessToken={accessToken}
            selectedEvents={selectedEvents}
            perEventRoleIds={perEventRoleIds}
            onPerEventRoleChange={handlePerEventRoleChange}
            partnerChoice={partnerChoice}
            onPartnerChoiceChange={handlePartnerChoiceChange}
            partnerEmail={partnerEmail}
            onPartnerEmailChange={setPartnerEmail}
            sharedPartner={sharedPartner}
            isFlexible={selectedRoleId === FLEXIBLE_ROLE}
            perEventPartnerEmails={perEventPartnerEmails}
            onPerEventPartnerEmailChange={handlePerEventPartnerEmailChange}
            perEventErrors={perEventErrors}
          />

          {/* Same "continue" as the Registration panel above, repeated here
              so picking classes further down the schedule doesn't force a
              scroll back to the top just to move on. */}
          {!festival.already_booked && (
            <div className="flex justify-end">
              <Button
                onClick={() => registrationPanelRef.current?.continue()}
                className="bg-[#2b2b2b] hover:bg-[#e67e22] text-white"
              >
                {hasAccommodationStep(festival) || hasItemsStep(festival)
                  ? t('festival.extras.continue')
                  : t('festival.registration.recap')}
              </Button>
            </div>
          )}
        </>
      )}

      {(step === 'accommodation' || step === 'items' || step === 'recap') && (
        <Suspense fallback={<Loader2 className="size-5 animate-spin text-gray-400" />}>
          <FestivalExtraSteps
            step={step}
            festival={festival}
            accessToken={accessToken}
            selectedEvents={recapEvents}
            fixedEventIds={fixedEventIds}
            flexibleRoleId={FLEXIBLE_ROLE}
            selectedRoleId={selectedRoleId}
            perEventRoleIds={perEventRoleIds}
            sharedPartner={sharedPartner}
            partnerEmail={partnerEmail}
            perEventPartnerEmails={perEventPartnerEmails}
            registerStatus={registerStatus}
            locale={locale}
            t={t}
            accommodationAssignment={festival.accommodation_assignment}
            selectedAccommodationExtraItemId={selectedAccommodationExtraItemId}
            onSelectAccommodationExtraItem={id => {
              setSelectedAccommodationExtraItemId(id);
              setAccommodationRoomType('');
              setRoommateEmails([]);
            }}
            accommodationRoomType={accommodationRoomType}
            onSelectAccommodationRoomType={roomType => {
              setAccommodationRoomType(roomType);
              setRoommateEmails([]);
            }}
            roommateEmails={roommateEmails}
            onRoommateEmailChange={(index, value) => {
              setRoommateEmails(prev => {
                const next = [...prev];
                next[index] = value;
                return next;
              });
            }}
            declineAccommodation={declineAccommodation}
            onToggleDeclineAccommodation={value => {
              setDeclineAccommodation(value);
              if (value) {
                setSelectedAccommodationExtraItemId('');
                setAccommodationRoomType('');
                setRoommateEmails([]);
              }
            }}
            selectedTshirtExtraItemId={selectedTshirtExtraItemId}
            onSelectTshirtExtraItem={setSelectedTshirtExtraItemId}
            accommodationCommunications={accommodationCommunications}
            tshirtCommunications={tshirtCommunications}
            communicationChecks={extraItemConsentChecks}
            onToggleCommunicationCheck={handleToggleCommunicationCheck}
            onBackToSchedule={() => setStep('schedule')}
            onContinueToItems={() => setStep(hasItemsStep(festival) ? 'items' : 'recap')}
            onBackFromItems={() => setStep(hasAccommodationStep(festival) ? 'accommodation' : 'schedule')}
            onContinueToRecap={() => setStep('recap')}
            onBackFromRecap={() => setStep(
              hasItemsStep(festival) ? 'items' : hasAccommodationStep(festival) ? 'accommodation' : 'schedule',
            )}
            onConfirm={handleRegisterClick}
          />
        </Suspense>
      )}

      <CommunicationConsentDialog
        open={consentOpen}
        onOpenChange={setConsentOpen}
        communications={consentCommunications}
        language={language}
        confirming={registerStatus === 'loading'}
        t={t}
        onConfirm={() => {
          setConsentOpen(false);
          handleRegister([...extraItemConsentIds, ...consentCommunications.map(c => c.id)]);
        }}
      />

      <RegistrationResultDialog
        open={!!registrationResult}
        status={registrationResult?.status ?? null}
        festivalName={festival.name}
        onPayLater={handlePayLater}
        onPayNow={handlePayNow}
        t={t}
      />

      {/* Shown regardless of the current step — a partner-conflict
          failure navigates the student back to 'schedule' (see
          handleRegister), where the recap step's own inline error list
          would no longer be visible. */}
      <AlertDialog open={registerErrors.length > 0} onOpenChange={open => !open && setRegisterErrors([])}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <AlertCircle className="size-5 text-red-600" />
              {t('festival.registration.errorTitle')}
            </AlertDialogTitle>
            <AlertDialogDescription asChild>
              <ul className="text-sm text-red-600 list-disc pl-5 space-y-1 text-left">
                {registerErrors.map((message, idx) => <li key={idx}>{message}</li>)}
              </ul>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogAction onClick={() => setRegisterErrors([])}>OK</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
