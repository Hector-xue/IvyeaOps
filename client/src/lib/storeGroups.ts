/**
 * 店铺分组：把扁平的店铺清单（领星叫 seller，一行 = 一个卖家账号在一个站点）整理成
 * 「店铺（卖家账号）→ 站点」两层，接了多个领星账号时最外层再带上账号名。
 *
 * 维护者要的是「真正的多店铺，不是一个店铺多个站点」：以前所有选择器是一长串
 * 「欧洲-UK / 欧洲-DE / 日本-JP …」，看不出哪些是同一家店。
 *
 * 字段来源（后端 core/marketplaces.store_meta 与 store_accounts.tag_sellers）：
 *   account_name / group_name  卖家账号名（领星的「欧洲」「日本」）
 *   erp_account_name / erp_name  ERP 账号名（只有多个领星账号时才有区分意义）
 * 老数据没有这些字段时，按领星的命名习惯「账号名-站点」从店名里拆。
 */

export type StoreLike = {
  sid: number | string;
  name?: string;
  store?: string;
  account_name?: string;
  group_name?: string;
  erp_account_name?: string;
  erp_name?: string;
  country?: string;
  marketplace?: string;
};

export type StoreParts = { group: string; site: string; erp: string };

export function storeParts(s: StoreLike): StoreParts {
  const name = String(s.name ?? s.store ?? s.sid ?? "");
  const erp = String(s.erp_account_name ?? s.erp_name ?? "");
  let group = String(s.account_name ?? s.group_name ?? "");
  let site = name;
  if (group && name.startsWith(group)) {
    site = name.slice(group.length).replace(/^[-_\s·]+/, "") || name;
  } else if (!group) {
    const m = name.match(/^(.+?)[-_ ]([A-Za-z]{2})$/);
    if (m) { group = m[1]; site = m[2].toUpperCase(); }
  }
  return { group: group || name, site, erp };
}

/**
 * 给 Select / MultiSelect 用的选项：按组排好序、带 group。
 * 只有一个 ERP 账号时组名就是卖家账号名；多个时写成「账号 · 卖家账号」。
 */
export function groupedStoreOptions<V extends string | number>(
  stores: StoreLike[], toValue: (s: StoreLike) => V, sub?: (s: StoreLike) => string | undefined,
): { value: V; label: string; group?: string; sub?: string }[] {
  const parts = stores.map((s) => ({ s, p: storeParts(s) }));
  const erps = new Set(parts.map(({ p }) => p.erp).filter(Boolean));
  const multiErp = erps.size > 1;
  const groups = new Set(parts.map(({ p }) => (multiErp ? `${p.erp}·${p.group}` : p.group)));
  // 每组只有一个站点、而且组数等于店铺数：分组只会把清单拉长一倍，不分
  const useGroups = stores.length > 1 && groups.size < stores.length;
  const rows = parts.map(({ s, p }) => ({
    value: toValue(s),
    label: useGroups ? p.site : String(s.name ?? s.store ?? s.sid),
    group: useGroups ? (multiErp && p.erp ? `${p.erp} · ${p.group}` : p.group) : undefined,
    sub: sub?.(s),
  }));
  if (useGroups) rows.sort((a, b) => (a.group || "").localeCompare(b.group || "", "zh") || a.label.localeCompare(b.label));
  return rows;
}

/** 选择器按钮上的名字：多 ERP 账号时带上账号名，免得两家公司的「欧洲-UK」分不清。 */
export function storeDisplayName(s: StoreLike, all: StoreLike[]): string {
  const p = storeParts(s);
  const erps = new Set(all.map((x) => storeParts(x).erp).filter(Boolean));
  const base = String(s.name ?? s.store ?? s.sid);
  return erps.size > 1 && p.erp ? `${p.erp} · ${base}` : base;
}
