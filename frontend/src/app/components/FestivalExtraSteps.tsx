import { AlertCircle, ArrowLeft, Loader2 } from 'lucide-react';
import { Button } from './ui/button';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import {
  AlertDialog, AlertDialogAction, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from './ui/alert-dialog';
import { ConsentCommunicationItem } from './ConsentCommunicationItem';
import AlloggioStep from './AlloggioStep';
import { useAuth } from '../contexts/AuthContext';
import { authFetch } from '../../lib/api';
import { useState } from 'react';
import type { AccommodationRoomType, EventDetail, EventSimple } from '../hooks/useEvents';
import type { Communication } from '../hooks/useCommunications';

// AlloggioStep speaks its own small, Italian-only vocabulary for gender and
// room type (see alloggio-react/README.md) that doesn't match the backend's
// values — these two maps are the only place that translates between them.
type BackendGender = 'male' | 'female' | 'other' | 'prefer_not_to_say';
type AlloggioGender = 'donna' | 'uomo' | 'altro' | 'nd';

const GENDER_TO_ALLOGGIO: Record<BackendGender, AlloggioGender> = {
  male: 'uomo', female: 'donna', other: 'altro', prefer_not_to_say: 'nd',
};
const ALLOGGIO_TO_GENDER: Record<AlloggioGender, BackendGender> = {
  uomo: 'male', donna: 'female', altro: 'other', nd: 'prefer_not_to_say',
};
// AlloggioStep's "single" room type has no backend equivalent — a
// single-occupancy room is placed without regard to type (see
// FestivalSchedulePage.handleRegister's effectiveRoomType), so it's left
// unmapped here on purpose.
const ROOM_TYPE_TO_BACKEND: Partial<Record<string, AccommodationRoomType>> = {
  women: 'females', men: 'all males', mixed: 'mixed', friends: 'friends',
};
// Mirrors AlloggioStep's own format check (it validates emails the same
// way) — used here to gate the step's "Continue" button, since the room
// pick and roommate emails now arrive live via onChange rather than a
// single confirmed payload.
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Split out of FestivalSchedulePage and lazy-loaded from there: these
// three steps (accommodation, items, recap) are only needed after the
// student has already finished picking classes, so there's no reason to
// ship them in the main bundle up front.

function formatDate(dateStr: string, opts: Intl.DateTimeFormatOptions, locale = 'en-GB') {
  const [y, m, d] = dateStr.slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(locale, opts);
}

export default function FestivalExtraSteps({
  step,
  festival,
  selectedEvents,
  fixedEventIds,
  flexibleRoleId,
  selectedRoleId,
  perEventRoleIds,
  sharedPartner,
  partnerEmail,
  perEventPartnerEmails,
  registerStatus,
  locale,
  t,
  accommodationAssignment,
  selectedAccommodationExtraItemId,
  onSelectAccommodationExtraItem,
  accommodationRoomType,
  onSelectAccommodationRoomType,
  roommateEmails,
  onRoommateEmailChange,
  declineAccommodation,
  onToggleDeclineAccommodation,
  selectedTshirtExtraItemId,
  onSelectTshirtExtraItem,
  accommodationCommunications,
  tshirtCommunications,
  communicationChecks,
  onToggleCommunicationCheck,
  accessToken,
  onBackToSchedule,
  onContinueToItems,
  onBackFromItems,
  onContinueToRecap,
  onBackFromRecap,
  onConfirm,
}: {
  step: 'accommodation' | 'items' | 'recap';
  festival: EventDetail;
  selectedEvents: EventSimple[];
  fixedEventIds: Set<number>;
  flexibleRoleId: string;
  selectedRoleId: string;
  perEventRoleIds: Record<number, string>;
  sharedPartner: boolean;
  partnerEmail: string;
  perEventPartnerEmails: Record<number, string>;
  registerStatus: 'idle' | 'loading' | 'success' | 'error';
  locale: string;
  t: (key: string) => string;
  accommodationAssignment: EventDetail['accommodation_assignment'];
  selectedAccommodationExtraItemId: number | '';
  onSelectAccommodationExtraItem: (id: number | '') => void;
  accommodationRoomType: AccommodationRoomType | '';
  onSelectAccommodationRoomType: (roomType: AccommodationRoomType | '') => void;
  roommateEmails: string[];
  onRoommateEmailChange: (index: number, value: string) => void;
  // Explicit "I don't want a room" opt-out — clears and locks the select
  // (and, since nothing stays selected, the consents under it) rather than
  // just leaving the dropdown on its blank option, so declining is a
  // deliberate action rather than an easily-missed non-choice.
  declineAccommodation: boolean;
  onToggleDeclineAccommodation: (value: boolean) => void;
  selectedTshirtExtraItemId: number | '';
  onSelectTshirtExtraItem: (id: number | '') => void;
  // Consents tied to the currently selected accommodation/t-shirt extra
  // item — shown inline right under that item's own section, not in a
  // separate popup (event/plan-level consents still use the popup, via
  // CommunicationConsentDialog).
  accommodationCommunications: Communication[];
  tshirtCommunications: Communication[];
  communicationChecks: Record<number, boolean>;
  onToggleCommunicationCheck: (id: number, checked: boolean) => void;
  accessToken: string | null;
  onBackToSchedule: () => void;
  onContinueToItems: () => void;
  onBackFromItems: () => void;
  onContinueToRecap: () => void;
  onBackFromRecap: () => void;
  onConfirm: () => void;
}) {
  const { user, updateUser } = useAuth();
  const [dialogErrors, setDialogErrors] = useState<string[]>([]);
  // Only turned on once the student tries to continue with an incomplete
  // "friends" roommate list — AlloggioStep then starts showing its own
  // inline per-field errors instead of waiting for a submit click it no
  // longer has.
  const [showAlloggioValidation, setShowAlloggioValidation] = useState(false);
  // Disables Continue while the roommate emails' live eligibility check
  // (active account, not already in a room for this event) is in flight —
  // see handleContinueClick below.
  const [checkingRoommates, setCheckingRoommates] = useState(false);

  // Computed up here, not just inside the 'accommodation'/'items'
  // branches, so the recap step can show what was picked without
  // recomputing it differently.
  const accommodationOptions = festival.available_extra_items.filter(i => i.accommodation_type !== null);
  const selectedAccommodation = accommodationOptions.find(i => i.id === selectedAccommodationExtraItemId);
  const tshirtOptions = festival.available_extra_items.filter(i => i.tshirt_type !== null);
  const selectedTshirt = tshirtOptions.find(i => i.id === selectedTshirtExtraItemId);
  const tshirtDescription = selectedTshirt
    ? (locale.startsWith('it') ? selectedTshirt.description_en_it : selectedTshirt.description_en)
      || selectedTshirt.description || ''
    : '';
  // ConsentCommunicationItem expects a plain 'it'/'en' language code, not
  // locale's 'it-IT'/'en-GB' shape.
  const language = locale.startsWith('it') ? 'it' : 'en';
  const roomTypeLabels: Record<AccommodationRoomType, string> = {
    females: t('festival.extras.roomTypeFemale'),
    'all males': t('festival.extras.roomTypeMale'),
    mixed: t('festival.extras.roomTypeMixed'),
    friends: t('festival.extras.roomTypeFriends'),
  };

  if (step === 'accommodation') {
    // A single room has no one to share it with, so the room-type choice
    // (and roommates) only makes sense once occupants_per_room > 1.
    const showRoomType = !!selectedAccommodation && selectedAccommodation.accommodation_type!.occupants_per_room > 1;
    // roommateEmails arrives live from AlloggioStep (see onChange below) as
    // the student types, so unlike the other checks here this can actually
    // be incomplete or malformed when Continue is clicked — the format
    // check mirrors AlloggioStep's own; the real existence check happens
    // server-side at submission (AccommodationSelectionSerializer).
    const roommateEmailsValid = accommodationRoomType !== 'friends'
      || (roommateEmails.length > 0 && roommateEmails.every(e => EMAIL_RE.test(e.trim())));
    // When there's accommodation to pick from, leaving it blank is no
    // longer a silent "no room" — the student must either tick "I don't
    // want a room" or actually select one before moving on.
    const accommodationChoiceMade = accommodationOptions.length === 0
      || !!accommodationAssignment
      || declineAccommodation
      || !!selectedAccommodationExtraItemId;
    // A room with more than one bed needs a room type before the booking
    // API can place it anywhere — without this, "select a room but skip
    // the type" would otherwise sail through to the POST and fail there.
    const roomTypeChoiceMade = !showRoomType || !!accommodationRoomType;
    // Only the accommodation step's own consents — t-shirt consents are
    // gated by the 'items' step below instead.
    const accommodationConsentsSatisfied = accommodationCommunications.every(c => communicationChecks[c.id]);

    // AlloggioStep's own "a friend already booked a room for you" variant
    // expects a single inviter name plus the room's name/price — the
    // backend only tracks a roommates list (anyone already seated
    // alongside the student), so the first one stands in as "the inviter".
    const alloggioInvitation = accommodationAssignment
      ? {
          inviterName: accommodationAssignment.roommates[0]
            ? `${accommodationAssignment.roommates[0].first_name} ${accommodationAssignment.roommates[0].last_name}`.trim()
            : (language === 'it' ? 'Un compagno di stanza' : 'A roommate'),
          room: {
            name: selectedAccommodation?.name ?? '',
            price: selectedAccommodation ? Number(selectedAccommodation.value) : 0,
          },
        }
      : null;

    // AlloggioStep persists gender itself by calling this straight from its
    // popup — same endpoint/behavior as the gender prompt it replaces.
    const saveGender = (g: AlloggioGender) => {
      const backendGender = ALLOGGIO_TO_GENDER[g];
      updateUser({ gender: backendGender });
      if (accessToken) {
        authFetch('/api/auth/me/', accessToken, {
          method: 'PUT',
          body: JSON.stringify({ gender: backendGender }),
        }).catch(() => {});
      }
    };

    // Only ever called by AlloggioStep's InvitedView now (the "someone
    // already booked you a room" case) — the book:true/false cases below
    // instead arrive continuously through onChange, not a final confirm.
    const handleAlloggioInviteConfirm = (payload: { acceptInvitation: true; gender: AlloggioGender }) => {
      saveGender(payload.gender);
    };

    // Called on every choice inside AlloggioStep, not just a final one —
    // there's no "Conferma" button left inside it (it was confusing next
    // to this step's own Continue below), so this keeps the lifted state
    // (and, downstream, the fetched consents and recap view) in sync with
    // whatever's currently selected in there, live.
    const handleAlloggioChange = (state: {
      book: 'yes' | 'no' | null;
      roomId: number | string | null;
      roomType: string | null;
      roommateEmails: string[];
    }) => {
      if (state.book === null) return;
      if (state.book === 'no') {
        onToggleDeclineAccommodation(true);
        return;
      }
      onToggleDeclineAccommodation(false);
      onSelectAccommodationExtraItem(state.roomId == null ? '' : Number(state.roomId));
      onSelectAccommodationRoomType(state.roomType ? (ROOM_TYPE_TO_BACKEND[state.roomType] ?? '') : '');
      state.roommateEmails.forEach((email, i) => onRoommateEmailChange(i, email));
    };

    // The button is never disabled on a missing/malformed field — every
    // such requirement is instead listed in a popup on click, same as the
    // schedule step's own continue button. The roommate eligibility check
    // below is the one exception: it needs a round-trip, so the button is
    // disabled (see checkingRoommates) only for that brief window.
    const handleContinueClick = async () => {
      const errors: string[] = [];
      if (!accommodationChoiceMade) errors.push(t('festival.extras.accommodationChoiceRequired'));
      if (!roomTypeChoiceMade) errors.push(t('festival.extras.roomTypeChoiceRequired'));
      if (!roommateEmailsValid) {
        errors.push(t('festival.extras.roommateEmailRequired'));
        setShowAlloggioValidation(true);
      }
      if (!accommodationConsentsSatisfied) {
        errors.push(language === 'it'
          ? 'Devi accettare tutte le comunicazioni richieste.'
          : 'You must accept all the required communications.');
      }
      // Caught here first, before the live round-trip below — same direct
      // comparison as the class-partner self-check (FestivalSchedulePage's
      // handleContinue), rather than relying only on the backend's own
      // self-exclusion inside the check-email lookup (which would just
      // report "not eligible" with no indication it's actually self).
      const selfEmail = user?.email?.trim().toLowerCase();
      const selfRoommateEmails = selfEmail
        ? roommateEmails.filter(Boolean).filter(e => e.trim().toLowerCase() === selfEmail)
        : [];
      if (selfRoommateEmails.length > 0) {
        errors.push(t('festival.extras.roommateEmailSelf'));
        setShowAlloggioValidation(true);
      }
      // Re-check each remaining roommate email live — an active account,
      // not already seated in an AccommodationRoom for this event (same
      // endpoint PartnerEmailInput uses elsewhere, with check=room). Lost
      // when AlloggioStep replaced the old live-checked roommate input with
      // plain <input>s; the backend still enforces this at submission
      // (AccommodationSelectionSerializer), but only here does the student
      // see it before actually submitting.
      // Skipped entirely when accommodationAssignment is set: that means
      // the student is the INVITED party (someone else already booked
      // them a room) — roommateEmails here just holds the inviter's email,
      // pre-filled for display (see FestivalSchedulePage's accommodation_
      // assignment handling), not a new roommate being named. Re-checking
      // it would always fail, since the inviter legitimately already has
      // a room — the backend's own create() already special-cases this
      // exact case (already_seated/existing_room) and just joins the
      // existing room, so the frontend must not block it first.
      if (roommateEmailsValid && accommodationRoomType === 'friends' && accessToken && !accommodationAssignment) {
        setCheckingRoommates(true);
        try {
          const checks = await Promise.all(
            roommateEmails.filter(Boolean).filter(e => !selfRoommateEmails.includes(e)).map(async email => {
              const params = new URLSearchParams({
                email: email.trim(), event_id: String(festival.id), check: 'room',
              });
              try {
                const res = await authFetch(`/api/auth/check-email/?${params}`, accessToken);
                if (res.ok) return { email, eligible: true, reason: undefined };
                const data = await res.json().catch(() => ({}));
                return { email, eligible: false, reason: data?.reason as string | undefined };
              } catch {
                return { email, eligible: false, reason: undefined };
              }
            }),
          );
          const ineligible = checks.filter(c => !c.eligible);
          if (ineligible.length > 0) {
            errors.push(...ineligible.map(c => `${c.email} ${
              c.reason === 'already_booked'
                ? t('festival.extras.roommateEmailAlreadyBooked')
                : t('festival.extras.roommateEmailNotEligible')
            }`));
            setShowAlloggioValidation(true);
          }
        } finally {
          setCheckingRoommates(false);
        }
      }
      if (errors.length > 0) {
        setDialogErrors(errors);
        return;
      }
      onContinueToItems();
    };

    return (
      <>
      <div className="max-w-2xl mx-auto space-y-4">
        <AlloggioStep
          rooms={accommodationOptions.map(item => ({
            id: item.id,
            name: item.name,
            description: [
              item.accommodation_type!.location.name,
              (locale.startsWith('it') ? item.description_en_it : item.description_en) || item.description,
            ].filter(Boolean).join(' · '),
            capacity: item.accommodation_type!.occupants_per_room,
            price: Number(item.value),
          }))}
          gender={user?.gender ? GENDER_TO_ALLOGGIO[user.gender as BackendGender] : null}
          onGenderChange={saveGender}
          invitation={alloggioInvitation}
          supportPhone="+39 335 141 4892"
          t={t}
          showValidation={showAlloggioValidation}
          onChange={handleAlloggioChange}
          onConfirm={handleAlloggioInviteConfirm}
        />
        {accommodationCommunications.length > 0 && (
          <div className="max-w-2xl mx-auto space-y-2">
            {accommodationCommunications.map(c => (
              <ConsentCommunicationItem
                key={c.id}
                communication={c}
                language={language}
                checked={!!communicationChecks[c.id]}
                onCheckedChange={checked => onToggleCommunicationCheck(c.id, checked)}
              />
            ))}
          </div>
        )}
        {!accommodationChoiceMade && (
          <p className="max-w-2xl mx-auto text-xs text-red-600">{t('festival.extras.accommodationChoiceRequired')}</p>
        )}

        <div className="max-w-2xl mx-auto flex justify-between">
          <Button variant="outline" onClick={onBackToSchedule}>
            <ArrowLeft className="size-4 mr-1" /> {t('festival.schedule.back')}
          </Button>
          <Button
            className="bg-[#2b2b2b] hover:bg-[#e67e22] text-white"
            onClick={handleContinueClick}
            disabled={checkingRoommates}
          >
            {checkingRoommates && <Loader2 className="size-4 mr-1 animate-spin" />}
            {t('festival.extras.continue')}
          </Button>
        </div>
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
  }

  if (step === 'items') {
    const itemsConsentsSatisfied = tshirtCommunications.every(c => communicationChecks[c.id]);

    const handleContinueClick = () => {
      const errors: string[] = [];
      if (!itemsConsentsSatisfied) {
        errors.push(language === 'it'
          ? 'Devi accettare tutte le comunicazioni richieste.'
          : 'You must accept all the required communications.');
      }
      if (errors.length > 0) {
        setDialogErrors(errors);
        return;
      }
      onContinueToRecap();
    };

    return (
      <>
      <div className="max-w-2xl mx-auto space-y-6">
        <h2 className="text-sm font-semibold text-[#2b2b2b] uppercase tracking-wide">
          {t('festival.extras.title')}
        </h2>

        {festival.required_acsi_extra_item && (
          // Billed automatically on registration (no choice, or an
          // expiring one) — shown so the student isn't surprised by it
          // later: see required_acsi_extra_item on the backend.
          <Card>
            <CardHeader>
              <CardTitle>{t('festival.extras.acsiRequired')}</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-sm font-medium text-[#2b2b2b]">
                {festival.required_acsi_extra_item.name} (€{festival.required_acsi_extra_item.value})
              </p>
            </CardContent>
          </Card>
        )}

        {tshirtOptions.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>{t('festival.extras.tshirt')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5">
            <select
              className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-xs"
              value={selectedTshirtExtraItemId}
              onChange={e => onSelectTshirtExtraItem(e.target.value ? Number(e.target.value) : '')}
            >
              <option value="">{t('festival.extras.selectTshirt')}</option>
              {tshirtOptions.map(item => (
                <option key={item.id} value={item.id}>
                  {item.name} — {item.tshirt_type!.size}/{item.tshirt_type!.color} (€{item.value})
                </option>
              ))}
            </select>
            {tshirtDescription && (
              <p className="text-sm text-gray-500 whitespace-pre-line">{tshirtDescription}</p>
            )}

        {tshirtCommunications.length > 0 && (
          <div className="space-y-2">
            {tshirtCommunications.map(c => (
              <ConsentCommunicationItem
                key={c.id}
                communication={c}
                language={language}
                checked={!!communicationChecks[c.id]}
                onCheckedChange={checked => onToggleCommunicationCheck(c.id, checked)}
              />
            ))}
          </div>
        )}
          </CardContent>
        </Card>
        )}

        <div className="flex justify-between">
          <Button variant="outline" onClick={onBackFromItems}>
            <ArrowLeft className="size-4 mr-1" /> {t('festival.schedule.back')}
          </Button>
          <Button
            className="bg-[#2b2b2b] hover:bg-[#e67e22] text-white"
            onClick={handleContinueClick}
          >
            {t('festival.registration.recap')}
          </Button>
        </div>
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
  }

  const eventHasRoles = (ev: EventSimple) =>
    ev.event_type.partners > 0 && ev.event_type.partner_roles.length > 0;
  const isFlexible = selectedRoleId === flexibleRoleId;

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <h2 className="text-sm font-semibold text-[#2b2b2b] uppercase tracking-wide">
        {t('festival.recap.title')}
      </h2>
      <div className="border rounded-lg divide-y bg-white">
        {selectedEvents.length === 0 ? (
          <p className="text-sm text-gray-400 px-4 py-3">{t('festival.recap.noEvents')}</p>
        ) : selectedEvents.map(ev => {
          const isFixed = fixedEventIds.has(ev.id);
          const roleId = ev.already_booked || isFixed || !eventHasRoles(ev)
            ? ''
            : (isFlexible ? perEventRoleIds[ev.id] : selectedRoleId) ?? '';
          const roleName = roleId
            ? ev.event_type.partner_roles.find(r => String(r.id) === roleId)?.name
            : undefined;
          const partner = ev.already_booked || isFixed
            ? ''
            : (sharedPartner ? partnerEmail : (perEventPartnerEmails[ev.id] ?? ''));
          return (
            <div key={ev.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
              <div>
                <p className="text-sm font-medium text-[#2b2b2b]">{ev.name}</p>
                <p className="text-xs text-gray-500">
                  {formatDate(ev.start_date, { weekday: 'short', day: 'numeric', month: 'short' }, locale)}
                  {' · '}
                  {ev.start_date.slice(11, 16)}
                </p>
              </div>
              <div className="text-xs text-gray-500 text-right">
                {isFixed && <p>{t('festival.recap.included')}</p>}
                {roleName && <p>{roleName}</p>}
                {partner && <p>{partner}</p>}
              </div>
            </div>
          );
        })}
      </div>

      {(selectedAccommodation || selectedTshirt || festival.required_acsi_extra_item) && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-[#2b2b2b] uppercase tracking-wide">
            {t('festival.extras.title')}
          </h3>
          <div className="border rounded-lg divide-y bg-white">
            {festival.required_acsi_extra_item && (
              <div className="px-4 py-2.5 space-y-1">
                <p className="text-xs font-medium text-gray-500 uppercase tracking-wide">
                  {t('festival.extras.acsiRequired')}
                </p>
                <p className="text-sm font-medium text-[#2b2b2b]">
                  {festival.required_acsi_extra_item.name} (€{festival.required_acsi_extra_item.value})
                </p>
              </div>
            )}
            {selectedAccommodation && (
              <div className="px-4 py-2.5 space-y-1">
                <p className="text-xs font-medium text-gray-500 uppercase tracking-wide">
                  {t('festival.extras.accommodation')}
                </p>
                <p className="text-sm font-medium text-[#2b2b2b]">
                  {selectedAccommodation.name} — {selectedAccommodation.accommodation_type!.location.name}
                </p>
                {accommodationRoomType && (
                  <p className="text-xs text-gray-500">{roomTypeLabels[accommodationRoomType]}</p>
                )}
                {roommateEmails.filter(Boolean).length > 0 && (
                  <p className="text-xs text-gray-500">{roommateEmails.filter(Boolean).join(', ')}</p>
                )}
              </div>
            )}
            {selectedTshirt && (
              <div className="px-4 py-2.5 space-y-1">
                <p className="text-xs font-medium text-gray-500 uppercase tracking-wide">
                  {t('festival.extras.tshirt')}
                </p>
                <p className="text-sm font-medium text-[#2b2b2b]">
                  {selectedTshirt.name} — {selectedTshirt.tshirt_type!.size}/{selectedTshirt.tshirt_type!.color}
                </p>
              </div>
            )}
          </div>
        </div>
      )}

      <div className="flex justify-between">
        <Button variant="outline" onClick={onBackFromRecap}>
          <ArrowLeft className="size-4 mr-1" /> {t('festival.schedule.back')}
        </Button>
        <Button
          disabled={registerStatus === 'loading'}
          onClick={onConfirm}
          className="bg-[#2b2b2b] hover:bg-[#e67e22] text-white disabled:opacity-50"
        >
          {registerStatus === 'loading' && <Loader2 className="size-4 animate-spin mr-2" />}
          {t('festival.registration.register')}
        </Button>
      </div>
    </div>
  );
}
