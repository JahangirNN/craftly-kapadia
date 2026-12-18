import { useState } from 'react';
import { Check, ChevronDown, ChevronUp, Copy, ExternalLink, X } from 'lucide-react';
import { formatInr } from '../services/catalogService';
import type { CatalogProduct, TierInfo } from '../types/catalog';

interface ProductJsonModalProps {
  product: CatalogProduct | null;
  onClose: () => void;
}

export function ProductJsonModal({ product, onClose }: ProductJsonModalProps) {
  const [copied, setCopied] = useState(false);
  const [showRawJson, setShowRawJson] = useState(false);

  if (!product) {
    return null;
  }

  const rawJson = JSON.stringify(product, null, 2);
  const allTiers: TierInfo[] = [
    ...(product.single_tier ? [product.single_tier] : []),
    ...(product.bulk_tiers?.length
      ? product.bulk_tiers
      : product.bulk_tier
        ? [product.bulk_tier]
        : []),
  ];

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(rawJson);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard API unavailable
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/75 backdrop-blur-sm sm:items-center sm:p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[92vh] w-full max-w-3xl flex-col overflow-hidden rounded-t-2xl border border-slate-800 bg-slate-900 shadow-2xl sm:max-h-[88vh] sm:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start gap-3 border-b border-slate-800 px-4 py-3">
          {product.image && (
            <img
              src={product.image}
              alt={product.title}
              className="h-12 w-12 shrink-0 rounded-lg border border-slate-800 object-cover"
            />
          )}
          <div className="min-w-0 flex-1">
            <h3 className="line-clamp-2 text-sm font-semibold text-white">{product.title}</h3>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px]">
              {product.category && (
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-medium text-amber-300">
                  {product.category}
                </span>
              )}
              {product.subcollection && (
                <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                  {product.subcollection}
                </span>
              )}
              <span className="font-mono text-slate-400">{product.source_sku || product.handle}</span>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="shrink-0 rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto bg-slate-950">
          {/* Pricing & Pack Tiers */}
          <div className="border-b border-slate-800 p-4">
            <h4 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-amber-400">
              Pricing & Pack Tiers
            </h4>
            {allTiers.length > 0 ? (
              <div className="overflow-hidden rounded-lg border border-slate-800 bg-slate-900/60">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 bg-slate-900 text-[10px] uppercase text-slate-400">
                    <tr>
                      <th className="px-3 py-2">Tier</th>
                      <th className="px-3 py-2">Pack Price</th>
                      <th className="px-3 py-2">Per Pc</th>
                      <th className="px-3 py-2 text-right">Stock</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {allTiers.map((t, idx) => (
                      <tr key={`${t.variant_id ?? idx}`}>
                        <td className="px-3 py-2 font-medium text-slate-200">
                          {t.title || `${t.pack_qty} Pc`}
                        </td>
                        <td className="px-3 py-2 font-bold text-white">
                          {formatInr(t.price)}
                        </td>
                        <td className="px-3 py-2 text-slate-400">
                          {t.unit_price != null ? `${formatInr(t.unit_price)}/pc` : '—'}
                        </td>
                        <td className="px-3 py-2 text-right">
                          {t.in_stock === true ? (
                            <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                              In Stock
                            </span>
                          ) : t.in_stock === false ? (
                            <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">
                              Out
                            </span>
                          ) : (
                            <span className="text-[10px] text-slate-500">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-xs text-slate-500">No variant pricing data.</p>
            )}
          </div>

          {/* Product Description */}
          <div className="border-b border-slate-800 bg-slate-900/40 p-4">
            <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-amber-400">
              Product Description
            </h4>
            {product.description ? (
              <p className="whitespace-pre-line text-xs leading-relaxed text-slate-200">
                {product.description}
              </p>
            ) : (
              <p className="text-xs italic text-slate-500">
                No description listed on justcraftit.in.
              </p>
            )}
          </div>

          {/* Collapsible Raw JSON */}
          <div className="p-4">
            <div className="flex items-center justify-between">
              <button
                type="button"
                onClick={() => setShowRawJson((v) => !v)}
                className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400 hover:text-white"
              >
                <span>Raw JSON</span>
                {showRawJson ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? 'Copied' : 'Copy JSON'}
              </button>
            </div>
            {showRawJson && (
              <pre className="mt-2 overflow-x-auto rounded-lg border border-slate-800 bg-slate-900/70 p-3 text-xs leading-relaxed text-emerald-300">
                {rawJson}
              </pre>
            )}
          </div>
        </div>

        {/* Sticky Footer */}
        <div className="flex items-center gap-2 border-t border-slate-800 bg-slate-900 px-4 py-3">
          <a
            href={product.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-amber-500 px-4 py-2 text-xs font-bold text-slate-950 transition hover:bg-amber-400"
          >
            <span>Open on justcraftit.in</span>
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      </div>
    </div>
  );
}
