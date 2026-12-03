import { COUNTRY_NAME, FLAG_URL, resolveCountry } from "../lib/marketplaces";
import Icon from "./Icon";

/**
 * 国旗。传什么都行：站点代码（US / UK / AE）、领星的中文国名（英国）、店名（欧洲-UK）——
 * 按顺序认第一个认得出的（resolveCountry）。认不出就画一个中性的地球图标，不再退回字母或汉字缩写。
 * 名字放在 alt / title 里：读屏能读出，悬停能看到。
 */
export default function Flag({ code, size = 18, className }: { code: string | (string | null | undefined)[] | null | undefined; size?: number; className?: string }) {
  const c = resolveCountry(...(Array.isArray(code) ? code : [code]));
  const h = Math.round((size * 3) / 4);
  if (!c) {
    return (
      <span className={"dsx-flag unknown" + (className ? " " + className : "")} style={{ width: size, height: h }} title="未知站点">
        <Icon name="market" size={Math.max(10, h - 2)} />
      </span>
    );
  }
  const name = COUNTRY_NAME[c] || c;
  return <img className={"dsx-flag" + (className ? " " + className : "")} src={FLAG_URL(c)} alt={name} title={name} width={size} height={h} loading="lazy" />;
}
