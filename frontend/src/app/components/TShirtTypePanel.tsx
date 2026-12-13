import { useEffect, useState } from 'react';
import { Plus, Pencil, Trash2, Loader2, ChevronLeft, ChevronRight } from 'lucide-react';
import { useTShirtTypes, TShirtType, TShirtTypePayload } from '../hooks/useTShirtTypes';
import { useAuth } from '../contexts/AuthContext';
import { useLanguage } from '../contexts/LanguageContext';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from './ui/card';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from './ui/dialog';

const PAGE_SIZE = 10;

const EMPTY: TShirtTypePayload = {
  extra_item: { name: '', name_it: '', name_en: '', value: '', expiration_date: '2027-12-31' },
  size: '',
  gender: '',
  color: '',
};

interface FormProps {
  initial?: TShirtTypePayload;
  onSubmit: (data: TShirtTypePayload) => Promise<void>;
  onCancel: () => void;
}

function TShirtTypeForm({ initial = EMPTY, onSubmit, onCancel }: FormProps) {
  const { language } = useLanguage();
  const [form, setForm] = useState<TShirtTypePayload>(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const setExtraItem = (field: keyof TShirtTypePayload['extra_item'], value: string) =>
    setForm(f => ({ ...f, extra_item: { ...f.extra_item, [field]: value } }));

  const set = <K extends keyof TShirtTypePayload>(field: K, value: TShirtTypePayload[K]) =>
    setForm(f => ({ ...f, [field]: value }));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.gender) {
      setError(language === 'it' ? 'Seleziona un genere.' : 'Please select a gender.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSubmit(form);
    } catch {
      setError(language === 'it' ? 'Errore durante il salvataggio.' : 'Failed to save.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4 pt-2">
      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Nome' : 'Name'}</Label>
          <Input value={form.extra_item.name} onChange={e => setExtraItem('name', e.target.value)} required />
        </div>
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Prezzo' : 'Price'}</Label>
          <Input type="number" min={0} step="0.01" value={form.extra_item.value}
            onChange={e => setExtraItem('value', e.target.value)} required />
        </div>
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Nome (IT)' : 'Name (IT)'}</Label>
          <Input value={form.extra_item.name_it} onChange={e => setExtraItem('name_it', e.target.value)} required />
        </div>
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Nome (EN)' : 'Name (EN)'}</Label>
          <Input value={form.extra_item.name_en} onChange={e => setExtraItem('name_en', e.target.value)} required />
        </div>
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Scadenza vendita' : 'Sale expiration'}</Label>
          <Input type="date" value={form.extra_item.expiration_date}
            onChange={e => setExtraItem('expiration_date', e.target.value)} required />
        </div>
      </div>

      <div className="grid grid-cols-3 gap-4">
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Taglia' : 'Size'}</Label>
          <Input value={form.size} onChange={e => set('size', e.target.value)} required />
        </div>
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Genere' : 'Gender'}</Label>
          <select
            className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-xs"
            value={form.gender}
            onChange={e => set('gender', e.target.value as TShirtTypePayload['gender'])}
            required
          >
            <option value="">{language === 'it' ? 'Seleziona...' : 'Select...'}</option>
            <option value="M">{language === 'it' ? 'Maschio' : 'Male'}</option>
            <option value="F">{language === 'it' ? 'Femmina' : 'Female'}</option>
            <option value="unisex">Unisex</option>
          </select>
        </div>
        <div className="space-y-2">
          <Label>{language === 'it' ? 'Colore' : 'Color'}</Label>
          <Input value={form.color} onChange={e => set('color', e.target.value)} required />
        </div>
      </div>

      {error && <p className="text-sm text-red-500">{error}</p>}

      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          {language === 'it' ? 'Annulla' : 'Cancel'}
        </Button>
        <Button type="submit" disabled={saving}>
          {saving && <Loader2 className="size-4 mr-2 animate-spin" />}
          {language === 'it' ? 'Salva' : 'Save'}
        </Button>
      </div>
    </form>
  );
}

const genderLabels: Record<string, Record<'it' | 'en', string>> = {
  M: { it: 'Maschio', en: 'Male' },
  F: { it: 'Femmina', en: 'Female' },
  unisex: { it: 'Unisex', en: 'Unisex' },
};

export function TShirtTypePanel() {
  const { accessToken } = useAuth();
  const { language } = useLanguage();
  const { tshirtTypes, loading, error, create, update, remove } = useTShirtTypes(accessToken);

  const [addOpen, setAddOpen] = useState(false);
  const [editing, setEditing] = useState<TShirtType | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  // Fetched in full (the list endpoint isn't server-paginated) and sliced
  // here — kept in bounds whenever the underlying list shrinks (e.g. after
  // a delete leaves the last page empty).
  const [page, setPage] = useState(1);
  const totalPages = Math.max(1, Math.ceil(tshirtTypes.length / PAGE_SIZE));
  useEffect(() => { setPage(p => Math.min(p, totalPages)); }, [totalPages]);
  const pageItems = tshirtTypes.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const handleCreate = async (data: TShirtTypePayload) => {
    await create(data);
    setAddOpen(false);
  };

  const handleUpdate = async (data: TShirtTypePayload) => {
    if (!editing) return;
    await update(editing.id, data);
    setEditing(null);
  };

  const handleDelete = async (id: number) => {
    setDeletingId(id);
    try { await remove(id); } finally { setDeletingId(null); }
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex justify-between items-center">
          <div>
            <CardTitle>{language === 'it' ? 'Taglie T-shirt' : 'T-Shirt Types'}</CardTitle>
            <CardDescription>
              {language === 'it' ? 'Gestisci le t-shirt disponibili' : 'Manage the available t-shirts'}
            </CardDescription>
          </div>
          <Dialog open={addOpen} onOpenChange={setAddOpen}>
            <DialogTrigger asChild>
              <Button>
                <Plus className="size-4 mr-2" />
                {language === 'it' ? 'Aggiungi' : 'Add'}
              </Button>
            </DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>{language === 'it' ? 'Nuova T-shirt' : 'New T-Shirt'}</DialogTitle>
                <DialogDescription>
                  {language === 'it'
                    ? 'Compila i campi per creare una nuova t-shirt.'
                    : 'Fill in the fields to create a new t-shirt.'}
                </DialogDescription>
              </DialogHeader>
              <TShirtTypeForm onSubmit={handleCreate} onCancel={() => setAddOpen(false)} />
            </DialogContent>
          </Dialog>
        </div>
      </CardHeader>

      <CardContent>
        {loading && (
          <div className="flex justify-center py-10">
            <Loader2 className="size-6 animate-spin text-gray-400" />
          </div>
        )}

        {error && <p className="text-sm text-red-500 py-4">{error}</p>}

        {!loading && !error && (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{language === 'it' ? 'Nome' : 'Name'}</TableHead>
                  <TableHead>{language === 'it' ? 'Prezzo' : 'Price'}</TableHead>
                  <TableHead>{language === 'it' ? 'Taglia' : 'Size'}</TableHead>
                  <TableHead>{language === 'it' ? 'Genere' : 'Gender'}</TableHead>
                  <TableHead>{language === 'it' ? 'Colore' : 'Color'}</TableHead>
                  <TableHead>{language === 'it' ? 'Azioni' : 'Actions'}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tshirtTypes.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={6} className="text-center text-gray-400 py-8">
                      {language === 'it' ? 'Nessuna t-shirt.' : 'No t-shirts yet.'}
                    </TableCell>
                  </TableRow>
                )}
                {pageItems.map(item => (
                  <TableRow key={item.id}>
                    <TableCell className="font-medium">{item.extra_item.name}</TableCell>
                    <TableCell>{item.extra_item.value}</TableCell>
                    <TableCell>{item.size}</TableCell>
                    <TableCell>{genderLabels[item.gender]?.[language] ?? item.gender}</TableCell>
                    <TableCell>{item.color}</TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        <Dialog open={editing?.id === item.id} onOpenChange={open => !open && setEditing(null)}>
                          <DialogTrigger asChild>
                            <Button size="sm" variant="ghost" onClick={() => setEditing(item)}>
                              <Pencil className="size-4" />
                            </Button>
                          </DialogTrigger>
                          <DialogContent>
                            <DialogHeader>
                              <DialogTitle>{language === 'it' ? 'Modifica T-shirt' : 'Edit T-Shirt'}</DialogTitle>
                              <DialogDescription>{item.extra_item.name}</DialogDescription>
                            </DialogHeader>
                            <TShirtTypeForm
                              initial={{
                                extra_item: {
                                  name: item.extra_item.name,
                                  name_it: item.extra_item.name_it,
                                  name_en: item.extra_item.name_en,
                                  value: item.extra_item.value,
                                  expiration_date: item.extra_item.expiration_date.slice(0, 10),
                                },
                                size: item.size,
                                gender: item.gender,
                                color: item.color,
                              }}
                              onSubmit={handleUpdate}
                              onCancel={() => setEditing(null)}
                            />
                          </DialogContent>
                        </Dialog>

                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-red-600 hover:text-red-700"
                          disabled={deletingId === item.id}
                          onClick={() => handleDelete(item.id)}
                        >
                          {deletingId === item.id
                            ? <Loader2 className="size-4 animate-spin" />
                            : <Trash2 className="size-4" />}
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>

            {totalPages > 1 && (
              <div className="flex items-center justify-between mt-4">
                <p className="text-sm text-muted-foreground">
                  {language === 'it' ? `Pagina ${page} di ${totalPages}` : `Page ${page} of ${totalPages}`}
                </p>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>
                    <ChevronLeft className="size-4" />
                  </Button>
                  <Button size="sm" variant="outline" disabled={page >= totalPages} onClick={() => setPage(p => p + 1)}>
                    <ChevronRight className="size-4" />
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
