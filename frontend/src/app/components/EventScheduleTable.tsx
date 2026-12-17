import { Fragment, useMemo, useState } from 'react';
import { CheckCircle2, Info, Loader2, MapPin } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useLanguage } from '../contexts/LanguageContext';
import { useFestivalDays } from '../hooks/useFestivalDays';
import { useUserBookings } from '../hooks/useUserBookings';
import type { EventSimple } from '../hooks/useEvents';
import type { FestivalDay, FestivalRoom } from '../hooks/useFestivalDays';
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from './ui/accordion';

function formatDate(dateStr: string, opts: Intl.DateTimeFormatOptions, locale = 'en-GB') {
  const [y, m, d] = dateStr.slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(locale, opts);
}

export function formatLocation(location: FestivalRoom['room']['location']) {
  return `${location.name}, ${location.address}, ${location.city.name}, ${location.city.country}`;
}

function mapUrl(location: FestivalRoom['room']['location']) {
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(formatLocation(location))}`;
}

// Opens the room's address in a new tab. Kept as its own component since it's
// used both in a plain div (desktop header) and nested inside an
// AccordionTrigger button (mobile) — stopPropagation keeps the click from
// also toggling the accordion.
export function MapLink({ location, className }: { location: FestivalRoom['room']['location']; className?: string }) {
  return (
    <a
      href={mapUrl(location)}
      target="_blank"
      rel="noopener noreferrer"
      onClick={e => e.stopPropagation()}
      className={className ?? 'text-white/80 hover:text-white'}
      aria-label="Open in maps"
    >
      <MapPin className="size-3.5" />
    </a>
  );
}

function ClassCard({ cls, purchased, dimmed }: { cls: EventSimple; purchased: boolean; dimmed: boolean }) {
  const { t, language } = useLanguage();
  const it = language === 'it';
  // Same hover-on-desktop (tooltip) / tap-to-expand-on-mobile (Info button)
  // pattern as ScheduleClassCard in FestivalSchedulePage.tsx — this is the
  // read-only schedule shown on the festival's public event-detail page.
  const description = (it ? cls.info_it : cls.info_en) || cls.info || '';
  const [expanded, setExpanded] = useState(false);
  const tooltip = [
    cls.name,
    `${cls.start_date.slice(11, 16)}–${cls.end_date.slice(11, 16)}`,
    cls.styles.length > 0 ? cls.styles.map(s => s.name).join(', ') : null,
    cls.level?.name,
    cls.artists.length > 0 ? cls.artists.map(a => a.full_name).join(', ') : null,
    description || null,
  ].filter(Boolean).join('\n');

  return (
    <div
      title={tooltip}
      className="relative rounded-lg p-2 text-black shadow-sm h-full"
      style={{ backgroundColor: cls.color ?? '#e67e22', opacity: dimmed ? 0.35 : 1 }}
    >
      {description && (
        <button
          type="button"
          onClick={e => { e.stopPropagation(); setExpanded(v => !v); }}
          className={`md:hidden absolute top-1.5 right-1.5 drop-shadow ${expanded ? 'text-white' : 'text-white/80 hover:text-white'}`}
          aria-label={expanded ? t('festival.schedule.hideDetails') : t('festival.schedule.showDetails')}
        >
          <Info className="size-4" />
        </button>
      )}
      <div className="text-sm font-medium flex items-center gap-1 leading-tight pr-4">
        {purchased && <CheckCircle2 className="size-3.5 flex-shrink-0" />}
        <span className="truncate">{cls.name}</span>
      </div>
      <div className="text-xs opacity-90 mt-0.5">
        {cls.start_date.slice(11, 16)}–{cls.end_date.slice(11, 16)}
        {cls.styles.length > 0 && ` · ${cls.styles.map(s => s.name).join(', ')}`}
        {cls.level && ` · ${cls.level.name}`}
      </div>
      {cls.artists.length > 0 && (
        <div className="text-xs opacity-80 truncate">{cls.artists.map(a => a.full_name).join(', ')}</div>
      )}
      {description && expanded && (
        <div className="md:hidden text-xs opacity-90 mt-1.5 pt-1.5 border-t border-white/25 whitespace-pre-line">
          {description}
        </div>
      )}
    </div>
  );
}

// Read-only schedule for a multi-event (festival): same day → room structure
// as FestivalGrid/FestivalSchedulePage (via useFestivalDays). Desktop shows a
// day/room/time grid; below md it switches to a day → room accordion, each
// room listing its classes as a stacked list, since a wide grid doesn't fit
// a phone screen. Visible to anonymous visitors too — festival-days is a
// public endpoint; only the "purchased" highlight depends on being logged in.
export function EventScheduleTable({
  festival,
  childEvents,
  language,
}: {
  festival: { id: number; already_booked: boolean };
  childEvents: EventSimple[];
  language: string;
}) {
  const { accessToken } = useAuth();
  const it = language === 'it';
  const locale = it ? 'it-IT' : 'en-GB';

  const { days, loading: loadingDays } = useFestivalDays(accessToken, festival.id);
  const { userBookings, loading: loadingBookings } = useUserBookings(accessToken);

  const purchasedIds = useMemo(
    () => new Set(userBookings.map(b => b.event.id)),
    [userBookings],
  );

  const dayBlocks = useMemo(() => {
    return days
      .map(day => {
        const dayEvents = childEvents.filter(e => e.start_date.slice(0, 10) === day.date);
        if (dayEvents.length === 0 || day.rooms.length === 0) return null;
        const times = [...new Set(dayEvents.map(e => e.start_date.slice(11, 16)))].sort();
        return { day, dayEvents, times };
      })
      .filter((b): b is { day: FestivalDay; dayEvents: EventSimple[]; times: string[] } => b !== null);
  }, [days, childEvents]);

  if (loadingDays || loadingBookings) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="size-5 animate-spin text-[#e67e22]" />
      </div>
    );
  }

  if (dayBlocks.length === 0) return null;

  // Only dim non-purchased classes once the user has actually booked into
  // this festival — otherwise (anonymous visitor, or logged-in but hasn't
  // booked yet) every class shows in its full color instead of looking
  // washed out.
  const dimUnpurchased = festival.already_booked;

  return (
    <div>
      {/* Desktop / tablet: full day → room → time grid */}
      <div className="hidden md:block space-y-8">
        {dayBlocks.map(({ day, dayEvents, times }) => (
          <div key={day.id}>
            <h3 className="font-semibold text-[#2b2b2b] mb-2">
              {formatDate(day.date, { weekday: 'long', day: 'numeric', month: 'long' }, locale)}
            </h3>
            <div className="overflow-x-auto">
              <div
                className="grid gap-2"
                style={{ gridTemplateColumns: `72px repeat(${day.rooms.length}, minmax(150px, 1fr))` }}
              >
                <div />
                {day.rooms.map(fr => (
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
                    {day.rooms.map(fr => {
                      const cls = dayEvents.find(
                        e => e.room.id === fr.room.id && e.start_date.slice(11, 16) === time
                      );
                      const purchased = cls ? purchasedIds.has(cls.id) : false;
                      return (
                        <div key={`${time}-${fr.id}`}>
                          {cls && <ClassCard cls={cls} purchased={purchased} dimmed={dimUnpurchased && !purchased} />}
                        </div>
                      );
                    })}
                  </Fragment>
                ))}
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Mobile: day → room accordion, classes listed chronologically per room */}
      <Accordion type="multiple" defaultValue={dayBlocks.map(({ day }) => `day-${day.id}`)} className="md:hidden">
        {dayBlocks.map(({ day, dayEvents }) => {
          const roomsWithEvents = day.rooms
            .map(fr => ({
              room: fr,
              events: dayEvents
                .filter(e => e.room.id === fr.room.id)
                .sort((a, b) => a.start_date.localeCompare(b.start_date)),
            }))
            .filter(r => r.events.length > 0);

          return (
            <AccordionItem key={day.id} value={`day-${day.id}`}>
              <AccordionTrigger className="text-[#2b2b2b]">
                {formatDate(day.date, { weekday: 'long', day: 'numeric', month: 'long' }, locale)}
              </AccordionTrigger>
              <AccordionContent>
                <Accordion type="multiple" defaultValue={roomsWithEvents.map(r => `room-${r.room.id}`)}>
                  {roomsWithEvents.map(({ room, events }) => (
                    <AccordionItem key={room.id} value={`room-${room.id}`}>
                      <AccordionTrigger className="text-sm text-gray-700">
                        <span>
                          <span className="flex items-center gap-1">
                            {room.room.name}
                            <MapLink location={room.room.location} className="text-gray-400 hover:text-[#e67e22]" />
                          </span>
                          <span className="block text-xs text-gray-500 font-normal">
                            {formatLocation(room.room.location)}
                          </span>
                        </span>
                      </AccordionTrigger>
                      <AccordionContent>
                        <div className="space-y-2">
                          {events.map(cls => {
                            const purchased = purchasedIds.has(cls.id);
                            return (
                              <ClassCard key={cls.id} cls={cls} purchased={purchased} dimmed={dimUnpurchased && !purchased} />
                            );
                          })}
                        </div>
                      </AccordionContent>
                    </AccordionItem>
                  ))}
                </Accordion>
              </AccordionContent>
            </AccordionItem>
          );
        })}
      </Accordion>
    </div>
  );
}
