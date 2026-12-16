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
      <span className="inline-flex items-center rounded-md bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-300 ring-1 ring-emerald-500/30">
        {label}: In Stock
      </span>
    );
  }
  if (inStock === false) {
    return (
      <span className="inline-flex items-center rounded-md bg-rose-500/15 px-2 py-0.5 text-[11px] font-medium text-rose-300 ring-1 ring-rose-500/30">
        {label}: Out
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-md bg-slate-700/40 px-2 py-0.5 text-[11px] font-medium text-slate-400 ring-1 ring-slate-700">
      {label}: Unverified
    </span>
  );
}

export function ProductCard({ product, onInspect }: ProductCardProps) {
  const single = product.single_tier;
  const bulk = product.bulk_tier;

  return (
    <article className="flex flex-col overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/75 transition hover:border-slate-700">
      {/* Image */}
      <div className="relative aspect-[4/3] w-full overflow-hidden bg-slate-950">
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
        <div className="absolute left-2 top-2 flex flex-wrap gap-1">
          {product.delisted && (
            <span className="rounded bg-rose-600/90 px-2 py-0.5 text-[10px] font-semibold uppercase text-white">
              Delisted
            </span>
          )}
          {product.collections.slice(0, 2).map((c) => (
            <span
              key={c}
              className="rounded bg-slate-950/80 px-2 py-0.5 text-[10px] font-medium text-slate-300 backdrop-blur-sm"
            >
              {c}
            </span>
          ))}
        </div>
      </div>

      {/* Body */}
      <div className="flex flex-1 flex-col p-3.5">
        <h2 className="line-clamp-2 text-sm font-semibold leading-snug text-white">
          {product.title}
        </h2>

        <p className="mt-1 truncate text-xs text-slate-400">
          SKU: <span className="font-mono text-slate-300">{product.source_sku || '—'}</span>
        </p>

        {product.description && (
          <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-slate-400">
            {product.description}
          </p>
        )}

        {/* Side-by-side Single vs Bulk pricing */}
        <div className="mt-3 grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-950/80 p-2.5 text-xs">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-slate-400">
              Single ({single?.title || '1 Pc'})
            </div>
            <div className="mt-0.5 text-sm font-bold text-slate-100">
              {formatInr(single?.price)}
            </div>
            {single?.compare_at_price && single.compare_at_price > (single.price ?? 0) && (
              <div className="text-[11px] text-slate-500 line-through">
                {formatInr(single.compare_at_price)}
              </div>
            )}
          </div>

          <div className="border-l border-slate-800 pl-2.5">
            <div className="text-[10px] uppercase tracking-wider text-amber-400">
              Bulk ({bulk ? `${bulk.pack_qty} Pcs` : 'None'})
            </div>
            <div className="mt-0.5 text-sm font-bold text-amber-300">
              {formatInr(bulk?.price)}
            </div>
            <div className="text-[11px] text-slate-400">
              {bulk?.unit_price != null ? `${formatInr(bulk.unit_price)}/pc` : '—'}
            </div>
          </div>
        </div>

        {/* Stock badges */}
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          <StockBadge inStock={product.single_in_stock} label="Single" />
          <StockBadge inStock={product.bulk_in_stock} label="Bulk" />
        </div>

        {/* Actions */}
        <div className="mt-auto flex items-center gap-2 pt-3">
          <button
            type="button"
            onClick={() => onInspect(product)}
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-800 hover:text-white"
          >
            <Code2 className="h-3.5 w-3.5" />
            Details / JSON
          </button>
          <a
            href={product.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center justify-center gap-1 rounded-lg bg-amber-500/15 px-2.5 py-1.5 text-xs font-medium text-amber-300 ring-1 ring-amber-500/30 transition hover:bg-amber-500/25"
          >
            PDP
            <ExternalLink className="h-3 w-3" />
          </a>
        </div>
      </div>
    </article>
  );
}
