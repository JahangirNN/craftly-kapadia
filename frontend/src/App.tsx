import { useEffect, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import {
  CollectionDrawer,
  CollectionPillStrip,
  CollectionsGrid,
} from './components/CollectionBrowser';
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
  const [viewMode, setViewMode] = useState<'products' | 'collections'>('products');
  const [drawerOpen, setDrawerOpen] = useState(false);

  const [filters, setFilters] = useState<CatalogFilterState>({
    search: '',
    collection: 'ALL',
    subcollection: 'ALL',
    stockFilter: 'all',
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

  const handleSelectCollection = (collectionHandle: string, subHandle: string = 'ALL') => {
    setFilters((prev) => ({
      ...prev,
      collection: collectionHandle,
      subcollection: subHandle,
    }));
    setViewMode('products');
    setPage(1);
  };

  const handleSelectSubcollection = (subHandle: string) => {
    setFilters((prev) => ({
      ...prev,
      subcollection: subHandle,
    }));
    setPage(1);
  };

  const handleResetAll = () => {
    setFilters({
      search: '',
      collection: 'ALL',
      subcollection: 'ALL',
      stockFilter: 'all',
      sortBy: 'title_asc',
    });
    setPage(1);
  };

  const goToPage = (nextPage: number) => {
    setPage(nextPage);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <Header
        meta={meta}
        filteredCount={filteredProducts.length}
        viewMode={viewMode}
        onViewModeChange={setViewMode}
        onOpenDrawer={() => setDrawerOpen(true)}
      />

      {!loading && !error && meta && (
        <CollectionPillStrip
          collections={meta.collections ?? []}
          subcollections={meta.subcollections ?? []}
          selectedCollection={filters.collection}
          selectedSubcollection={filters.subcollection}
          totalProducts={meta.total_products}
          onSelectCollection={(col) => handleSelectCollection(col, 'ALL')}
          onSelectSubcollection={handleSelectSubcollection}
          onOpenDrawer={() => setDrawerOpen(true)}
        />
      )}

      {viewMode === 'collections' && !loading && !error && meta ? (
        <CollectionsGrid
          collections={meta.collections ?? []}
          subcollections={meta.subcollections ?? []}
          onOpenCollection={(col, sub) => handleSelectCollection(col, sub ?? 'ALL')}
        />
      ) : (
        <>
          <FilterBar
            filters={filters}
            onChange={handleFilterChange}
            onResetAll={handleResetAll}
          />

          <main className="mx-auto max-w-7xl px-3 py-4 sm:px-4 sm:py-6">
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
                <p>No products match the active search or filters.</p>
                <button
                  type="button"
                  onClick={handleResetAll}
                  className="mt-3 rounded-lg bg-amber-500/20 px-3 py-1.5 text-xs font-semibold text-amber-300 hover:bg-amber-500/30"
                >
                  Reset Filters
                </button>
              </div>
            )}

            {!loading && !error && visibleProducts.length > 0 && (
              <>
                <div className="grid grid-cols-2 gap-2.5 sm:gap-4 md:grid-cols-3 lg:grid-cols-4">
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
                      onClick={() => goToPage(Math.max(1, currentPage - 1))}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-3.5 py-2 text-xs font-medium text-slate-200 disabled:opacity-40"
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
                      onClick={() => goToPage(Math.min(totalPages, currentPage + 1))}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-3.5 py-2 text-xs font-medium text-slate-200 disabled:opacity-40"
                    >
                      Next
                      <ChevronRight className="h-4 w-4" />
                    </button>
                  </div>
                )}
              </>
            )}
          </main>
        </>
      )}

      <CollectionDrawer
        open={drawerOpen}
        collections={meta?.collections ?? []}
        subcollections={meta?.subcollections ?? []}
        selectedCollection={filters.collection}
        selectedSubcollection={filters.subcollection}
        totalProducts={meta?.total_products ?? 0}
        onSelect={(col, sub) => handleSelectCollection(col, sub ?? 'ALL')}
        onClose={() => setDrawerOpen(false)}
      />

      <ProductJsonModal product={selectedProduct} onClose={() => setSelectedProduct(null)} />
    </div>
  );
}

export default App;
