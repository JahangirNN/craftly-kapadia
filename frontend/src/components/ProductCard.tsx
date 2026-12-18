import { Code2, ExternalLink } from 'lucide-react';
import { formatInr } from '../services/catalogService';
import type { CatalogProduct } from '../types/catalog';

interface ProductCardProps {
  product: CatalogProduct;
  onInspect: (product: CatalogProduct) => void;
}

function StockBadge({ inStock, label }: { inStock: boolean | null; label: string }) {
  if (inStock === true) {
    return (
      <span className="inline-flex items-center rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300 ring-1 ring-emerald-500/30 sm:px-2 sm:text-[11px]">
        {label}: In
      </span>
    );
  }
  if (inStock === false) {
    return (
      <span className="inline-flex items-center rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-300 ring-1 ring-rose-500/30 sm:px-2 sm:text-[11px]">
        {label}: Out
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded bg-slate-700/40 px-1.5 py-0.5 text-[10px] font-medium text-slate-400 ring-1 ring-slate-700 sm:px-2 sm:text-[11px]">
      {label}: —
    </span>
  );
}

export function ProductCard({ product, onInspect }: ProductCardProps) {
  const single = product.single_tier;
  const bulk = product.bulk_tier;

  return (
    <article className="flex flex-col overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/75 transition hover:border-slate-700">
      {/* Image */}
      <button
        type="button"
        onClick={() => onInspect(product)}
        className="relative aspect-square w-full overflow-hidden bg-slate-950 text-left sm:aspect-[4/3]"
      >
        {product.image ? (
          <img
            src={product.image}
            alt={product.title}
            loading="lazy"
            className="h-full w-full object-cover"
          />
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-slate-600">
            No Image
          </div>
        )}
        <div className="absolute left-1.5 top-1.5 right-1.5 flex flex-wrap gap-1 sm:left-2 sm:top-2">
          {product.delisted && (
            <span className="rounded bg-rose-600/90 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-white sm:text-[10px]">
              Delisted
            </span>
          )}
          {product.category && (
            <span className="max-w-full truncate rounded bg-slate-950/85 px-1.5 py-0.5 text-[9px] font-medium text-amber-300 backdrop-blur-sm sm:px-2 sm:text-[10px]">
              {product.category}
            </span>
          )}
        </div>
      </button>

      {/* Body */}
      <div className="flex flex-1 flex-col p-2.5 sm:p-3.5">
        <button
          type="button"
          onClick={() => onInspect(product)}
          className="text-left"
        >
          <h2 className="line-clamp-2 text-xs font-semibold leading-snug text-white sm:text-sm">
            {product.title}
          </h2>
        </button>

        <p className="mt-1 truncate text-[10px] text-slate-400 sm:text-xs">
          SKU: <span className="font-mono text-slate-300">{product.source_sku || '—'}</span>
        </p>

        {product.description && (
          <p className="mt-1 hidden line-clamp-2 text-xs leading-relaxed text-slate-400 sm:block">
            {product.description}
          </p>
        )}

        {/* Side-by-side Single vs Bulk pricing */}
        <div className="mt-2 grid grid-cols-2 gap-1.5 rounded-lg border border-slate-800 bg-slate-950/80 p-2 text-[11px] sm:mt-3 sm:gap-2 sm:p-2.5 sm:text-xs">
          <div className="min-w-0">
            <div className="truncate text-[9px] uppercase tracking-wider text-slate-400 sm:text-[10px]">
              Single
            </div>
            <div className="mt-0.5 truncate text-xs font-bold text-slate-100 sm:text-sm">
              {formatInr(single?.price)}
            </div>
            {single?.compare_at_price && single.compare_at_price > (single.price ?? 0) && (
              <div className="truncate text-[10px] text-slate-500 line-through sm:text-[11px]">
                {formatInr(single.compare_at_price)}
              </div>
            )}
          </div>

          <div className="min-w-0 border-l border-slate-800 pl-1.5 sm:pl-2.5">
            <div className="truncate text-[9px] uppercase tracking-wider text-amber-400 sm:text-[10px]">
              Bulk {bulk ? `(${bulk.pack_qty})` : ''}
            </div>
            <div className="mt-0.5 truncate text-xs font-bold text-amber-300 sm:text-sm">
              {formatInr(bulk?.price)}
            </div>
            <div className="truncate text-[10px] text-slate-400 sm:text-[11px]">
              {bulk?.unit_price != null ? `${formatInr(bulk.unit_price)}/pc` : '—'}
            </div>
          </div>
        </div>

        {/* Stock badges */}
        <div className="mt-2 flex flex-wrap gap-1 sm:mt-2.5 sm:gap-1.5">
          <StockBadge inStock={product.single_in_stock} label="Single" />
          <StockBadge inStock={product.bulk_in_stock} label="Bulk" />
        </div>

        {/* Actions */}
        <div className="mt-auto flex items-center gap-1.5 pt-2.5 sm:gap-2 sm:pt-3">
          <button
            type="button"
            onClick={() => onInspect(product)}
            className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-2 py-1.5 text-[11px] font-medium text-slate-200 transition hover:bg-slate-800 hover:text-white sm:text-xs"
          >
            <Code2 className="h-3.5 w-3.5" />
            <span>Details</span>
          </button>
          <a
            href={product.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center justify-center gap-1 rounded-lg bg-amber-500/15 px-2 py-1.5 text-[11px] font-medium text-amber-300 ring-1 ring-amber-500/30 transition hover:bg-amber-500/25 sm:px-2.5 sm:text-xs"
          >
            <span>Site</span>
            <ExternalLink className="h-3 w-3" />
          </a>
        </div>
      </div>
    </article>
  );
}
