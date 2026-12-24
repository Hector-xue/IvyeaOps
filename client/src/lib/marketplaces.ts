// 单一数据源：站点/国家 列表与国旗 URL。
// 供 Market 站点选择器、各分析工具的国家选择、Listing 工作台站点选择等复用。

// 本地打包的矢量国旗（client/public/flags/*.svg，来自 flag-icons，MIT），不依赖外网 CDN。
// 只打包了亚马逊站点用得到的国家 + 欧盟旗；没有的代码请走 resolveCountry 判断后再用。
export const FLAG_CODES = new Set(["us", "ca", "mx", "br", "gb", "de", "fr", "it", "es", "nl", "se", "pl", "be", "tr", "ie",
  "ae", "sa", "eg", "in", "jp", "au", "sg", "za", "eu"]);
export const FLAG_URL = (code: string) =>
  `/flags/${code.toUpperCase() === "UK" ? "gb" : code.toLowerCase()}.svg`;

/** 国家 / 站点的中文名（按站点代码；UK 和 GB 都是英国）。 */
export const COUNTRY_NAME: Record<string, string> = {
  US: "美国", CA: "加拿大", MX: "墨西哥", BR: "巴西", UK: "英国", GB: "英国", DE: "德国", FR: "法国", IT: "意大利",
  ES: "西班牙", NL: "荷兰", SE: "瑞典", PL: "波兰", BE: "比利时", TR: "土耳其", IE: "爱尔兰", AE: "阿联酋",
  SA: "沙特阿拉伯", EG: "埃及", IN: "印度", JP: "日本", AU: "澳大利亚", SG: "新加坡", ZA: "南非", EU: "欧洲",
};
/** 站点结算货币（与后端 server/app/services/selection/fx.py 的 SITE_CURRENCY 一致）。
 *  Sorftime 给的金额一律是站点本币 —— 日本站填 1500 就是 1500 日元，不是美元。 */
export const SITE_CURRENCY: Record<string, string> = {
  US: "USD", CA: "CAD", MX: "MXN", BR: "BRL", UK: "GBP", GB: "GBP",
  DE: "EUR", FR: "EUR", IT: "EUR", ES: "EUR", NL: "EUR", BE: "EUR", IE: "EUR",
  SE: "SEK", PL: "PLN", TR: "TRY", JP: "JPY", AU: "AUD", SG: "SGD", IN: "INR",
  AE: "AED", SA: "SAR", EG: "EGP",
};
export const currencyOf = (site: string) => SITE_CURRENCY[(site || "US").toUpperCase()] || "USD";

const CODE_BY_NAME: Record<string, string> = Object.fromEntries(
  Object.entries(COUNTRY_NAME).filter(([c]) => c !== "GB").map(([c, n]) => [n, c]));
CODE_BY_NAME["沙特"] = "SA";

/**
 * 把各处拿到的「国家」统一成站点代码（UK / AE / JP …），认不出返回空串。
 * 领星给的是中文国名（英国、阿联酋），广告接口给站点代码（UK、AE），店名形如「欧洲-UK」「阿联酋-AE」。
 * 依次试：两位代码 → 中文国名 → 店名末尾的「-XX」。
 */
export function resolveCountry(...cands: (string | null | undefined)[]): string {
  for (const raw of cands) {
    const v = (raw || "").trim();
    if (!v) continue;
    const up = v.toUpperCase();
    if (/^[A-Z]{2}$/.test(up) && FLAG_CODES.has(up === "UK" ? "gb" : up.toLowerCase())) return up === "GB" ? "UK" : up;
    if (CODE_BY_NAME[v]) return CODE_BY_NAME[v];
    const m = /[-_\s·]([A-Za-z]{2})$/.exec(v);
    if (m) { const c = m[1].toUpperCase(); if (FLAG_CODES.has(c === "UK" ? "gb" : c.toLowerCase())) return c === "GB" ? "UK" : c; }
  }
  return "";
}

// 各站点 Amazon 前台域名；未收录的站点回退 .com。
const AMAZON_DOMAIN: Record<string, string> = {
  US: "www.amazon.com",
  UK: "www.amazon.co.uk",
  DE: "www.amazon.de",
  FR: "www.amazon.fr",
  CA: "www.amazon.ca",
  JP: "www.amazon.co.jp",
  ES: "www.amazon.es",
  IT: "www.amazon.it",
  MX: "www.amazon.com.mx",
  AU: "www.amazon.com.au",
};

/** ASIN 详情页链接，按站点选对国家域名。 */
export function amazonDp(asin: string, marketplace: string): string {
  return `https://${AMAZON_DOMAIN[marketplace] || AMAZON_DOMAIN.US}/dp/${asin}`;
}

/** 亚马逊按 ASIN 的老主图地址：不花数据源调用，但只有一部分商品取得到（实测约三成），
 *  取不到时回 1×1 透明图，<Thumb> 会按尺寸识别成「没图」显示占位。只在数据源没给图时兜底用。 */
export function amazonAsinImage(asin?: string | null): string | null {
  return asin && /^[A-Z0-9]{10}$/i.test(asin) ? `https://m.media-amazon.com/images/P/${asin.toUpperCase()}.01._SCLZZZZZZZ_.jpg` : null;
}

/** 亚马逊商品图换成小尺寸：/images/I/<id>[._AC_SL1500_].jpg → /images/I/<id>._SL<px>_.jpg。
 *  缩略图只有 34~48px，原图常常 1500px、近 200KB；实测 _SL80_ 回 80×80、2KB 多。
 *  不是亚马逊图片地址的原样返回。 */
export function amazonThumb(url: string, px: number): string {
  const m = /^(https:\/\/m\.media-amazon\.com\/images\/(?:[^?#]*\/)?I\/)([A-Za-z0-9+%-]+)(?:\.[^/?#]*)?\.(jpe?g|png|webp)$/i.exec(url);
  return m ? `${m[1]}${m[2]}._SL${Math.round(px)}_.${m[3]}` : url;
}

export interface Marketplace {
  code: string;
  name: string;
}

/** 产品定义及其余专项分析共用的销售站点。 */
export const ANALYSIS_SITES = ["US","UK","DE","FR","IT","ES","CA","MX","JP","AU","IN","AE"];

export const MARKETPLACES: Marketplace[] = [
  { code: "US", name: "美国" },
  { code: "UK", name: "英国" },
  { code: "DE", name: "德国" },
  { code: "FR", name: "法国" },
  { code: "CA", name: "加拿大" },
  { code: "JP", name: "日本" },
  { code: "ES", name: "西班牙" },
  { code: "IT", name: "意大利" },
  { code: "MX", name: "墨西哥" },
  { code: "AU", name: "澳大利亚" },
];

const NAME_BY_CODE: Record<string, string> = Object.fromEntries(
  MARKETPLACES.map((m) => [m.code, m.name]),
);

/** 由站点代码数组生成 SheetSelect 选项（带国旗、中文名作为副标题）。 */
export function marketplaceOptions(codes: string[] = MARKETPLACES.map((m) => m.code)) {
  return codes.map((code) => ({
    value: code,
    label: code,
    sub: NAME_BY_CODE[code] || "",
    flag: FLAG_URL(code),
  }));
}
