import { Layers, PackageCheck, ShoppingBag, Clock } from 'lucide-react';
import type { CatalogMeta } from '../types/catalog';

interface HeaderProps {
  meta: CatalogMeta | null;
  filteredCount: number;
}

export function Header({ meta, filteredCount }: HeaderProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/30">
              <ShoppingBag className="h-4 w-4" />
            </span>
            <h1 className="text-lg font-bold tracking-tight text-white sm:text-xl">
              justcraftit.in Catalog Explorer
            </h1>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Dual-tier Single vs. Bulk pricing & stock availability viewer
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="inline-flex items-center gap-1.5 rounded-full border border-slate-800 bg-slate-900/90 px-3 py-1.5 text-slate-300">
            <Layers className="h-3.5 w-3.5 text-sky-400" />
            <span>
              Showing <strong className="text-white">{filteredCount.toLocaleString()}</strong> /{' '}
              {(meta?.total_products ?? 0).toLocaleString()}
            </span>
          </div>

          <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-emerald-300">
            <PackageCheck className="h-3.5 w-3.5" />
            <span>
              Bulk In Stock: <strong>{(meta?.bulk_in_stock_count ?? 0).toLocaleString()}</strong>
            </span>
          </div>

          <div className="inline-flex items-center gap-1.5 rounded-full border border-slate-800 bg-slate-900/90 px-3 py-1.5 text-slate-300">
            <span>
              Collections: <strong className="text-white">{meta?.total_collections ?? 0}</strong>
            </span>
          </div>

          {meta?.exported_at && (
            <div className="hidden items-center gap-1.5 rounded-full border border-slate-800 bg-slate-900/90 px-3 py-1.5 text-slate-400 md:inline-flex">
              <Clock className="h-3.5 w-3.5" />
              <span>Exported {new Date(meta.exported_at).toLocaleString()}</span>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
