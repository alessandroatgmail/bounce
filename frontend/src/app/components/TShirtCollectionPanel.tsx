import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useLanguage } from '../contexts/LanguageContext';
import { useTShirtCollections } from '../hooks/useTShirtCollections';
import type { AdminEventItem } from '../hooks/useAdminEventsPaginated';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from './ui/card';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table';
import { Input } from './ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Badge } from './ui/badge';
import { Checkbox } from './ui/checkbox';
import { EventPickerInput } from './EventPickerInput';
import {
  Pagination,
  PaginationContent,
  PaginationItem,
  PaginationPrevious,
  PaginationNext,
  PaginationLink,
  PaginationEllipsis,
} from './ui/pagination';

const STATUS_CHOICES = [
  { value: 'received',  label_it: 'Ricevuto',  label_en: 'Received'  },
  { value: 'accepted',  label_it: 'Accettato',  label_en: 'Accepted'  },
  { value: 'confirmed', label_it: 'Confermato', label_en: 'Confirmed' },
  { value: 'payed',     label_it: 'Pagato',     label_en: 'Payed'     },
  { value: 'waiting',   label_it: 'In attesa',  label_en: 'Waiting'   },
  { value: 'approving', label_it: 'In approvazione', label_en: 'Approving' },
];

const genderLabels: Record<string, Record<'it' | 'en', string>> = {
  M: { it: 'Maschio', en: 'Male' },
  F: { it: 'Femmina', en: 'Female' },
  unisex: { it: 'Unisex', en: 'Unisex' },
};

export function TShirtCollectionPanel() {
  const { accessToken } = useAuth();
  const { language } = useLanguage();

  const [page, setPage] = useState(1);
  const [nameInput, setNameInput] = useState('');
  const [debouncedName, setDebouncedName] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [collectFilter, setCollectFilter] = useState<boolean | ''>('');
  const [selectedEvent, setSelectedEvent] = useState<AdminEventItem | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => { setDebouncedName(nameInput); setPage(1); }, 300);
    return () => clearTimeout(timer);
  }, [nameInput]);

  const handleStatusFilter = (v: string) => { setStatusFilter(v === 'all' ? '' : v); setPage(1); };
  const handleCollectFilter = (v: string) => { setCollectFilter(v === 'all' ? '' : v === 'true'); setPage(1); };
  const handleEventChange = (event: AdminEventItem | null) => { setSelectedEvent(event); setPage(1); };

  const { results, count, totalPages, loading, error, setCollected } = useTShirtCollections(
    accessToken, page,
    { name: debouncedName, status: statusFilter, collect: collectFilter, event: selectedEvent?.id ?? '' },
  );

  const goTo = (p: number) => setPage(Math.max(1, Math.min(p, totalPages)));

  const pageNumbers = (): (number | 'ellipsis')[] => {
    if (totalPages <= 7) return Array.from({ length: totalPages }, (_, i) => i + 1);
    if (page <= 4) return [1, 2, 3, 4, 5, 'ellipsis', totalPages];
    if (page >= totalPages - 3) return [1, 'ellipsis', ...Array.from({ length: 5 }, (_, i) => totalPages - 4 + i)];
    return [1, 'ellipsis', page - 1, page, page + 1, 'ellipsis', totalPages];
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>{language === 'it' ? 'Acquisti t-shirt' : 'T-shirt purchases'}</CardTitle>
        <CardDescription>
          {language === 'it'
            ? 'Chi ha acquistato una t-shirt e se è già stata ritirata'
            : 'Who bought a t-shirt and whether it has been collected'}
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-3">
          <Input
            className="w-56"
            placeholder={language === 'it' ? 'Cerca per nome...' : 'Search by name...'}
            value={nameInput}
            onChange={e => setNameInput(e.target.value)}
          />

          <Select value={statusFilter === '' ? 'all' : statusFilter} onValueChange={handleStatusFilter}>
            <SelectTrigger className="w-44">
              <SelectValue placeholder={language === 'it' ? 'Tutti gli stati' : 'All statuses'} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{language === 'it' ? 'Tutti gli stati' : 'All statuses'}</SelectItem>
              {STATUS_CHOICES.map(s => (
                <SelectItem key={s.value} value={s.value}>
                  {language === 'it' ? s.label_it : s.label_en}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select value={collectFilter === '' ? 'all' : String(collectFilter)} onValueChange={handleCollectFilter}>
            <SelectTrigger className="w-44">
              <SelectValue placeholder={language === 'it' ? 'Tutti' : 'All'} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{language === 'it' ? 'Tutti' : 'All'}</SelectItem>
              <SelectItem value="true">{language === 'it' ? 'Ritirata' : 'Collected'}</SelectItem>
              <SelectItem value="false">{language === 'it' ? 'Non ritirata' : 'Not collected'}</SelectItem>
            </SelectContent>
          </Select>

          <div className="w-56">
            <EventPickerInput
              token={accessToken}
              value={selectedEvent}
              onChange={handleEventChange}
              placeholder={language === 'it' ? 'Tutti gli eventi' : 'All events'}
            />
          </div>
        </div>

        {loading ? (
          <div className="flex justify-center py-10">
            <Loader2 className="size-6 animate-spin text-gray-400" />
          </div>
        ) : error ? (
          <p className="text-sm text-red-500 py-4">{error}</p>
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{language === 'it' ? 'Nome' : 'First name'}</TableHead>
                  <TableHead>{language === 'it' ? 'Cognome' : 'Last name'}</TableHead>
                  <TableHead>{language === 'it' ? 'T-shirt' : 'T-shirt'}</TableHead>
                  <TableHead>{language === 'it' ? 'Taglia' : 'Size'}</TableHead>
                  <TableHead>{language === 'it' ? 'Genere' : 'Gender'}</TableHead>
                  <TableHead>{language === 'it' ? 'Colore' : 'Color'}</TableHead>
                  <TableHead>{language === 'it' ? 'Stato' : 'Status'}</TableHead>
                  <TableHead>{language === 'it' ? 'Ritirata' : 'Collected'}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {results.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={8} className="text-center text-gray-400 py-8">
                      {language === 'it' ? 'Nessun acquisto trovato.' : 'No purchases found.'}
                    </TableCell>
                  </TableRow>
                ) : results.map(item => (
                  <TableRow key={item.id}>
                    <TableCell className="font-medium">{item.user.first_name}</TableCell>
                    <TableCell className="font-medium">{item.user.last_name}</TableCell>
                    <TableCell>{item.tshirt.name}</TableCell>
                    <TableCell>{item.tshirt.size}</TableCell>
                    <TableCell>{genderLabels[item.tshirt.gender]?.[language] ?? item.tshirt.gender}</TableCell>
                    <TableCell>{item.tshirt.color}</TableCell>
                    <TableCell><Badge variant="outline">{item.contribution_status}</Badge></TableCell>
                    <TableCell>
                      <Checkbox
                        checked={item.collect}
                        onCheckedChange={checked => setCollected(item.id, checked === true)}
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>

            {totalPages > 1 && (
              <div className="flex items-center justify-between pt-2">
                <p className="text-sm text-gray-500">
                  {language === 'it' ? `${count} acquisti totali` : `${count} purchases total`}
                </p>
                <Pagination>
                  <PaginationContent>
                    <PaginationItem>
                      <PaginationPrevious
                        onClick={() => goTo(page - 1)}
                        className={page === 1 ? 'pointer-events-none opacity-50' : 'cursor-pointer'}
                      />
                    </PaginationItem>

                    {pageNumbers().map((n, i) =>
                      n === 'ellipsis' ? (
                        <PaginationItem key={`ellipsis-${i}`}>
                          <PaginationEllipsis />
                        </PaginationItem>
                      ) : (
                        <PaginationItem key={n}>
                          <PaginationLink
                            isActive={n === page}
                            onClick={() => goTo(n)}
                            className="cursor-pointer"
                          >
                            {n}
                          </PaginationLink>
                        </PaginationItem>
                      )
                    )}

                    <PaginationItem>
                      <PaginationNext
                        onClick={() => goTo(page + 1)}
                        className={page === totalPages ? 'pointer-events-none opacity-50' : 'cursor-pointer'}
                      />
                    </PaginationItem>
                  </PaginationContent>
                </Pagination>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
