import { ArrowUpDown, Search, X } from 'lucide-react';
import type { CatalogFilterState, SortOption, StockFilter } from '../types/catalog';

interface FilterBarProps {
  filters: CatalogFilterState;
  onChange: (next: CatalogFilterState) => void;
  onResetAll: () => void;
}

const STOCK_OPTIONS: { value: StockFilter; label: string; shortLabel: string }[] = [
  { value: 'all', label: 'All Stock', shortLabel: 'All' },
  { value: 'bulk_in_stock', label: 'Bulk In Stock', shortLabel: 'Bulk In' },
  { value: 'single_in_stock', label: 'Single In Stock', shortLabel: 'Single In' },
  { value: 'out_of_stock', label: 'Out of Stock', shortLabel: 'Out' },
];

export function FilterBar({ filters, onChange, onResetAll }: FilterBarProps) {
  const hasActiveFilters =
    filters.search.trim().length > 0 ||
    filters.collection !== 'ALL' ||
    filters.subcollection !== 'ALL' ||
    filters.stockFilter !== 'all';

  return (
    <section className="mx-auto max-w-7xl px-3 pt-3 sm:px-4 sm:pt-4">
      <div className="flex flex-col gap-2.5 rounded-xl border border-slate-800 bg-slate-900/70 p-3 sm:p-3.5">
        {/* Search + Sort Row */}
        <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={filters.search}
              onChange={(e) => onChange({ ...filters, search: e.target.value })}
              placeholder="Search Title, SKU, Description, Tag..."
              className="w-full rounded-lg border border-slate-700/80 bg-slate-950 py-2 pl-9 pr-8 text-sm text-white placeholder-slate-500 focus:border-amber-500 focus:outline-none focus:ring-1 focus:ring-amber-500"
            />
            {filters.search && (
              <button
                type="button"
                onClick={() => onChange({ ...filters, search: '' })}
                aria-label="Clear search"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <div className="relative sm:w-52">
            <ArrowUpDown className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <select
              value={filters.sortBy}
              onChange={(e) => onChange({ ...filters, sortBy: e.target.value as SortOption })}
              aria-label="Sort products"
              className="w-full appearance-none rounded-lg border border-slate-700/80 bg-slate-950 py-2 pl-9 pr-4 text-sm text-white focus:border-amber-500 focus:outline-none focus:ring-1 focus:ring-amber-500"
            >
              <option value="title_asc">Title A–Z</option>
              <option value="bulk_price_asc">Bulk Price: Low–High</option>
              <option value="bulk_price_desc">Bulk Price: High–Low</option>
              <option value="unit_price_asc">Unit Price: Low–High</option>
              <option value="recently_verified">Recently Verified</option>
            </select>
          </div>
        </div>

        {/* Stock Pills + Active Chips */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1">
            {STOCK_OPTIONS.map((opt) => {
              const active = filters.stockFilter === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => onChange({ ...filters, stockFilter: opt.value })}
                  className={`rounded-md px-2.5 py-1 text-xs font-semibold transition ${
                    active
                      ? opt.value === 'bulk_in_stock'
                        ? 'bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40'
                        : opt.value === 'single_in_stock'
                          ? 'bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/40'
                          : opt.value === 'out_of_stock'
                            ? 'bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40'
                            : 'bg-slate-800 text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <span className="sm:hidden">{opt.shortLabel}</span>
                  <span className="hidden sm:inline">{opt.label}</span>
                </button>
              );
            })}
          </div>

          {hasActiveFilters && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              {filters.collection !== 'ALL' && (
                <button
                  type="button"
                  onClick={() => onChange({ ...filters, collection: 'ALL', subcollection: 'ALL' })}
                  className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-300"
                >
                  <span>{filters.collection}</span>
                  <X className="h-3 w-3" />
                </button>
              )}
              {filters.subcollection !== 'ALL' && (
                <button
                  type="button"
                  onClick={() => onChange({ ...filters, subcollection: 'ALL' })}
                  className="inline-flex items-center gap-1 rounded-full border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-300"
                >
                  <span>{filters.subcollection}</span>
                  <X className="h-3 w-3" />
                </button>
              )}
              <button
                type="button"
                onClick={onResetAll}
                className="rounded-lg px-2 py-1 text-[11px] font-medium text-slate-400 underline-offset-2 hover:text-white hover:underline"
              >
                Clear all
              </button>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
