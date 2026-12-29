/** 日线、快照和归因始终取自同一份榜单。 */
import type { WebRefresh, MarketPanel } from "../../../api/dataSources";
import type { CategoryResult, MarketSeries } from "../../../api/home";

export function warehouseMarket(r: WebRefresh, panel: MarketPanel): MarketSeries {
  return {
    query: r.query || "", marketplace: r.site,
    market: panel.points || [], own: panel.own || [], competitor: panel.competitor || [],
  };
}

export function warehouseCategory(r: WebRefresh | undefined, panel: MarketPanel | undefined, exact: boolean): CategoryResult | null {
  if (!r || !panel?.category || !panel.sample?.length) return null;
  return {
    ...panel.category, query: r.query || "", marketplace: r.site, node_id: r.node_id || "", category_name: r.category_name || null,
    mode: exact ? "keyword" : "category", source: "warehouse", error: null,
    top: panel.sample.map(row => ({
      rank: row.rank, asin: row.asin, parent_asin: row.parent_asin, brand: row.brand, title: row.title,
      price: row.price, bsr: row.bsr ?? null, est_sales: row.units, revenue: row.revenue, rating: row.rating,
      review_count: row.reviews, share: row.share,
    })),
  };
}
