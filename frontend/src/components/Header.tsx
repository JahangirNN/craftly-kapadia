import { Clock, Grid2X2, LayoutGrid, Menu, PackageCheck, ShoppingBag } from 'lucide-react';
import type { CatalogMeta } from '../types/catalog';

interface HeaderProps {
  meta: CatalogMeta | null;
  filteredCount: number;
  viewMode: 'products' | 'collections';
  onViewModeChange: (mode: 'products' | 'collections') => void;
  onOpenDrawer: () => void;
}

export function Header({
  meta,
  filteredCount,
  viewMode,
  onViewModeChange,
  onOpenDrawer,
}: HeaderProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-slate-950/95 backdrop-blur-md">
      <div className="mx-auto max-w-7xl px-3 py-2.5 sm:px-4 sm:py-3">
        {/* Top Row: Brand + Mobile Drawer & View Switcher */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={onOpenDrawer}
              aria-label="Browse collections"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-800 bg-slate-900 text-slate-200 hover:border-amber-500/50 hover:text-amber-300 lg:hidden"
            >
              <Menu className="h-4 w-4" />
            </button>

            <span className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/30 sm:inline-flex">
              <ShoppingBag className="h-4 w-4" />
            </span>

            <div className="min-w-0">
              <h1 className="truncate text-sm font-bold tracking-tight text-white sm:text-lg">
                justcraftit.in Catalog
              </h1>
              <p className="hidden text-[11px] text-slate-400 sm:block">
                Single & Bulk pricing, live stock & collections explorer
              </p>
            </div>
          </div>

          {/* View Mode Toggle: Products vs Collections */}
          <div className="flex shrink-0 items-center gap-1 rounded-xl border border-slate-800 bg-slate-900 p-1">
            <button
              type="button"
              onClick={() => onViewModeChange('products')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                viewMode === 'products'
                  ? 'bg-amber-500 text-slate-950'
                  : 'text-slate-300 hover:text-white'
              }`}
            >
              <Grid2X2 className="h-3.5 w-3.5" />
              <span>Products</span>
            </button>
            <button
              type="button"
              onClick={() => onViewModeChange('collections')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                viewMode === 'collections'
                  ? 'bg-amber-500 text-slate-950'
                  : 'text-slate-300 hover:text-white'
              }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              <span>Collections</span>
              <span
                className={`rounded-full px-1.5 py-0.2 text-[10px] ${
                  viewMode === 'collections'
                    ? 'bg-slate-950/20 text-slate-950'
                    : 'bg-slate-800 text-slate-300'
                }`}
              >
                {meta?.total_collections ?? 0}
              </span>
            </button>
          </div>
        </div>

        {/* Bottom Stats Strip (horizontally scrollable on mobile) */}
        <div className="no-scrollbar mt-2 flex items-center gap-2 overflow-x-auto pb-0.5 text-[11px] sm:text-xs">
          <div className="inline-flex shrink-0 items-center gap-1 rounded-full border border-slate-800 bg-slate-900/90 px-2.5 py-1 text-slate-300">
            <span>Showing</span>
            <strong className="text-white">{filteredCount.toLocaleString()}</strong>
            <span className="text-slate-500">/</span>
            <span>{(meta?.total_products ?? 0).toLocaleString()}</span>
          </div>

          <div className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-300">
            <PackageCheck className="h-3 w-3" />
            <span>Bulk In Stock:</span>
            <strong>{(meta?.bulk_in_stock_count ?? 0).toLocaleString()}</strong>
          </div>

          <div className="inline-flex shrink-0 items-center gap-1 rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-sky-300">
            <span>Single In Stock:</span>
            <strong>{(meta?.single_in_stock_count ?? 0).toLocaleString()}</strong>
          </div>

          {meta?.exported_at && (
            <div className="inline-flex shrink-0 items-center gap-1 rounded-full border border-slate-800 bg-slate-900/90 px-2.5 py-1 text-slate-400">
              <Clock className="h-3 w-3" />
              <span>{new Date(meta.exported_at).toLocaleString()}</span>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
