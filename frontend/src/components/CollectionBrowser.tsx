import { useMemo, useState } from 'react';
import { ChevronRight, FolderOpen, Layers, Search, X } from 'lucide-react';
import type { CollectionSummary, SubcollectionSummary } from '../types/catalog';

interface CollectionPillStripProps {
  collections: CollectionSummary[];
  subcollections: SubcollectionSummary[];
  selectedCollection: string;
  selectedSubcollection: string;
  totalProducts: number;
  onSelectCollection: (handle: string) => void;
  onSelectSubcollection: (handle: string) => void;
  onOpenDrawer: () => void;
}

export function CollectionPillStrip({
  collections,
  subcollections,
  selectedCollection,
  selectedSubcollection,
  totalProducts,
  onSelectCollection,
  onSelectSubcollection,
  onOpenDrawer,
}: CollectionPillStripProps) {
  const childSubs = useMemo(() => {
    if (selectedCollection === 'ALL') return [];
    return subcollections.filter((s) => s.parent === selectedCollection);
  }, [subcollections, selectedCollection]);

  return (
    <nav className="border-b border-slate-800/80 bg-slate-950/70">
      <div className="mx-auto max-w-7xl px-3 py-2 sm:px-4">
        {/* Primary Collection Pills */}
        <div className="no-scrollbar flex items-center gap-1.5 overflow-x-auto pb-1">
          <button
            type="button"
            onClick={onOpenDrawer}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-700/80 bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-amber-300 hover:border-amber-500/50"
          >
            <Layers className="h-3.5 w-3.5" />
            <span>All ({collections.length})</span>
          </button>

          <button
            type="button"
            onClick={() => onSelectCollection('ALL')}
            className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              selectedCollection === 'ALL'
                ? 'bg-amber-500 text-slate-950'
                : 'border border-slate-800 bg-slate-900/90 text-slate-300 hover:border-slate-700 hover:text-white'
            }`}
          >
            <span>All Items</span>
            <span
              className={`rounded-full px-1.5 text-[10px] ${
                selectedCollection === 'ALL'
                  ? 'bg-slate-950/20 text-slate-950'
                  : 'bg-slate-800 text-slate-400'
              }`}
            >
              {totalProducts.toLocaleString()}
            </span>
          </button>

          {collections.map((c) => {
            const active = selectedCollection === c.handle;
            return (
              <button
                key={c.handle}
                type="button"
                onClick={() => onSelectCollection(c.handle)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  active
                    ? 'bg-amber-500 text-slate-950'
                    : 'border border-slate-800 bg-slate-900/90 text-slate-300 hover:border-slate-700 hover:text-white'
                }`}
              >
                <span>{c.title}</span>
                <span
                  className={`rounded-full px-1.5 text-[10px] ${
                    active ? 'bg-slate-950/20 text-slate-950' : 'bg-slate-800 text-slate-400'
                  }`}
                >
                  {c.count}
                </span>
              </button>
            );
          })}
        </div>

        {/* Sub-Collection Pills when a Primary Collection has subcollections */}
        {childSubs.length > 0 && (
          <div className="no-scrollbar mt-1.5 flex items-center gap-1.5 overflow-x-auto border-t border-slate-800/70 pt-2">
            <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              Sub:
            </span>
            <button
              type="button"
              onClick={() => onSelectSubcollection('ALL')}
              className={`shrink-0 rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                selectedSubcollection === 'ALL'
                  ? 'bg-slate-200 text-slate-950'
                  : 'bg-slate-900 text-slate-300 hover:bg-slate-800'
              }`}
            >
              All {selectedCollection}
            </button>
            {childSubs.map((s) => {
              const active = selectedSubcollection === s.handle;
              return (
                <button
                  key={`${s.parent}::${s.handle}`}
                  type="button"
                  onClick={() => onSelectSubcollection(s.handle)}
                  className={`inline-flex shrink-0 items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                    active
                      ? 'bg-sky-400 text-slate-950'
                      : 'border border-slate-800 bg-slate-900 text-slate-300 hover:border-slate-700 hover:text-white'
                  }`}
                >
                  <span>{s.title}</span>
                  <span className="text-[10px] opacity-75">({s.count})</span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </nav>
  );
}

interface CollectionsGridProps {
  collections: CollectionSummary[];
  subcollections: SubcollectionSummary[];
  onOpenCollection: (handle: string, subHandle?: string) => void;
}

export function CollectionsGrid({
  collections,
  subcollections,
  onOpenCollection,
}: CollectionsGridProps) {
  const [query, setQuery] = useState('');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return collections;
    return collections.filter((c) => c.title.toLowerCase().includes(q));
  }, [collections, query]);

  const subsByParent = useMemo(() => {
    const map: Record<string, SubcollectionSummary[]> = {};
    for (const s of subcollections) {
      if (!map[s.parent]) map[s.parent] = [];
      map[s.parent].push(s);
    }
    return map;
  }, [subcollections]);

  return (
    <section className="mx-auto max-w-7xl px-3 py-4 sm:px-4 sm:py-6">
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-base font-bold text-white sm:text-lg">
            Craft Collections ({filtered.length})
          </h2>
          <p className="text-xs text-slate-400">
            Tap any collection card or sub-category tag to view its products
          </p>
        </div>
        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter collections..."
            className="w-full rounded-lg border border-slate-700/80 bg-slate-900 py-2 pl-9 pr-8 text-sm text-white placeholder-slate-500 focus:border-amber-500 focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label="Clear collection search"
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 sm:gap-4 lg:grid-cols-4">
        {filtered.map((col) => {
          const subs = subsByParent[col.handle] || [];
          return (
            <div
              key={col.handle}
              className="group flex flex-col overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/75 transition hover:border-amber-500/50"
            >
              <button
                type="button"
                onClick={() => onOpenCollection(col.handle)}
                className="flex flex-1 flex-col text-left"
              >
                <div className="relative aspect-[4/3] w-full overflow-hidden bg-slate-950">
                  {col.image ? (
                    <img
                      src={col.image}
                      alt={col.title}
                      loading="lazy"
                      className="h-full w-full object-cover transition duration-300 group-hover:scale-105"
                    />
                  ) : (
                    <div className="flex h-full items-center justify-center text-slate-600">
                      <FolderOpen className="h-8 w-8" />
                    </div>
                  )}
                  <div className="absolute inset-0 bg-gradient-to-t from-slate-950/90 via-slate-950/20 to-transparent" />
                  <div className="absolute bottom-2 left-2.5 right-2.5 flex items-end justify-between gap-1">
                    <span className="line-clamp-2 text-xs font-bold text-white sm:text-sm">
                      {col.title}
                    </span>
                    <ChevronRight className="h-4 w-4 shrink-0 text-amber-400" />
                  </div>
                </div>

                <div className="flex w-full items-center justify-between gap-1.5 px-3 py-2 text-[11px]">
                  <span className="font-semibold text-slate-200">
                    {col.count.toLocaleString()} items
                  </span>
                  {col.bulk_in_stock_count !== undefined && (
                    <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-medium text-emerald-300">
                      {col.bulk_in_stock_count.toLocaleString()} bulk in
                    </span>
                  )}
                </div>
              </button>

              {subs.length > 0 && (
                <div className="flex flex-wrap gap-1 border-t border-slate-800/80 px-2.5 py-2">
                  {subs.slice(0, 4).map((s) => (
                    <button
                      key={`${col.handle}::${s.handle}`}
                      type="button"
                      onClick={() => onOpenCollection(col.handle, s.handle)}
                      className="rounded bg-slate-950 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-amber-500/20 hover:text-amber-300"
                    >
                      {s.title} ({s.count})
                    </button>
                  ))}
                  {subs.length > 4 && (
                    <span className="px-1 py-0.5 text-[10px] text-slate-500">
                      +{subs.length - 4} more
                    </span>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

interface CollectionDrawerProps {
  open: boolean;
  collections: CollectionSummary[];
  subcollections: SubcollectionSummary[];
  selectedCollection: string;
  selectedSubcollection: string;
  totalProducts: number;
  onSelect: (collectionHandle: string, subHandle?: string) => void;
  onClose: () => void;
}

export function CollectionDrawer({
  open,
  collections,
  subcollections,
  selectedCollection,
  selectedSubcollection,
  totalProducts,
  onSelect,
  onClose,
}: CollectionDrawerProps) {
  const [query, setQuery] = useState('');

  const filteredCols = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return collections;
    return collections.filter(
      (c) =>
        c.title.toLowerCase().includes(q) ||
        subcollections.some(
          (s) => s.parent === c.handle && s.title.toLowerCase().includes(q),
        ),
    );
  }, [collections, subcollections, query]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex bg-black/75 backdrop-blur-sm" onClick={onClose}>
      <aside
        className="flex h-full w-80 max-w-[88vw] flex-col border-r border-slate-800 bg-slate-950 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-bold text-white">Collections ({collections.length})</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close collections menu"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="border-b border-slate-800 p-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search collections..."
              className="w-full rounded-lg border border-slate-700 bg-slate-900 py-2 pl-9 pr-3 text-sm text-white placeholder-slate-500 focus:border-amber-500 focus:outline-none"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-2">
          <button
            type="button"
            onClick={() => {
              onSelect('ALL');
              onClose();
            }}
            className={`mb-1 flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-xs font-semibold ${
              selectedCollection === 'ALL'
                ? 'bg-amber-500 text-slate-950'
                : 'text-slate-200 hover:bg-slate-900'
            }`}
          >
            <span>All Collections</span>
            <span className="rounded-full bg-black/20 px-2 py-0.5 text-[11px]">
              {totalProducts.toLocaleString()}
            </span>
          </button>

          {filteredCols.map((c) => {
            const active = selectedCollection === c.handle;
            const subs = subcollections.filter((s) => s.parent === c.handle);
            return (
              <div key={c.handle} className="mb-1">
                <button
                  type="button"
                  onClick={() => {
                    onSelect(c.handle);
                    onClose();
                  }}
                  className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-xs font-semibold ${
                    active
                      ? 'bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40'
                      : 'text-slate-200 hover:bg-slate-900'
                  }`}
                >
                  <span className="truncate pr-2">{c.title}</span>
                  <span className="shrink-0 rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                    {c.count}
                  </span>
                </button>

                {subs.length > 0 && (active || query.trim().length > 0) && (
                  <div className="ml-3 mt-1 space-y-0.5 border-l border-slate-800 pl-2">
                    {subs.map((s) => (
                      <button
                        key={`${c.handle}::${s.handle}`}
                        type="button"
                        onClick={() => {
                          onSelect(c.handle, s.handle);
                          onClose();
                        }}
                        className={`flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[11px] ${
                          selectedSubcollection === s.handle && active
                            ? 'bg-sky-500/20 text-sky-300'
                            : 'text-slate-400 hover:bg-slate-900 hover:text-slate-200'
                        }`}
                      >
                        <span className="truncate pr-2">{s.title}</span>
                        <span className="shrink-0 text-[10px] opacity-75">{s.count}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </aside>
    </div>
  );
}
