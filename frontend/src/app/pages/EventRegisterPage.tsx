import { useCallback, useEffect, useMemo, useState } from 'react';
import { Navigate, useNavigate, useParams, useLocation } from 'react-router';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowLeftRight,
  ChevronDown,
  ChevronUp,
  ClipboardList,
  Link2,
  Loader2,
  Lock,
  Plus,
  UserPlus,
  X,
} from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useLanguage } from '../contexts/LanguageContext';
import { authFetch } from '../../lib/api';
import { Button } from '../components/ui/button';
import { Badge } from '../components/ui/badge';
import { Card, CardContent } from '../components/ui/card';
import { Input } from '../components/ui/input';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '../components/ui/dialog';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../components/ui/table';

interface RegisterMember {
  id: number | null;
  email: string;
  first_name: string | null;
  last_name: string | null;
  status: string | null;
  contribution_id: number | null;
  /** Present only when the grid comes from consolidated Booking records. */
  attended?: boolean;
  /** When the member has an account: their contribution/booking date, used to
   * order the Singles columns oldest-first. Absent for email-only partners. */
  registered_at?: string;
}

interface RegisterRow {
  couple: boolean;
  members: Record<string, RegisterMember | null>;
}

interface RegisterData {
  event_id: number;
  roles: string[];
  rows: RegisterRow[];
  /**
   * False when the event is a child of a regular (non-festival) parent.
   * True for genuine top-level events AND for a multi-events festival's
   * own child events (level classes, fix_events socials) — both are
   * directly editable.
   */
  parent: boolean;
  /**
   * True only for a genuine top-level event — narrower than `parent`.
   * A festival's child events are `parent` (editable) but never
   * `can_consolidate`: they're leaves, nothing to push bookings onto.
   */
  can_consolidate: boolean;
  /** True when the rows come from Booking records instead of contributions. */
  consolidated: boolean;
}

interface UserSearchResult {
  id: number;
  first_name: string | null;
  last_name: string | null;
  email: string;
}

/** A cell position in the register grid. */
interface CellRef {
  row: number;
  role: string;
}

interface OverviewUser {
  first_name: string | null;
  last_name: string | null;
  email: string;
}

interface ContributionOverview {
  id: number;
  status: string;
  date: string;
  role: string | null;
  user: OverviewUser;
  twin_contribution: Omit<ContributionOverview, 'twin_contribution'> | null;
}

function MemberCell({
  member,
  language,
  showAttended = false,
}: {
  member: RegisterMember | null;
  language: string;
  /** Children event registers show the (read-only) attendance flag. */
  showAttended?: boolean;
}) {
  if (!member) {
    return <span className="text-muted-foreground">—</span>;
  }

  // Partner known only by email: no account in the system yet.
  if (member.id === null) {
    return (
      <div className="flex flex-col gap-1">
        <span className="text-sm">{member.email}</span>
        <Badge variant="outline" className="w-fit text-amber-700 border-amber-300 bg-amber-50">
          {language === 'it' ? 'Non registrato' : 'Not registered'}
        </Badge>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      <span className="text-sm font-medium">
        {member.first_name} {member.last_name}
      </span>
      <span className="text-xs text-muted-foreground">{member.email}</span>
      {member.status && member.status !== 'payed' && (
        <Badge variant="outline" className="w-fit text-amber-700 border-amber-300 bg-amber-50">
          {member.status}
        </Badge>
      )}
      {showAttended && member.attended !== undefined && (
        member.attended ? (
          <Badge variant="outline" className="w-fit text-green-700 border-green-300 bg-green-50">
            {language === 'it' ? 'Presente' : 'Present'}
          </Badge>
        ) : (
          <Badge variant="outline" className="w-fit text-gray-500 border-gray-300 bg-gray-50">
            {language === 'it' ? 'Assente' : 'Absent'}
          </Badge>
        )
      )}
    </div>
  );
}

function ContributionPersonCell({
  user: person,
  status,
}: {
  user: OverviewUser;
  status: string;
}) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-sm font-medium">
        {person.first_name} {person.last_name}
      </span>
      <span className="text-xs text-muted-foreground">{person.email}</span>
      <Badge variant="outline" className="w-fit text-amber-700 border-amber-300 bg-amber-50">
        {status}
      </Badge>
    </div>
  );
}

function ContributionList({
  title,
  items,
  language,
}: {
  title: string;
  items: ContributionOverview[];
  language: string;
}) {
  const formatDate = (date: string) =>
    new Date(date).toLocaleDateString(language === 'it' ? 'it-IT' : 'en-US', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });

  return (
    <Card className="mt-4">
      <CardContent className="pt-6">
        <h3 className="text-lg font-semibold text-[#2b2b2b] mb-4">
          {title} ({items.length})
        </h3>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{language === 'it' ? 'Partecipante' : 'Participant'}</TableHead>
              <TableHead>{language === 'it' ? 'Ruolo' : 'Role'}</TableHead>
              <TableHead>{language === 'it' ? 'Data' : 'Date'}</TableHead>
              <TableHead>{language === 'it' ? 'Partner' : 'Partner'}</TableHead>
              <TableHead>{language === 'it' ? 'Ruolo partner' : 'Partner role'}</TableHead>
              <TableHead>{language === 'it' ? 'Data partner' : 'Partner date'}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map(item => (
              <TableRow key={item.id}>
                <TableCell className="align-top">
                  <ContributionPersonCell user={item.user} status={item.status} />
                </TableCell>
                <TableCell className="align-top">
                  {item.role ?? <span className="text-muted-foreground">—</span>}
                </TableCell>
                <TableCell className="align-top text-sm">{formatDate(item.date)}</TableCell>
                <TableCell className="align-top">
                  {item.twin_contribution ? (
                    <ContributionPersonCell
                      user={item.twin_contribution.user}
                      status={item.twin_contribution.status}
                    />
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </TableCell>
                <TableCell className="align-top">
                  {item.twin_contribution?.role ?? <span className="text-muted-foreground">—</span>}
                </TableCell>
                <TableCell className="align-top text-sm">
                  {item.twin_contribution
                    ? formatDate(item.twin_contribution.date)
                    : <span className="text-muted-foreground">—</span>}
                </TableCell>
              </TableRow>
            ))}
            {items.length === 0 && (
              <TableRow>
                <TableCell colSpan={6} className="text-center text-muted-foreground py-8">
                  {language === 'it' ? 'Nessun contributo.' : 'No contributions.'}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}

export function EventRegisterPage() {
  const { user, accessToken } = useAuth();
  const { language } = useLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const { eventId } = useParams();
  const backTo = (location.state as { from?: string } | null)?.from ?? '/admin';

  const [eventName, setEventName] = useState<string | null>(null);
  const [data, setData] = useState<RegisterData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [consolidating, setConsolidating] = useState(false);
  const [consolidateError, setConsolidateError] = useState<string | null>(null);
  const [consolidateResult, setConsolidateResult] = useState<{ created: number; deleted: number } | null>(null);

  // Grid editing (any editable register — a genuine parent or a
  // multi_events festival's own child event): pick a member, then a
  // destination cell to swap them; couples booked together stay locked
  // on their row.
  const [moveSource, setMoveSource] = useState<CellRef | null>(null);
  const [addTarget, setAddTarget] = useState<CellRef | null>(null);
  // Adds/removes are persisted immediately through the staff bookings
  // API; only swaps/moves still need a consolidate to be saved.
  const [mutating, setMutating] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  // PartnerRole name → pk, needed to write the Booking role FKs.
  const [partnerRoleIds, setPartnerRoleIds] = useState<Record<string, number>>({});
  const [dirty, setDirty] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<UserSearchResult[]>([]);
  const [searching, setSearching] = useState(false);

  // Accepted / waiting contribution lists shown below the register.
  const [acceptedContributions, setAcceptedContributions] = useState<ContributionOverview[]>([]);
  const [waitingContributions, setWaitingContributions] = useState<ContributionOverview[]>([]);
  const [contributionsError, setContributionsError] = useState<string | null>(null);
  const [showContributions, setShowContributions] = useState(true);

  const canEdit = !!data?.parent;

  // Partners known only by email (no account) cannot be booked:
  // consolidation is blocked until they register or are removed.
  const hasUnregisteredPartner = useMemo(
    () =>
      (data?.rows ?? []).some(row =>
        Object.values(row.members).some(member => member !== null && member.id === null),
      ),
    [data],
  );

  const userIdsInGrid = useMemo(() => {
    const ids = new Set<number>();
    for (const row of data?.rows ?? []) {
      for (const member of Object.values(row.members)) {
        if (member?.id != null) ids.add(member.id);
      }
    }
    return ids;
  }, [data]);

  const fetchRegister = useCallback(async () => {
    if (!accessToken || !eventId) return;
    setLoading(true);
    setError(null);
    try {
      const [registerRes, eventRes] = await Promise.all([
        authFetch(`/api/events/register/${eventId}/`, accessToken),
        authFetch(`/api/events/events/${eventId}/`, accessToken),
      ]);
      if (!registerRes.ok) throw new Error(`${registerRes.status}`);
      setData(await registerRes.json());
      setMoveSource(null);
      setDirty(false);
      if (eventRes.ok) {
        const event = await eventRes.json();
        setEventName(event.name ?? null);
      }
    } catch {
      setError(
        language === 'it'
          ? 'Errore nel caricamento del registro.'
          : 'Failed to load the register.',
      );
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [accessToken, eventId, language]);

  useEffect(() => { fetchRegister(); }, [fetchRegister]);

  // Accepted and waiting contributions for this event, oldest first.
  useEffect(() => {
    if (!accessToken || !eventId) return;
    (async () => {
      setContributionsError(null);
      try {
        const fetchList = async (status: string) => {
          const response = await authFetch(
            `/api/booking/contributions-overview/?event=${eventId}&status=${status}`,
            accessToken,
          );
          if (!response.ok) throw new Error(`${response.status}`);
          const json = await response.json();
          const list: ContributionOverview[] = json.results ?? json;
          return list.sort((a, b) => a.date.localeCompare(b.date));
        };
        const [accepted, waiting] = await Promise.all([
          fetchList('accepted'),
          fetchList('waiting'),
        ]);
        setAcceptedContributions(accepted);
        setWaitingContributions(waiting);
      } catch {
        setContributionsError(
          language === 'it'
            ? 'Errore nel caricamento dei contributi.'
            : 'Failed to load the contributions.',
        );
      }
    })();
  }, [accessToken, eventId, language]);

  // Partner role ids, needed when writing bookings (role/partner_role FKs).
  useEffect(() => {
    if (!accessToken) return;
    (async () => {
      try {
        const response = await authFetch('/api/events/partner-roles/', accessToken);
        if (!response.ok) return;
        const json = await response.json();
        const roles: { id: number; name: string }[] = json.results ?? json;
        setPartnerRoleIds(Object.fromEntries(roles.map(role => [role.name, role.id])));
      } catch {
        // Bookings will be written without a role.
      }
    })();
  }, [accessToken]);

  // User search for the "add user to a cell" dialog.
  useEffect(() => {
    if (addTarget === null || !accessToken) return;
    const timer = setTimeout(async () => {
      setSearching(true);
      try {
        const response = await authFetch(
          `/api/auth/users/?name=${encodeURIComponent(searchQuery)}&page_size=20`,
          accessToken,
        );
        if (response.ok) {
          const json = await response.json();
          setSearchResults(json.results ?? []);
        }
      } catch {
        setSearchResults([]);
      } finally {
        setSearching(false);
      }
    }, 300);
    return () => clearTimeout(timer);
  }, [addTarget, searchQuery, accessToken]);

  // markDirty=false for edits already persisted through the bookings API.
  const withClonedRows = (mutate: (rows: RegisterRow[]) => void, markDirty = true) => {
    setData(prev => {
      if (!prev) return prev;
      const rows = prev.rows.map(row => ({ ...row, members: { ...row.members } }));
      mutate(rows);
      return { ...prev, rows };
    });
    if (markDirty) setDirty(true);
  };

  /** The other occupied cell of a row: [roleName, member] or null. */
  const mateOf = (row: RegisterRow | undefined, role: string) =>
    Object.entries(row?.members ?? {}).find(
      ([mateRole, member]) => mateRole !== role && member !== null,
    ) ?? null;

  /** Resolve a user's Booking for this event through the staff bookings API. */
  const findBooking = async (userId: number): Promise<{ id: number } | null> => {
    const response = await authFetch(
      `/api/booking/bookings/?user=${userId}&event=${eventId}`,
      accessToken!,
    );
    if (!response.ok) throw new Error(`${response.status}`);
    const bookings = await response.json();
    return bookings[0] ?? null;
  };

  const swapCells = (a: CellRef, b: CellRef) => {
    withClonedRows(rows => {
      const first = rows[a.row].members[a.role] ?? null;
      rows[a.row].members[a.role] = rows[b.row].members[b.role] ?? null;
      rows[b.row].members[b.role] = first;
    });
    setMoveSource(null);
  };

  const addRow = () => {
    setData(prev => {
      if (!prev) return prev;
      const members = Object.fromEntries(prev.roles.map(role => [role, null]));
      return { ...prev, rows: [...prev.rows, { couple: false, members }] };
    });
  };

  // Adding a user (no contribution needed) books them directly through
  // the staff bookings API. When the row already holds a mate (e.g. a
  // follower waiting for a leader), the new booking carries the mate as
  // partner AND the mate's booking is updated to point back at the new
  // user.
  const insertUser = async (found: UserSearchResult) => {
    if (!addTarget || !accessToken || !eventId || !data || mutating) return;
    const target = addTarget;
    const [mateRole, mate] = mateOf(data.rows[target.row], target.role) ?? [null, null];

    setMutating(true);
    setActionError(null);
    try {
      const createRes = await authFetch('/api/booking/bookings/', accessToken, {
        method: 'POST',
        body: JSON.stringify({
          user: found.id,
          event: Number(eventId),
          role: partnerRoleIds[target.role] ?? null,
          partner: mate?.id ?? null,
          partner_email: mate?.email ?? null,
          partner_role: mateRole ? partnerRoleIds[mateRole] ?? null : null,
        }),
      });
      if (!createRes.ok) throw new Error(`${createRes.status}`);

      if (mate?.id != null) {
        const mateBooking = await findBooking(mate.id);
        if (mateBooking) {
          const patchRes = await authFetch(
            `/api/booking/bookings/${mateBooking.id}/`,
            accessToken,
            {
              method: 'PATCH',
              body: JSON.stringify({
                partner: found.id,
                partner_email: found.email,
                partner_role: partnerRoleIds[target.role] ?? null,
              }),
            },
          );
          if (!patchRes.ok) throw new Error(`${patchRes.status}`);
        }
      }

      withClonedRows(rows => {
        rows[target.row].members[target.role] = {
          id: found.id,
          email: found.email,
          first_name: found.first_name,
          last_name: found.last_name,
          status: null,
          contribution_id: null,
        };
      }, false);
      setAddTarget(null);
      setSearchQuery('');
    } catch {
      setActionError(
        language === 'it'
          ? "Errore durante l'aggiunta dell'utente al registro."
          : 'Failed to add the user to the register.',
      );
      await fetchRegister();
    } finally {
      setMutating(false);
    }
  };

  // Removing a member deletes their booking; the row mate keeps theirs
  // but no longer points at the removed user.
  const removeMember = async (cell: CellRef) => {
    if (!accessToken || !eventId || !data || mutating) return;
    const member = data.rows[cell.row]?.members[cell.role];
    if (!member || member.id === null || member.status === 'payed') return;
    const [, mate] = mateOf(data.rows[cell.row], cell.role) ?? [null, null];

    setMutating(true);
    setActionError(null);
    try {
      const booking = await findBooking(member.id);
      if (booking) {
        const deleteRes = await authFetch(
          `/api/booking/bookings/${booking.id}/`,
          accessToken,
          { method: 'DELETE' },
        );
        if (!deleteRes.ok) throw new Error(`${deleteRes.status}`);
      }
      if (mate?.id != null) {
        const mateBooking = await findBooking(mate.id);
        if (mateBooking) {
          const patchRes = await authFetch(
            `/api/booking/bookings/${mateBooking.id}/`,
            accessToken,
            {
              method: 'PATCH',
              body: JSON.stringify({
                partner: null,
                partner_email: null,
                partner_role: null,
              }),
            },
          );
          if (!patchRes.ok) throw new Error(`${patchRes.status}`);
        }
      }
      withClonedRows(rows => {
        rows[cell.row].members[cell.role] = null;
      }, false);
      setMoveSource(null);
    } catch {
      setActionError(
        language === 'it'
          ? "Errore durante la rimozione dell'utente dal registro."
          : 'Failed to remove the user from the register.',
      );
      await fetchRegister();
    } finally {
      setMutating(false);
    }
  };

  const consolidate = async () => {
    if (!accessToken || !eventId || !data || hasUnregisteredPartner) return;
    setConsolidating(true);
    setConsolidateError(null);
    setConsolidateResult(null);
    try {
      // Consolidation rebuilds the children events' bookings from the
      // parent's (always up-to-date) bookings; no payload needed.
      const response = await authFetch(`/api/events/register/${eventId}/`, accessToken, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      if (!response.ok) throw new Error(`${response.status}`);
      const result = await response.json();
      setConsolidateResult({ created: result.created, deleted: result.deleted });
      // Reload: from now on the grid comes from the Booking records.
      await fetchRegister();
    } catch {
      setConsolidateError(
        language === 'it'
          ? 'Errore durante il consolidamento del registro.'
          : 'Failed to consolidate the register.',
      );
    } finally {
      setConsolidating(false);
    }
  };

  if (!user || user.role !== 'admin') {
    return <Navigate to="/login" replace />;
  }

  const isSource = (cell: CellRef) =>
    moveSource !== null && moveSource.row === cell.row && moveSource.role === cell.role;

  // Couple rows (already paired at booking time) vs. singles, split by role.
  const coupleRowRefs = (data?.rows ?? [])
    .map((row, index) => ({ row, index }))
    .filter(({ row }) => row.couple);

  /** Occupied and open slots for one role among the non-couple rows, the
   * occupied ones oldest-first. A cell holding only a partner's email (no
   * account yet) isn't shown as its own box here — it surfaces as
   * `partnerEmail` on the other role's occupied card instead. */
  const buildSinglesForRole = (role: string) => {
    const occupied: { index: number; member: RegisterMember; partnerEmail: string | null }[] = [];
    const empty: { index: number }[] = [];
    (data?.rows ?? []).forEach((row, index) => {
      if (row.couple) return;
      const cell = row.members[role] ?? null;
      if (cell && cell.id !== null) {
        const partnerCell = Object.entries(row.members).find(([r, m]) => r !== role && m)?.[1] ?? null;
        occupied.push({ index, member: cell, partnerEmail: partnerCell?.email ?? null });
      } else if (!cell) {
        empty.push({ index });
      }
    });
    occupied.sort((a, b) => (a.member.registered_at ?? '').localeCompare(b.member.registered_at ?? ''));
    return { occupied, empty };
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="container mx-auto px-4 py-8">
        <Button
          variant="ghost"
          onClick={() => navigate(backTo)}
          className="text-gray-600 hover:text-gray-900 flex items-center gap-2 mb-4"
        >
          <ArrowLeft className="size-4" />
          {language === 'it' ? 'Torna agli eventi' : 'Back to events'}
        </Button>

        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-2">
            <ClipboardList className="size-6 text-[#e67e22]" />
            <div>
              <h1 className="text-2xl font-bold text-[#2b2b2b]">
                {language === 'it' ? 'Registro Evento' : 'Event Register'}
              </h1>
              {eventName && <p className="text-sm text-gray-600">{eventName}</p>}
            </div>
          </div>
          {data?.can_consolidate && (
            <div className="flex items-center gap-3">
              {dirty && (
                <span className="text-sm text-amber-700">
                  {language === 'it'
                    ? 'Modifiche non salvate — consolida per salvarle'
                    : 'Unsaved changes — consolidate to save them'}
                </span>
              )}
              <Button
                className="bg-[#e67e22] hover:bg-[#d35400] text-white"
                onClick={consolidate}
                disabled={consolidating || loading || hasUnregisteredPartner}
              >
                {consolidating && <Loader2 className="size-4 animate-spin" />}
                {language === 'it' ? 'Consolida' : 'Consolidate'}
              </Button>
            </div>
          )}
        </div>

        {data?.can_consolidate && hasUnregisteredPartner && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 mb-6 text-sm text-amber-800"
          >
            <AlertTriangle className="size-4 mt-0.5 shrink-0" />
            <span>
              {language === 'it'
                ? 'Alcuni partner sono noti solo tramite email e non hanno un account: non è possibile consolidare il registro finché non si registrano.'
                : 'Some partners are known only by email and have no account: the register cannot be consolidated until they sign up.'}
            </span>
          </div>
        )}

        {consolidateError && (
          <p role="alert" className="text-sm text-red-600 mb-6">{consolidateError}</p>
        )}

        {actionError && (
          <p role="alert" className="text-sm text-red-600 mb-6">{actionError}</p>
        )}

        {consolidateResult && (
          <p className="text-sm text-green-700 mb-6">
            {language === 'it'
              ? `Registro consolidato: ${consolidateResult.created} presenze create sui sotto-eventi, ${consolidateResult.deleted} precedenti eliminate.`
              : `Register consolidated: ${consolidateResult.created} bookings created on the children events, ${consolidateResult.deleted} previous ones deleted.`}
          </p>
        )}

        <Card>
          <CardContent className="pt-6">
            {loading && (
              <div className="flex justify-center py-8">
                <Loader2 className="size-6 animate-spin text-muted-foreground" />
              </div>
            )}

            {error && <p className="text-sm text-red-600 py-4">{error}</p>}

            {!loading && !error && data && (
              <>
                {/* Couples: already paired at booking time, shown read-only. */}
                <div className="mb-8">
                  <h2 className="text-lg font-semibold text-[#2b2b2b] mb-1 flex items-center gap-2">
                    <Link2 className="size-5 text-[#e67e22]" />
                    {language === 'it' ? 'Coppie' : 'Couples'} ({coupleRowRefs.length})
                  </h2>
                  {canEdit && coupleRowRefs.length > 0 && (
                    <p className="text-xs text-muted-foreground mb-3 flex items-center gap-1">
                      <Lock className="size-3" />
                      {language === 'it'
                        ? 'Le coppie non possono essere separate dal registro.'
                        : 'Couples cannot be split from the register.'}
                    </p>
                  )}
                  <Table>
                    <TableHeader>
                      <TableRow>
                        {data.roles.map(role => (
                          <TableHead key={role}>{role}</TableHead>
                        ))}
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {coupleRowRefs.map(({ row, index }) => (
                        <TableRow key={index}>
                          {data.roles.map(role => (
                            <TableCell key={role} className="align-top">
                              <MemberCell
                                member={row.members[role] ?? null}
                                language={language}
                                showAttended={data.consolidated}
                              />
                            </TableCell>
                          ))}
                        </TableRow>
                      ))}
                      {coupleRowRefs.length === 0 && (
                        <TableRow>
                          <TableCell
                            colSpan={data.roles.length}
                            className="text-center text-muted-foreground py-6"
                          >
                            {language === 'it' ? 'Nessuna coppia.' : 'No couples.'}
                          </TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                  </Table>
                </div>

                {/* Singles: one column per role, oldest registration first. */}
                <div>
                  <h2 className="text-lg font-semibold text-[#2b2b2b] mb-3">
                    {language === 'it' ? 'Singoli' : 'Singles'}
                  </h2>
                  <div className={`grid gap-4 grid-cols-1 ${data.roles.length === 2 ? 'md:grid-cols-2' : ''}`}>
                    {data.roles.map(role => {
                      const { occupied, empty } = buildSinglesForRole(role);
                      return (
                        <div key={role} className="flex flex-col gap-2">
                          <div className="flex items-center justify-between">
                            <h3 className="font-medium text-sm text-gray-700">
                              {role} ({occupied.length})
                            </h3>
                            {canEdit && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-gray-400 hover:text-[#e67e22]"
                                title={language === 'it' ? 'Aggiungi' : 'Add'}
                                onClick={() => {
                                  const newIndex = data.rows.length;
                                  addRow();
                                  setSearchQuery('');
                                  setSearchResults([]);
                                  setAddTarget({ row: newIndex, role });
                                }}
                              >
                                <Plus className="size-4" />
                              </Button>
                            )}
                          </div>

                          {occupied.map(({ index, member, partnerEmail }) => {
                            const cell: CellRef = { row: index, role };
                            return (
                              <Card key={`${index}-${role}`}>
                                <CardContent className="p-3 flex items-start justify-between gap-2">
                                  <div className="flex flex-col gap-1">
                                    <span className="text-sm font-medium">
                                      {member.first_name} {member.last_name}
                                    </span>
                                    <span className="text-xs text-muted-foreground">{member.email}</span>
                                    {member.status && member.status !== 'payed' && (
                                      <Badge variant="outline" className="w-fit text-amber-700 border-amber-300 bg-amber-50">
                                        {member.status}
                                      </Badge>
                                    )}
                                    {partnerEmail && (
                                      <span className="text-xs text-muted-foreground">
                                        {language === 'it' ? 'Partner: ' : 'Partner: '}{partnerEmail}
                                      </span>
                                    )}
                                    {data.consolidated && member.attended !== undefined && (
                                      member.attended ? (
                                        <Badge variant="outline" className="w-fit text-green-700 border-green-300 bg-green-50">
                                          {language === 'it' ? 'Presente' : 'Present'}
                                        </Badge>
                                      ) : (
                                        <Badge variant="outline" className="w-fit text-gray-500 border-gray-300 bg-gray-50">
                                          {language === 'it' ? 'Assente' : 'Absent'}
                                        </Badge>
                                      )
                                    )}
                                  </div>
                                  {canEdit && (
                                    <div className="flex flex-col items-end gap-1 shrink-0">
                                      <div className="flex items-center gap-1">
                                        <Button
                                          variant="ghost"
                                          size="sm"
                                          className={
                                            isSource(cell)
                                              ? 'text-white bg-[#e67e22] hover:bg-[#d35400] hover:text-white'
                                              : 'text-gray-400 hover:text-[#e67e22]'
                                          }
                                          title={language === 'it' ? 'Sposta' : 'Move'}
                                          onClick={() => setMoveSource(isSource(cell) ? null : cell)}
                                        >
                                          <ArrowLeftRight className="size-4" />
                                        </Button>
                                        {member.id !== null && member.status !== 'payed' && (
                                          <Button
                                            variant="ghost"
                                            size="sm"
                                            className="text-gray-400 hover:text-red-600"
                                            title={language === 'it' ? 'Rimuovi' : 'Remove'}
                                            disabled={mutating}
                                            onClick={() => removeMember(cell)}
                                          >
                                            <X className="size-4" />
                                          </Button>
                                        )}
                                      </div>
                                      {moveSource && !isSource(cell) && (
                                        <Button
                                          variant="outline"
                                          size="sm"
                                          className="text-xs"
                                          onClick={() => swapCells(moveSource, cell)}
                                        >
                                          {language === 'it' ? 'Scambia' : 'Swap'}
                                        </Button>
                                      )}
                                    </div>
                                  )}
                                </CardContent>
                              </Card>
                            );
                          })}

                          {canEdit && empty.map(({ index }) => {
                            const cell: CellRef = { row: index, role };
                            return (
                              <div
                                key={`${index}-${role}-empty`}
                                className="flex items-center justify-between gap-2 rounded-md border border-dashed border-gray-300 px-3 py-2"
                              >
                                <span className="text-xs text-muted-foreground">
                                  {language === 'it' ? 'Posto libero' : 'Open slot'}
                                </span>
                                {moveSource && !isSource(cell) ? (
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    className="text-xs"
                                    onClick={() => swapCells(moveSource, cell)}
                                  >
                                    {language === 'it' ? 'Sposta qui' : 'Move here'}
                                  </Button>
                                ) : (
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    className="text-gray-400 hover:text-[#e67e22]"
                                    title={language === 'it' ? 'Aggiungi utente' : 'Add user'}
                                    onClick={() => {
                                      setSearchQuery('');
                                      setSearchResults([]);
                                      setAddTarget(cell);
                                    }}
                                  >
                                    <UserPlus className="size-4" />
                                  </Button>
                                )}
                              </div>
                            );
                          })}

                          {occupied.length === 0 && empty.length === 0 && (
                            <p className="text-xs text-muted-foreground py-2">
                              {language === 'it' ? 'Nessuno.' : 'None.'}
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              </>
            )}
          </CardContent>
        </Card>

        <div className="flex items-center justify-between mt-8">
          <h2 className="text-xl font-bold text-[#2b2b2b]">
            {language === 'it' ? 'Coda' : 'Queue'}
          </h2>
          <Button
            variant="outline"
            size="sm"
            className="flex items-center gap-1"
            onClick={() => setShowContributions(prev => !prev)}
          >
            {showContributions ? (
              <ChevronUp className="size-4" />
            ) : (
              <ChevronDown className="size-4" />
            )}
            {showContributions
              ? language === 'it' ? 'Nascondi' : 'Hide'
              : language === 'it' ? 'Mostra' : 'Show'}
          </Button>
        </div>

        {showContributions && (
          <>
            {contributionsError && (
              <p role="alert" className="text-sm text-red-600 mt-4">{contributionsError}</p>
            )}
            <ContributionList
              title={language === 'it' ? 'Accettati' : 'Accepted'}
              items={acceptedContributions}
              language={language}
            />
            <ContributionList
              title={language === 'it' ? "Lista d'attesa" : 'Waiting list'}
              items={waitingContributions}
              language={language}
            />
          </>
        )}

        <Dialog
          open={addTarget !== null}
          onOpenChange={open => { if (!open) setAddTarget(null); }}
        >
          <DialogContent className="max-w-md">
            <DialogHeader>
              <DialogTitle>
                {language === 'it' ? 'Aggiungi utente al registro' : 'Add user to the register'}
              </DialogTitle>
            </DialogHeader>
            <Input
              autoFocus
              placeholder={language === 'it' ? 'Cerca per nome…' : 'Search by name…'}
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
            />
            <div className="max-h-64 overflow-y-auto flex flex-col gap-1">
              {searching && (
                <div className="flex justify-center py-4">
                  <Loader2 className="size-5 animate-spin text-muted-foreground" />
                </div>
              )}
              {!searching && searchResults.filter(u => !userIdsInGrid.has(u.id)).length === 0 && (
                <p className="text-sm text-muted-foreground py-2">
                  {language === 'it' ? 'Nessun utente trovato.' : 'No users found.'}
                </p>
              )}
              {!searching &&
                searchResults
                  .filter(u => !userIdsInGrid.has(u.id))
                  .map(found => (
                    <button
                      key={found.id}
                      type="button"
                      className="flex flex-col items-start rounded-md px-3 py-2 text-left hover:bg-gray-100 disabled:opacity-50"
                      disabled={mutating}
                      onClick={() => insertUser(found)}
                    >
                      <span className="text-sm font-medium">
                        {found.first_name} {found.last_name}
                      </span>
                      <span className="text-xs text-muted-foreground">{found.email}</span>
                    </button>
                  ))}
            </div>
          </DialogContent>
        </Dialog>
      </div>
    </div>
  );
}
