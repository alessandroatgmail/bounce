import { useState, useEffect, useCallback } from 'react';
import { authFetch } from '../../lib/api';

const BASE = '/api/booking/tshirt-types/';

export interface TShirtExtraItem {
  id: number;
  name: string;
  name_it: string;
  name_en: string;
  value: string;
  expiration_date: string;
}

export type TShirtGender = 'M' | 'F' | 'unisex';

export interface TShirtType {
  id: number;
  extra_item: TShirtExtraItem;
  size: string;
  gender: TShirtGender;
  color: string;
}

export interface TShirtTypePayload {
  extra_item: {
    name: string;
    name_it: string;
    name_en: string;
    value: string;
    expiration_date: string;
  };
  size: string;
  gender: TShirtGender | '';
  color: string;
}

export function useTShirtTypes(token: string | null) {
  const [tshirtTypes, setTShirtTypes] = useState<TShirtType[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchAll = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const res = await authFetch(BASE, token);
      if (!res.ok) throw new Error(`${res.status}`);
      setTShirtTypes(await res.json());
    } catch {
      setError('Failed to load t-shirt types.');
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { fetchAll(); }, [fetchAll]);

  const create = useCallback(async (data: TShirtTypePayload): Promise<void> => {
    if (!token) return;
    const res = await authFetch(BASE, token, { method: 'POST', body: JSON.stringify(data) });
    if (!res.ok) throw new Error(`${res.status}`);
    await fetchAll();
  }, [token, fetchAll]);

  const update = useCallback(async (id: number, data: TShirtTypePayload): Promise<void> => {
    if (!token) return;
    const res = await authFetch(`${BASE}${id}/`, token, { method: 'PUT', body: JSON.stringify(data) });
    if (!res.ok) throw new Error(`${res.status}`);
    await fetchAll();
  }, [token, fetchAll]);

  const remove = useCallback(async (id: number): Promise<void> => {
    if (!token) return;
    const res = await authFetch(`${BASE}${id}/`, token, { method: 'DELETE' });
    if (!res.ok) throw new Error(`${res.status}`);
    await fetchAll();
  }, [token, fetchAll]);

  return { tshirtTypes, loading, error, refetch: fetchAll, create, update, remove };
}
