export interface TierInfo {
  variant_id: number | string | null;
  title: string | null;
  sku: string;
  price: number | null;
  compare_at_price: number | null;
  pack_qty: number;
  unit_price: number | null;
  in_stock: boolean | null;
}

export interface CatalogProduct {
  id: string;
  handle: string;
  title: string;
  vendor: string;
  product_type: string;
  source_sku: string;
  tags: string[];
  collections: string[];
  image: string;
  url: string;
  description: string;
  single_tier: TierInfo | null;
  bulk_tier: TierInfo | null;
  bulk_tiers: TierInfo[];
  single_in_stock: boolean | null;
  bulk_in_stock: boolean | null;
  availability: 'in_stock' | 'out_of_stock' | 'unknown';
  delisted: boolean;
  last_verified_at: string | null;
  updated_at: string | null;
}

export interface CollectionSummary {
  handle: string;
  title: string;
  count: number;
}

export interface CatalogMeta {
  store: string;
  exported_at: string;
  total_products: number;
  bulk_in_stock_count: number;
  single_in_stock_count: number;
  verified_count: number;
  with_description_count?: number;
  total_collections: number;
  collections: CollectionSummary[];
}

export type SortOption =
  | 'title_asc'
  | 'bulk_price_asc'
  | 'bulk_price_desc'
  | 'unit_price_asc'
  | 'recently_verified';

export interface CatalogFilterState {
  search: string;
  collection: string;
  bulkInStockOnly: boolean;
  sortBy: SortOption;
}
