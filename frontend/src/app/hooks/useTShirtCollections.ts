import { useState, useEffect, useCallback } from 'react';
import { authFetch } from '../../lib/api';

const BASE = '/api/booking/tshirt-collections/';

export interface TShirtCollectionItem {
  id: number;
  user: { id: number; first_name: string; last_name: string };
  tshirt: { id: number; name: string; size: string; gender: 'M' | 'F' | 'unisex'; color: string };
  contribution_status: string;
  collect: boolean;
  date_collect: string | null;
}

export interface TShirtCollectionFilters {
  name?: string;
  status?: string;
  collect?: boolean | '';
  event?: number | '';
}

export const TSHIRT_COLLECTIONS_PAGE_SIZE = 10;

export function useTShirtCollections(
  token: string | null, page: number, filters: TShirtCollectionFilters,
) {
  const [results, setResults] = useState<TShirtCollectionItem[]>([]);
  const [count, setCount]     = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError]     = useState<string | null>(null);

  const { name = '', status = '', collect = '', event = '' } = filters;

  const fetchPage = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ page: String(page) });
      if (name)          params.set('name',   name);
      if (status)        params.set('status', status);
      if (collect !== '') params.set('collect', String(collect));
      if (event)          params.set('event',  String(event));

      const res = await authFetch(`${BASE}?${params}`, token);
      if (!res.ok) throw new Error(`${res.status}`);
      const data = await res.json();
      setResults(data.results);
      setCount(data.count);
    } catch {
      setError('Failed to load t-shirt purchases.');
    } finally {
      setLoading(false);
    }
  }, [token, page, name, status, collect, event]);

  useEffect(() => { fetchPage(); }, [fetchPage]);

  const totalPages = Math.ceil(count / TSHIRT_COLLECTIONS_PAGE_SIZE);

  const setCollected = useCallback(async (id: number, collectValue: boolean): Promise<void> => {
    if (!token) return;
    const res = await authFetch(`${BASE}${id}/`, token, {
      method: 'PATCH', body: JSON.stringify({ collect: collectValue }),
    });
    if (!res.ok) throw new Error(`${res.status}`);
    await fetchPage();
  }, [token, fetchPage]);

  return { results, count, totalPages, loading, error, refetch: fetchPage, setCollected };
}
