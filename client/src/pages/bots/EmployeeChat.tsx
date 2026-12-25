import { Suspense, useCallback, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUpRight, ExternalLink, MessageSquare } from "lucide-react";
import type { Bot } from "../../api/bots";
import { botHomeUrl, openBotHome } from "../../api/botsExtras";
import type { Employee } from "../../api/digital";
import AppDialog from "../../components/AppDialog";
import { errText } from "../../lib/errText";
import { lazyRetry } from "../../lib/lazyRetry";
import type { SceneChip } from "../../lib/navRegistry";

const Console = lazyRetry(() => import("../workbench/Console"));

// 点示例只填草稿。身份、历史和记忆由服务端按员工 id 绑定，不把角色拼进用户的消息。
const examples: Record<Employee["key"], SceneChip[]> = {
  scout: [
    { icon: "search", label: "看市场变化", prompt: "根据最近的监控记录，哪些细分市场变化最大？请注明站点、日期和数据来源。" },
    { icon: "check", label: "比较竞品", prompt: "帮我比较以下竞品的价格、规格和差评，标出还缺哪些数据。ASIN 是 " },
  ],
  listing: [
    { icon: "search", label: "检查刊登状态", prompt: "根据最近的回查记录，哪些商品被压制或暂时不可售？请按紧急程度列出原因。" },
    { icon: "check", label: "核对发布材料", prompt: "帮我检查这款商品的发布材料，列出缺失的属性、文案和图片。商品是 " },
  ],
  ads: [
    { icon: "search", label: "找出花钱没出单的广告", prompt: "请根据已有日报列出近七天有花费却没有订单的广告，标明花费、点击量和缺数日期。" },
    { icon: "check", label: "复盘投放效果", prompt: "比较最近两周的广告花费、转化率和销售额，给出优化建议，暂不调整投放。" },
  ],
  data: [
    { icon: "search", label: "检查数据来源", prompt: "请列出最近出现异常的数据来源、最后一次成功时间和排查建议。" },
    { icon: "check", label: "核对缺失数据", prompt: "根据现有记录，哪些日报缺失或已经过期？请按店铺列出缺数日期。" },
  ],
};

type Entry = { draft?: string; session?: string; error?: string };

export default function EmployeeChat({ person, bot, loading }: { person: Employee; bot?: Bot; loading: boolean }) {
  const [entry, setEntry] = useState<Entry | null>(null);
  const close = useCallback(() => setEntry(null), []);
  const name = bot?.label || person.name;
  const unavailable = loading ? "正在读取名册" : !bot?.persona ? "等待名册同步" : !bot.enabled ? "已停用"
    : !bot.ready ? "智能体未就绪" : "";
  async function open(draft?:string) {
    if (unavailable) return;
    // 只响应点击。关闭后重开，迟到的上一个请求不能覆盖这一次的状态。
    const pending: Entry = {draft};
    setEntry(pending);
    try {
      const home = await openBotHome(person.id);
      setEntry(current => current === pending ? { draft, session: home.session_id } : current);
    } catch (e) {
      setEntry(current => current === pending ? { draft, error: errText(e, "无法打开对话，请重试。") } : current);
    }
  }
  const sid = entry?.session;
  const waiting = <p className="bw-staff-wait" role="status">正在打开对话…</p>;
  const sample=examples[person.key][0];
  return <>
    {!unavailable && <button className="bw-staff-example" type="button" aria-haspopup="dialog"
      onClick={()=>void open(sample.prompt)}>{sample.label}<ArrowUpRight size={14}/></button>}
    <button type="button" className="dsx-btn bw-staff-chat" aria-haspopup="dialog"
      aria-label={`和${name}对话${unavailable ? "，" + unavailable : ""}`} disabled={!!unavailable}
      onClick={() => void open()}><MessageSquare size={16}/>{unavailable || "对话"}</button>
    {entry && createPortal(
      <AppDialog title={`与${name}对话`} icon={<MessageSquare size={18}/>} onClose={close} width={780} fitKeyboard
        headerAction={sid && !unavailable && <a className="bw-staff-expand" href={botHomeUrl(sid)} target="_blank" rel="noopener noreferrer">
          在任务台打开<ExternalLink size={14}/></a>}>
        <div className="bw-staff-conversation">
          {unavailable || entry.error ? <div role="alert" className="bw-staff-wait">
            <p>{unavailable || entry.error}</p>
            {!unavailable && <button type="button" className="dsx-btn" onClick={() => void open(entry.draft)}>重新打开</button>}
          </div> : sid ? <Suspense fallback={waiting}>
            <Console embedded sessionId={sid} fixedChat={{ label: name, examples: examples[person.key], draft:entry.draft }}
              onSessionChange={id => {
                if (id !== sid) setEntry(current => current?.session === sid ? { error: "未能连接这位员工的专属会话，请重新打开。" } : current);
              }}/>
          </Suspense> : waiting}
        </div>
      </AppDialog>, document.body)}
  </>;
}
