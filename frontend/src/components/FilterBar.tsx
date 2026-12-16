import { Search, Filter, ArrowUpDown } from 'lucide-react';
import type { CatalogFilterState, CollectionSummary, SortOption } from '../types/catalog';

interface FilterBarProps {
  filters: CatalogFilterState;
  collections: CollectionSummary[];
  onChange: (next: CatalogFilterState) => void;
}

export function FilterBar({ filters, collections, onChange }: FilterBarProps) {
  return (
    <section className="mx-auto max-w-7xl px-4 pt-4">
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-3.5 sm:grid-cols-2 lg:grid-cols-12">
        {/* Search */}
        <div className="relative lg:col-span-5">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input
            type="text"
            value={filters.search}
            onChange={(e) => onChange({ ...filters, search: e.target.value })}
            placeholder="Search by Title, SKU, Handle, or Tag..."
            className="w-full rounded-lg border border-slate-700/80 bg-slate-950 py-2 pl-9 pr-3 text-sm text-white placeholder-slate-500 focus:border-amber-500 focus:outline-none focus:ring-1 focus:ring-amber-500"
          />
        </div>

        {/* Collection selector */}
        <div className="relative lg:col-span-3">
          <Filter className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <select
            value={filters.collection}
            onChange={(e) => onChange({ ...filters, collection: e.target.value })}
            aria-label="Filter by collection"
            className="w-full appearance-none rounded-lg border border-slate-700/80 bg-slate-950 py-2 pl-9 pr-8 text-sm text-white focus:border-amber-500 focus:outline-none focus:ring-1 focus:ring-amber-500"
          >
            <option value="ALL">All Collections ({collections.length})</option>
            {collections.map((c) => (
              <option key={c.handle} value={c.handle}>
                {c.title} ({c.count})
              </option>
            ))}
          </select>
        </div>

        {/* Sort selector */}
        <div className="relative lg:col-span-2">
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

        {/* Bulk In Stock Only toggle */}
        <div className="flex items-center lg:col-span-2">
          <label className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg border border-slate-700/80 bg-slate-950 px-3 py-2 text-sm text-slate-200 hover:border-emerald-500/50">
            <span className="truncate font-medium">Bulk In Stock Only</span>
            <input
              type="checkbox"
              checked={filters.bulkInStockOnly}
              onChange={(e) => onChange({ ...filters, bulkInStockOnly: e.target.checked })}
              className="h-4 w-4 rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-emerald-500"
            />
          </label>
        </div>
      </div>
    </section>
  );
}
