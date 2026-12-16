import { useEffect, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { FilterBar } from './components/FilterBar';
import { Header } from './components/Header';
import { ProductCard } from './components/ProductCard';
import { ProductJsonModal } from './components/ProductJsonModal';
import { filterAndSortProducts, loadCatalogData } from './services/catalogService';
import type { CatalogFilterState, CatalogMeta, CatalogProduct } from './types/catalog';

const PAGE_SIZE = 48;

export function App() {
  const [products, setProducts] = useState<CatalogProduct[]>([]);
  const [meta, setMeta] = useState<CatalogMeta | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedProduct, setSelectedProduct] = useState<CatalogProduct | null>(null);
  const [page, setPage] = useState(1);

  const [filters, setFilters] = useState<CatalogFilterState>({
    search: '',
    collection: 'ALL',
    bulkInStockOnly: false,
    sortBy: 'title_asc',
  });

  useEffect(() => {
    let active = true;
    loadCatalogData()
      .then(({ products: loadedProducts, meta: loadedMeta }) => {
        if (!active) return;
        setProducts(loadedProducts);
        setMeta(loadedMeta);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const filteredProducts = useMemo(
    () => filterAndSortProducts(products, filters),
    [products, filters],
  );

  const totalPages = Math.max(1, Math.ceil(filteredProducts.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const visibleProducts = useMemo(() => {
    const start = (currentPage - 1) * PAGE_SIZE;
    return filteredProducts.slice(start, start + PAGE_SIZE);
  }, [filteredProducts, currentPage]);

  const handleFilterChange = (next: CatalogFilterState) => {
    setFilters(next);
    setPage(1);
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <Header meta={meta} filteredCount={filteredProducts.length} />

      <FilterBar
        filters={filters}
        collections={meta?.collections ?? []}
        onChange={handleFilterChange}
      />

      <main className="mx-auto max-w-7xl px-4 py-6">
        {loading && (
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-12 text-center text-sm text-slate-400">
            Loading justcraftit catalog...
          </div>
        )}

        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-6 text-sm text-rose-300">
            Error loading catalog data: {error}
          </div>
        )}

        {!loading && !error && visibleProducts.length === 0 && (
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-12 text-center text-sm text-slate-400">
            No products match the active search or filters.
          </div>
        )}

        {!loading && !error && visibleProducts.length > 0 && (
          <>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {visibleProducts.map((product) => (
                <ProductCard
                  key={product.id || product.handle}
                  product={product}
                  onInspect={setSelectedProduct}
                />
              ))}
            </div>

            {totalPages > 1 && (
              <div className="mt-6 flex items-center justify-center gap-3">
                <button
                  type="button"
                  disabled={currentPage <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 disabled:opacity-40"
                >
                  <ChevronLeft className="h-4 w-4" />
                  Prev
                </button>
                <span className="text-xs text-slate-400">
                  Page <strong className="text-white">{currentPage}</strong> of{' '}
                  <strong className="text-white">{totalPages}</strong>
                </span>
                <button
                  type="button"
                  disabled={currentPage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 disabled:opacity-40"
                >
                  Next
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            )}
          </>
        )}
      </main>

      <ProductJsonModal product={selectedProduct} onClose={() => setSelectedProduct(null)} />
    </div>
  );
}

export default App;
