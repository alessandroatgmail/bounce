import { useEffect, useState } from 'react';
import { Navigate, useLocation, useNavigate, useParams } from 'react-router';
import { ArrowLeft, ClipboardList, Loader2, Pencil, Trash2 } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useLanguage } from '../contexts/LanguageContext';
import { authFetch } from '../../lib/api';
import { type EventDetail, type EventExtraItem, type EventMembership, type EventSimple } from '../hooks/useEvents';
import { type Contribution, type ContributionStatus } from '../hooks/useContributions';
import { type ContributionAdminListItem } from '../hooks/useContributionAdminList';
import { useDiscounts } from '../hooks/useDiscounts';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Textarea } from '../components/ui/textarea';
import { Badge } from '../components/ui/badge';
import { Checkbox } from '../components/ui/checkbox';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../components/ui/select';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '../components/ui/alert-dialog';
import { PartnerEmailInput } from '../components/PartnerEmailInput';

const CONTRIBUTION_STATUSES: ContributionStatus[] = [
  'received', 'approving', 'accepted', 'confirmed', 'payed', 'waiting', 'cancelled',
];

export function ContributionDetailPage() {
  const { user, accessToken } = useAuth();
  const { language } = useLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const { eventId, contributionId } = useParams();
  const { from, row } = (location.state as { from?: string; row?: ContributionAdminListItem } | null) ?? {};
  const backTo = from ?? `/admin/festivals/${eventId}/manage`;

  const [detail, setDetail] = useState<Contribution | null>(null);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // The festival's own child events/extra items/memberships — add/remove
  // and plan reassignment are only ever offered among these, never any
  // other event or plan in the system.
  const [festivalChildren, setFestivalChildren] = useState<EventSimple[]>([]);
  const [festivalExtraItems, setFestivalExtraItems] = useState<EventExtraItem[]>([]);
  const [festivalMemberships, setFestivalMemberships] = useState<EventMembership[]>([]);
  const [selectedEventIds, setSelectedEventIds] = useState<Set<number>>(new Set());
  const [selectedExtraItemIds, setSelectedExtraItemIds] = useState<Set<number>>(new Set());
  const { discounts: allDiscounts } = useDiscounts(accessToken);
  const [selectedDiscountIds, setSelectedDiscountIds] = useState<Set<number>>(new Set());

  const [editStatus, setEditStatus] = useState<ContributionStatus>('received');
  const [editAmount, setEditAmount] = useState('');
  const [editMembershipId, setEditMembershipId] = useState<number | null>(null);
  const [editNotes, setEditNotes] = useState('');
  const [editPartnerEmail, setEditPartnerEmail] = useState('');
  const [editPartnerId, setEditPartnerId] = useState<number | null>(null);

  const resetEditFields = (data: Contribution) => {
    setSelectedEventIds(new Set(data.events.map(e => e.id)));
    setSelectedExtraItemIds(new Set(data.extra_items.map(i => i.id)));
    setSelectedDiscountIds(new Set(data.discounts.map(d => d.id)));
    setEditStatus(data.status);
    setEditAmount(data.amount);
    setEditMembershipId(data.membership);
    setEditNotes(data.notes ?? '');
    setEditPartnerEmail(data.partner?.email ?? data.partner_email ?? '');
    setEditPartnerId(data.partner?.id ?? null);
  };

  useEffect(() => {
    if (!contributionId || !accessToken) return;
    setLoading(true);
    authFetch(`/api/booking/contributions/${contributionId}/`, accessToken)
      .then(res => (res.ok ? res.json() : null))
      .then((data: Contribution | null) => {
        setDetail(data);
        if (data) resetEditFields(data);
      })
      .finally(() => setLoading(false));
  }, [contributionId, accessToken]);

  useEffect(() => {
    if (!eventId || !accessToken) return;
    authFetch(`/api/events/events/${eventId}/detail/`, accessToken)
      .then(res => (res.ok ? res.json() : null))
      .then((data: EventDetail | null) => {
        if (data) {
          setFestivalChildren(data.events);
          setFestivalExtraItems(data.available_extra_items);
          setFestivalMemberships(data.memberships);
        }
      })
      .catch(() => {});
  }, [eventId, accessToken]);

  const toggleSet = (set: Set<number>, id: number) => {
    const next = new Set(set);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  };

  const handleSave = async () => {
    if (!accessToken || !contributionId) return;
    setSaving(true);
    setSaveError(null);
    try {
      const res = await authFetch(`/api/booking/contributions/${contributionId}/`, accessToken, {
        method: 'PATCH',
        body: JSON.stringify({
          event_ids: Array.from(selectedEventIds),
          extra_item_ids: Array.from(selectedExtraItemIds),
          discount_ids: Array.from(selectedDiscountIds),
          status: editStatus,
          amount: editAmount,
          membership_id: editMembershipId,
          notes: editNotes.trim() === '' ? null : editNotes,
          partner_id: editPartnerId,
          partner_email: editPartnerEmail.trim() === '' ? null : editPartnerEmail.trim(),
        }),
      });
      if (!res.ok) throw new Error(JSON.stringify(await res.json().catch(() => ({}))));
      setDetail(await res.json());
      setEditing(false);
    } catch {
      setSaveError(language === 'it' ? 'Salvataggio non riuscito.' : 'Failed to save.');
    } finally {
      setSaving(false);
    }
  };

  const handleCancelEdit = () => {
    if (detail) resetEditFields(detail);
    setSaveError(null);
    setEditing(false);
  };

  const handleDelete = async () => {
    if (!accessToken || !contributionId) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      const res = await authFetch(`/api/booking/contributions/${contributionId}/cancel/`, accessToken, {
        method: 'POST',
      });
      if (!res.ok) throw new Error(JSON.stringify(await res.json().catch(() => ({}))));
      setShowDeleteConfirm(false);
      navigate(backTo);
    } catch {
      setDeleteError(language === 'it' ? 'Eliminazione non riuscita.' : 'Failed to delete.');
    } finally {
      setDeleting(false);
    }
  };

  if (!user || user.role !== 'admin') {
    return <Navigate to="/login" replace />;
  }

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="container mx-auto px-4 py-8 max-w-3xl">
        <Button
          variant="ghost"
          onClick={() => navigate(backTo)}
          className="text-gray-600 hover:text-gray-900 flex items-center gap-2 mb-4"
        >
          <ArrowLeft className="size-4" />
          {language === 'it' ? 'Torna alle prenotazioni' : 'Back to bookings'}
        </Button>

        <div className="flex items-center justify-between gap-4 mb-6">
          <div className="flex items-center gap-2">
            <ClipboardList className="size-6 text-[#e67e22]" />
            <div>
              <h1 className="text-2xl font-bold text-[#2b2b2b]">
                {row?.full_name ?? detail?.user_email ?? (language === 'it' ? 'Prenotazione' : 'Booking')}
              </h1>
              <p className="text-sm text-gray-600">{row?.email ?? detail?.user_email ?? ''}</p>
            </div>
          </div>
          {!editing && detail && (
            <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
              <Pencil className="size-3.5 mr-1" />
              {language === 'it' ? 'Modifica' : 'Edit'}
            </Button>
          )}
        </div>

        <Card>
          <CardContent className="pt-6">
            {loading || !detail ? (
              <div className="flex justify-center py-10">
                <Loader2 className="size-6 animate-spin text-gray-400" />
              </div>
            ) : (
              <div className="space-y-5 text-sm">
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Stato' : 'Status'}</p>
                    {editing ? (
                      <Select value={editStatus} onValueChange={v => setEditStatus(v as ContributionStatus)}>
                        <SelectTrigger><SelectValue /></SelectTrigger>
                        <SelectContent>
                          {CONTRIBUTION_STATUSES.map(s => <SelectItem key={s} value={s}>{s}</SelectItem>)}
                        </SelectContent>
                      </Select>
                    ) : (
                      <Badge variant="outline">{detail.status}</Badge>
                    )}
                  </div>
                  <div>
                    <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Piano' : 'Plan'}</p>
                    {editing ? (
                      <Select
                        value={editMembershipId === null ? 'none' : String(editMembershipId)}
                        onValueChange={v => setEditMembershipId(v === 'none' ? null : Number(v))}
                      >
                        <SelectTrigger><SelectValue /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="none">—</SelectItem>
                          {festivalMemberships.map(m => (
                            <SelectItem key={m.id} value={String(m.id)}>{m.name}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    ) : (
                      <p>{row?.plan ?? '—'}</p>
                    )}
                  </div>
                  <div>
                    <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Importo' : 'Amount'}</p>
                    {editing ? (
                      <Input
                        type="number"
                        step="0.01"
                        value={editAmount}
                        onChange={e => setEditAmount(e.target.value)}
                      />
                    ) : (
                      <p>
                        {detail.amount}
                        {detail.discounts.length > 0
                          ? ` (${language === 'it' ? 'scontato' : 'discounted'}: ${detail.discounted_amount})`
                          : ''}
                      </p>
                    )}
                  </div>
                </div>

                <div>
                  <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Classi scelte' : 'Chosen classes'}</p>
                  {editing ? (
                    festivalChildren.length === 0 ? (
                      <p className="text-gray-400">—</p>
                    ) : (
                      <div className="space-y-1 max-h-48 overflow-y-auto border rounded-md p-2">
                        {festivalChildren.map(ev => (
                          <label key={ev.id} className="flex items-center gap-2 cursor-pointer">
                            <Checkbox
                              checked={selectedEventIds.has(ev.id)}
                              onCheckedChange={() => setSelectedEventIds(prev => toggleSet(prev, ev.id))}
                            />
                            {ev.name}
                          </label>
                        ))}
                      </div>
                    )
                  ) : detail.events.length === 0 ? (
                    <p className="text-gray-400">—</p>
                  ) : (
                    <ul className="list-disc pl-4">
                      {detail.events.map(e => <li key={e.id}>{e.name}</li>)}
                    </ul>
                  )}
                </div>

                <div>
                  <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Articoli extra' : 'Extra items'}</p>
                  {editing ? (
                    festivalExtraItems.length === 0 ? (
                      <p className="text-gray-400">—</p>
                    ) : (
                      <div className="space-y-1 max-h-48 overflow-y-auto border rounded-md p-2">
                        {festivalExtraItems.map(item => (
                          <label key={item.id} className="flex items-center gap-2 cursor-pointer">
                            <Checkbox
                              checked={selectedExtraItemIds.has(item.id)}
                              onCheckedChange={() => setSelectedExtraItemIds(prev => toggleSet(prev, item.id))}
                            />
                            {language === 'it' ? item.name_it : item.name_en}
                          </label>
                        ))}
                      </div>
                    )
                  ) : detail.extra_items.length === 0 ? (
                    <p className="text-gray-400">—</p>
                  ) : (
                    <ul className="list-disc pl-4">
                      {detail.extra_items.map(i => (
                        <li key={i.id}>{language === 'it' ? i.name_it : i.name_en}</li>
                      ))}
                    </ul>
                  )}
                </div>

                <div>
                  <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Sconti' : 'Discounts'}</p>
                  {editing ? (
                    allDiscounts.length === 0 ? (
                      <p className="text-gray-400">—</p>
                    ) : (
                      <div className="space-y-1 max-h-48 overflow-y-auto border rounded-md p-2">
                        {allDiscounts.map(d => (
                          <label key={d.id} className="flex items-center gap-2 cursor-pointer">
                            <Checkbox
                              checked={selectedDiscountIds.has(d.id)}
                              onCheckedChange={() => setSelectedDiscountIds(prev => toggleSet(prev, d.id))}
                            />
                            {d.name_ext || d.name}
                          </label>
                        ))}
                      </div>
                    )
                  ) : detail.discounts.length === 0 ? (
                    <p className="text-gray-400">—</p>
                  ) : (
                    <ul className="list-disc pl-4">
                      {detail.discounts.map(d => <li key={d.id}>{d.name}</li>)}
                    </ul>
                  )}
                </div>

                <div>
                  <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Partner' : 'Partner'}</p>
                  {editing ? (
                    <PartnerEmailInput
                      value={editPartnerEmail}
                      onChange={setEditPartnerEmail}
                      onResolved={setEditPartnerId}
                      accessToken={accessToken}
                      language={language}
                    />
                  ) : detail.partner || detail.partner_email ? (
                    <p>
                      {detail.partner
                        ? `${detail.partner.first_name} ${detail.partner.last_name} (${detail.partner.email})`
                        : detail.partner_email}
                    </p>
                  ) : (
                    <p className="text-gray-400">—</p>
                  )}
                </div>

                <div>
                  <p className="text-xs text-gray-500 mb-1">{language === 'it' ? 'Note' : 'Notes'}</p>
                  {editing ? (
                    <Textarea value={editNotes} onChange={e => setEditNotes(e.target.value)} />
                  ) : detail.notes ? (
                    <p className="whitespace-pre-wrap">{detail.notes}</p>
                  ) : (
                    <p className="text-gray-400">—</p>
                  )}
                </div>

                {editing && (
                  <>
                    {saveError && <p className="text-sm text-red-500">{saveError}</p>}
                    {deleteError && <p className="text-sm text-red-500">{deleteError}</p>}
                    <div className="flex items-center justify-between gap-2 pt-2">
                      {detail.status === 'cancelled' ? (
                        <Button
                          variant="outline"
                          onClick={() => setShowDeleteConfirm(true)}
                          disabled={saving || deleting}
                          className="text-red-600 border-red-200 hover:bg-red-50 hover:text-red-700"
                        >
                          <Trash2 className="size-3.5 mr-1" />
                          {language === 'it' ? 'Elimina' : 'Delete'}
                        </Button>
                      ) : <div />}
                      <div className="flex gap-2">
                        <Button variant="outline" onClick={handleCancelEdit} disabled={saving}>
                          {language === 'it' ? 'Annulla' : 'Cancel'}
                        </Button>
                        <Button
                          onClick={handleSave}
                          disabled={saving}
                          className="bg-[#2b2b2b] hover:bg-[#e67e22] text-white"
                        >
                          {saving && <Loader2 className="size-4 mr-2 animate-spin" />}
                          {language === 'it' ? 'Salva' : 'Save'}
                        </Button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}
          </CardContent>
        </Card>

        <AlertDialog open={showDeleteConfirm} onOpenChange={setShowDeleteConfirm}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>
                {language === 'it' ? 'Eliminare questa prenotazione?' : 'Delete this contribution?'}
              </AlertDialogTitle>
              <AlertDialogDescription>
                {language === 'it'
                  ? 'Stai per rimuovere definitivamente questa prenotazione dal sistema. Tutte le informazioni collegate, come l\'iscrizione alle classi o gli articoli extra, andranno perse. Sei sicuro?'
                  : 'You are removing this contribution permanently from the system. All booking information such as class registration or extra items will be lost. Are you sure?'}
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={deleting}>
                {language === 'it' ? 'Annulla' : 'Cancel'}
              </AlertDialogCancel>
              <AlertDialogAction
                onClick={handleDelete}
                disabled={deleting}
                className="bg-red-600 hover:bg-red-700 text-white"
              >
                {deleting && <Loader2 className="size-4 mr-2 animate-spin" />}
                {language === 'it' ? 'Elimina definitivamente' : 'Delete permanently'}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </div>
  );
}
