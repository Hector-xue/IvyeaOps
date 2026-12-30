import { readPreference } from "./devicePrefs";
import { useDataSources } from "./dataSource";

// 只读入口单独寻址，不能作为报告的 source 参数或改写用户的默认数据源。
export const SPRITE_HISTORY_PATH = "/dashboard?tab=market&history=sellersprite";

const labels: Record<string, [string, string]> = {
  "zh-CN": ["本机数据仓 · 卖家精灵", "只读 · 前往市场看板离线查看历史"],
  en: ["SellerSprite · Local data", "Read-only · Open saved data in Market Dashboard without contacting SellerSprite"],
  ja: ["SellerSprite · ローカルデータ", "読み取り専用 · サイトに接続せずに市場ダッシュボードで履歴を表示"],
  ko: ["SellerSprite · 로컬 데이터", "읽기 전용 · 사이트에 연결하지 않고 시장 대시보드에서 저장된 기록 보기"],
  de: ["SellerSprite · Lokale Daten", "Nur lesen · Gespeicherte Daten im Markt-Dashboard ohne Websitezugriff öffnen"],
  it: ["SellerSprite · Dati locali", "Sola lettura · Apri lo storico nella dashboard del mercato senza accedere al sito"],
  ru: ["SellerSprite · Локальные данные", "Только чтение · История на панели рынка без обращения к сайту"],
  tr: ["SellerSprite · Yerel veriler", "Salt okunur · Siteye bağlanmadan geçmişi pazar panosunda görüntüle"],
};

export function spriteHistoryOption() {
  const lang = readPreference("ivyea_ops_lang") || "zh-CN";
  const [label, sub] = Object.hasOwn(labels, lang) ? labels[lang] : labels["zh-CN"];
  return { value: SPRITE_HISTORY_PATH, label, sub };
}

export function useSpriteHistoryOption() {
  return useDataSources().some(s => s.id === "web:sellersprite" && s.historyOnly && s.ready)
    ? spriteHistoryOption() : null;
}
