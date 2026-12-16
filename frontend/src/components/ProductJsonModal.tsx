import { useState } from 'react';
import { Check, Copy, ExternalLink, X } from 'lucide-react';
import type { CatalogProduct } from '../types/catalog';

interface ProductJsonModalProps {
  product: CatalogProduct | null;
  onClose: () => void;
}

export function ProductJsonModal({ product, onClose }: ProductJsonModalProps) {
  const [copied, setCopied] = useState(false);

  if (!product) {
    return null;
  }

  const rawJson = JSON.stringify(product, null, 2);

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
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
          <div className="min-w-0 pr-4">
            <h3 className="truncate text-sm font-semibold text-white">{product.title}</h3>
            <p className="truncate text-xs text-slate-400">{product.handle}</p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? 'Copied' : 'Copy'}
            </button>
            <a
              href={product.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-lg bg-amber-500/20 px-2.5 py-1.5 text-xs text-amber-300 hover:bg-amber-500/30"
            >
              Open Site
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close modal"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-auto bg-slate-950">
          <div className="border-b border-slate-800 bg-slate-900/50 p-4">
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

          <div className="p-4">
            <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Raw JSON
            </h4>
            <pre className="overflow-x-auto text-xs leading-relaxed text-emerald-300">
              {rawJson}
            </pre>
          </div>
        </div>
      </div>
    </div>
  );
}
