import { useState } from 'react';
import { AlertCircle, ArrowLeft, Loader2 } from 'lucide-react';
import { Button } from './ui/button';
import { Checkbox } from './ui/checkbox';
import { Label } from './ui/label';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import {
  AlertDialog, AlertDialogAction, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from './ui/alert-dialog';
import { ConsentCommunicationItem } from './ConsentCommunicationItem';
import { PartnerEmailInput } from './PartnerEmailInput';
import GenderPromptDialog from './GenderPromptDialog';
import { useAuth } from '../contexts/AuthContext';
import type { AccommodationRoomType, EventDetail, EventSimple } from '../hooks/useEvents';
import type { Communication } from '../hooks/useCommunications';

// Split out of FestivalSchedulePage and lazy-loaded from there: these two
// steps (extras, recap) are only needed after the student has already
// finished picking classes, so there's no reason to ship them in the main
// bundle up front.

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
  roommateIds,
  onRoommateIdResolved,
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
  onContinueToRecap,
  onBackFromRecap,
  onConfirm,
}: {
  step: 'extras' | 'recap';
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
  // Resolved user id per roommate slot (see PartnerEmailInput, checkType
  // "room") — null while unresolved/unchecked, required before continuing.
  roommateIds: (number | null)[];
  onRoommateIdResolved: (index: number, id: number | null) => void;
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
  onContinueToRecap: () => void;
  onBackFromRecap: () => void;
  onConfirm: () => void;
}) {
  const { user, updateUser } = useAuth();
  const [showGenderPrompt, setShowGenderPrompt] = useState(false);
  const [dialogErrors, setDialogErrors] = useState<string[]>([]);
  // Gendered rooms (males-only/females-only) are only offered to a
  // student who actually holds that gender; anyone else (no gender on
  // file yet, or "other"/"prefer not to say") only sees mixed/friends —
  // the unset case is what triggers the gender prompt below instead of
  // opening this select at all.
  const allowedRoomTypes: AccommodationRoomType[] = user?.gender === 'male'
    ? ['all males', 'mixed', 'friends']
    : user?.gender === 'female'
      ? ['females', 'mixed', 'friends']
      : ['mixed', 'friends'];

  // Computed up here, not just inside the 'extras' branch, so the recap
  // step can show what was picked without recomputing it differently.
  const accommodationOptions = festival.available_extra_items.filter(i => i.accommodation_type !== null);
  const selectedAccommodation = accommodationOptions.find(i => i.id === selectedAccommodationExtraItemId);
  // description_en_it is the Italian text (an existing naming quirk on
  // ExtraItem, not introduced here) — description is the fallback when the
  // localized text was left blank.
  const accommodationDescription = selectedAccommodation
    ? (locale.startsWith('it') ? selectedAccommodation.description_en_it : selectedAccommodation.description_en)
      || selectedAccommodation.description || ''
    : '';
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

  if (step === 'extras') {
    // A single room has no one to share it with, so the room-type choice
    // (and roommates) only makes sense once occupants_per_room > 1.
    const showRoomType = !!selectedAccommodation && selectedAccommodation.accommodation_type!.occupants_per_room > 1;
    // One roommate per remaining bed — the student themselves takes one
    // spot in the room, so only occupants_per_room - 1 names are needed.
    // None of this applies when accommodationAssignment is set — that's
    // the locked, read-only "someone else already seated you" display
    // (see below), with no editable roommate inputs to resolve at all.
    const roommateSlots = !accommodationAssignment && accommodationRoomType === 'friends' && selectedAccommodation
      ? Math.max(selectedAccommodation.accommodation_type!.occupants_per_room - 1, 0)
      : 0;
    // Every roommate slot needs to actually resolve to a real, bookable
    // account (PartnerEmailInput, checkType "room" — not just well-formed)
    // before the student can move on — otherwise the booking API only
    // finds out (and reports a generic error) once they've already
    // reached the recap step.
    const roommateEmailsValid = Array.from({ length: roommateSlots }, (_, i) => roommateIds[i] ?? null)
      .every(id => id !== null);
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
    // All of them, both sections — the student can't continue until every
    // consent tied to whatever they've actually picked is checked.
    const extraItemCommunications = [...accommodationCommunications, ...tshirtCommunications];
    const extraItemConsentsSatisfied = extraItemCommunications.every(c => communicationChecks[c.id]);

    // The button is never disabled — every unmet requirement is instead
    // listed in a popup on click, same as the schedule step's own continue
    // button, so the student always sees exactly what's still missing.
    const handleContinueClick = () => {
      const errors: string[] = [];
      if (!accommodationChoiceMade) errors.push(t('festival.extras.accommodationChoiceRequired'));
      if (!roomTypeChoiceMade) errors.push(t('festival.extras.roomTypeChoiceRequired'));
      if (!roommateEmailsValid) errors.push(t('festival.extras.roommateEmailRequired'));
      if (!extraItemConsentsSatisfied) {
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

        {(accommodationOptions.length > 0 || accommodationAssignment) && (
        <Card>
          <CardHeader>
            <CardTitle>{t('festival.extras.accommodationCardTitle')}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
        {accommodationAssignment ? (
          // Someone else already seated this student in a room (the
          // "friends" case) — locked, not editable: see
          // FestivalSchedulePage's pre-fill effect and the backend's
          // accommodation_assignment field for why.
          <div className="space-y-1.5 rounded-md border bg-gray-50 p-3">
            <Label>{t('festival.extras.accommodationLocked')}</Label>
            {selectedAccommodation && (
              <p className="text-sm font-medium text-[#2b2b2b]">
                {selectedAccommodation.name} — {selectedAccommodation.accommodation_type!.location.name}
              </p>
            )}
            {accommodationAssignment.roommates.length > 0 && (
              <p className="text-xs text-gray-500">
                {accommodationAssignment.roommates.map(r => `${r.first_name} ${r.last_name}`).join(', ')}
              </p>
            )}
          </div>
        ) : (
          <>
            {accommodationOptions.length > 0 && (
              <div className="space-y-1.5">
                <label className="flex items-center gap-2 text-sm text-gray-600 cursor-pointer">
                  <Checkbox
                    checked={declineAccommodation}
                    onCheckedChange={value => onToggleDeclineAccommodation(value === true)}
                  />
                  {t('festival.extras.noAccommodation')}
                </label>

                <Label>{t('festival.extras.accommodation')}</Label>
                <select
                  className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-xs disabled:opacity-50"
                  value={selectedAccommodationExtraItemId}
                  disabled={declineAccommodation}
                  onChange={e => onSelectAccommodationExtraItem(e.target.value ? Number(e.target.value) : '')}
                >
                  <option value="">{t('festival.extras.selectAccommodation')}</option>
                  {accommodationOptions.map(item => (
                    <option key={item.id} value={item.id}>
                      {item.name} — {item.accommodation_type!.location.name} (€{item.value})
                    </option>
                  ))}
                </select>
                {accommodationDescription && (
                  <p className="text-sm text-gray-500 whitespace-pre-line">{accommodationDescription}</p>
                )}
                {!accommodationChoiceMade && (
                  <p className="text-xs text-red-600">{t('festival.extras.accommodationChoiceRequired')}</p>
                )}
              </div>
            )}

            {showRoomType && (
              <div className="space-y-1.5">
                <Label>{t('festival.extras.roomType')}</Label>
                <select
                  className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-xs"
                  value={accommodationRoomType}
                  onMouseDown={e => {
                    if (!user?.gender) {
                      e.preventDefault();
                      setShowGenderPrompt(true);
                    }
                  }}
                  onFocus={() => {
                    if (!user?.gender) setShowGenderPrompt(true);
                  }}
                  onChange={e => onSelectAccommodationRoomType(e.target.value as AccommodationRoomType | '')}
                >
                  <option value="">{t('festival.extras.selectRoomType')}</option>
                  {allowedRoomTypes.includes('females') && (
                    <option value="females">{t('festival.extras.roomTypeFemale')}</option>
                  )}
                  {allowedRoomTypes.includes('all males') && (
                    <option value="all males">{t('festival.extras.roomTypeMale')}</option>
                  )}
                  {allowedRoomTypes.includes('mixed') && (
                    <option value="mixed">{t('festival.extras.roomTypeMixed')}</option>
                  )}
                  {allowedRoomTypes.includes('friends') && (
                    <option value="friends">{t('festival.extras.roomTypeFriends')}</option>
                  )}
                </select>
                <GenderPromptDialog
                  open={showGenderPrompt}
                  accessToken={accessToken}
                  t={t}
                  onResolved={gender => {
                    updateUser({ gender });
                    setShowGenderPrompt(false);
                  }}
                />
                {!roomTypeChoiceMade && (
                  <p className="text-xs text-red-600">{t('festival.extras.roomTypeChoiceRequired')}</p>
                )}
              </div>
            )}

            {roommateSlots > 0 && (
              <div className="space-y-2">
                {Array.from({ length: roommateSlots }, (_, index) => (
                  <div key={index} className="space-y-1">
                    <Label className="text-xs text-gray-500 font-normal">
                      {t('festival.extras.roommateEmail')} {index + 1}
                    </Label>
                    <PartnerEmailInput
                      value={roommateEmails[index] ?? ''}
                      onChange={email => onRoommateEmailChange(index, email)}
                      onResolved={id => onRoommateIdResolved(index, id)}
                      accessToken={accessToken}
                      language={language}
                      eventId={festival.id}
                      checkType="room"
                      notFoundMessage={t('festival.extras.roommateNotFound')}
                    />
                  </div>
                ))}
                {!roommateEmailsValid && (
                  <p className="text-xs text-red-600">{t('festival.extras.roommateEmailRequired')}</p>
                )}
              </div>
            )}
          </>
        )}

        {accommodationCommunications.length > 0 && (
          <div className="space-y-2">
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
          <Button variant="outline" onClick={onBackToSchedule}>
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
