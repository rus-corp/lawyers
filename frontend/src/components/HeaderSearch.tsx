'use client';

import { useEffect, useState } from 'react';
import CatalogSearch from './CatalogSearch';
import type { SearchItem } from '@/lib/types';

let pending: Promise<SearchItem[]> | null = null;

// Loaded once per visit and only when someone opens the search.
function loadIndex(): Promise<SearchItem[]> {
  pending ??= fetch('/search-index.json')
    .then(response => (response.ok ? (response.json() as Promise<SearchItem[]>) : []))
    .catch(() => {
      pending = null;
      return [];
    });
  return pending;
}

export function SearchToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      data-cursor="pointer"
      aria-label={open ? 'Закрыть поиск' : 'Поиск по документам'}
      aria-expanded={open}
      onClick={onToggle}
      className="flex h-8 w-8 items-center justify-center rounded-full border border-graphite/15 text-graphite transition-colors hover:border-cobalt hover:text-cobalt"
    >
      {open ? (
        <span aria-hidden="true" className="text-[18px] leading-none">×</span>
      ) : (
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="6.5" cy="6.5" r="4.5" stroke="currentColor" strokeWidth="1.6" />
          <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      )}
    </button>
  );
}

export default function HeaderSearch({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<SearchItem[] | null>(null);

  useEffect(() => {
    let active = true;
    loadIndex().then(index => active && setItems(index));
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="basis-full border-t border-graphite/10 py-3 md:py-4">
      <CatalogSearch
        items={items ?? []}
        placeholder={items ? 'Найти документ — брачный договор, алименты, аренда...' : 'Загружаем каталог…'}
        autoFocus
      />
    </div>
  );
}
