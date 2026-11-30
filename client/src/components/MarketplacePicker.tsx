import { FLAG_URL } from "../lib/marketplaces";
import { Select } from "./ds";

/** 亚马逊站点选择（带国旗）。市场看板、市场调研、打法推荐共用。 */
export const MARKETPLACES = [
  { code: "US", name: "美国" }, { code: "UK", name: "英国" },
  { code: "DE", name: "德国" }, { code: "JP", name: "日本" },
  { code: "CA", name: "加拿大" }, { code: "FR", name: "法国" },
  { code: "AU", name: "澳大利亚" }, { code: "IT", name: "意大利" },
];

function Flag({ code }: { code: string }) {
  return <img className="dsx-flag" src={FLAG_URL(code)} alt="" width={18} height={13} />;
}

export default function MarketplacePicker({ value, onChange, options = MARKETPLACES }: {
  value: string; onChange: (code: string) => void; options?: { code: string; name: string }[];
}) {
  return (
    <Select<string>
      value={value}
      onChange={onChange}
      label={<span className="dsx-flag-label"><Flag code={value} />{value}</span>}
      options={options.map((m) => ({
        value: m.code,
        label: <span className="dsx-flag-label"><Flag code={m.code} />{m.code}<small className="dsx-flag-name">{m.name}</small></span>,
      }))}
    />
  );
}
