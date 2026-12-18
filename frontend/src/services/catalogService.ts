import type { CatalogFilterState, CatalogMeta, CatalogProduct } from '../types/catalog';

export async function loadCatalogData(): Promise<{
  products: CatalogProduct[];
  meta: CatalogMeta;
}> {
  const [catalogRes, metaRes] = await Promise.all([
    fetch('./data/catalog.json', { cache: 'no-cache' }),
    fetch('./data/meta.json', { cache: 'no-cache' }),
  ]);

  if (!catalogRes.ok) {
    throw new Error(`Failed to load catalog.json (HTTP ${catalogRes.status})`);
  }
  if (!metaRes.ok) {
    throw new Error(`Failed to load meta.json (HTTP ${metaRes.status})`);
  }

  const products: CatalogProduct[] = await catalogRes.json();
  const meta: CatalogMeta = await metaRes.json();
  return { products, meta };
}

export function filterAndSortProducts(
  products: CatalogProduct[],
  filters: CatalogFilterState,
): CatalogProduct[] {
  const query = filters.search.trim().toLowerCase();
  const col = filters.collection;
  const sub = filters.subcollection;

  const filtered = products.filter((p) => {
    switch (filters.stockFilter) {
      case 'bulk_in_stock':
        if (p.bulk_in_stock !== true) return false;
        break;
      case 'single_in_stock':
        if (p.single_in_stock !== true) return false;
        break;
      case 'out_of_stock':
        if (p.bulk_in_stock === true || p.single_in_stock === true) return false;
        break;
      case 'all':
      default:
        break;
    }

    if (col !== 'ALL') {
      const cat = p.category || '';
      if (cat !== col && !p.collections.includes(col) && p.product_type !== col) {
        return false;
      }
    }

    if (sub !== 'ALL') {
      if ((p.subcollection || p.product_type || '') !== sub) {
        return false;
      }
    }

    if (!query) {
      return true;
    }

    if (p.title.toLowerCase().includes(query) || p.handle.toLowerCase().includes(query)) {
      return true;
    }
    if ((p.category || '').toLowerCase().includes(query) || (p.subcollection || '').toLowerCase().includes(query)) {
      return true;
    }
    if (p.source_sku.toLowerCase().includes(query)) {
      return true;
    }
    if (p.single_tier?.sku?.toLowerCase().includes(query)) {
      return true;
    }
    if (p.bulk_tier?.sku?.toLowerCase().includes(query)) {
      return true;
    }
    if (p.tags.some((t) => t.toLowerCase().includes(query))) {
      return true;
    }
    if ((p.description || '').toLowerCase().includes(query)) {
      return true;
    }
    return false;
  });

  const sorted = [...filtered];
  sorted.sort((a, b) => {
    switch (filters.sortBy) {
      case 'bulk_price_asc': {
        const pa = a.bulk_tier?.price ?? Number.POSITIVE_INFINITY;
        const pb = b.bulk_tier?.price ?? Number.POSITIVE_INFINITY;
        return pa - pb;
      }
      case 'bulk_price_desc': {
        const pa = a.bulk_tier?.price ?? -1;
        const pb = b.bulk_tier?.price ?? -1;
        return pb - pa;
      }
      case 'unit_price_asc': {
        const ua = a.bulk_tier?.unit_price ?? a.single_tier?.price ?? Number.POSITIVE_INFINITY;
        const ub = b.bulk_tier?.unit_price ?? b.single_tier?.price ?? Number.POSITIVE_INFINITY;
        return ua - ub;
      }
      case 'recently_verified': {
        const ta = a.last_verified_at ? Date.parse(a.last_verified_at) : 0;
        const tb = b.last_verified_at ? Date.parse(b.last_verified_at) : 0;
        return tb - ta;
      }
      case 'title_asc':
      default:
        return a.title.localeCompare(b.title);
    }
  });

  return sorted;
}

export function formatInr(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return '—';
  }
  return `₹${amount.toLocaleString('en-IN', {
    minimumFractionDigits: amount % 1 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  })}`;
}
