/**
 * Bot 名册（能力市场 → 智能体 的第一块）：本机每一家智能体 + ops 程序，能不能用、在做什么、角色。
 *
 * 角色是给中控派活用的一句话（「写代码、做网页和表格」）：拆任务时写进提示词，派活时按字面匹配加分。
 * 没写也能派 —— 按能力（能不能调工具）和全局主脑兜底。管理员能改角色、停用某一家、建 / 改 / 删分身。
 * 分身缩进挂在它的引擎下面；分身的角色存在分身上（后端 set_roster 分流）。
 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Pill, Switch } from "../../components/ds";
import { setBotPref, type Bot } from "../../api/bots";
import Icon from "../../components/Icon";
import { errText } from "../../lib/errText";
import BotMark from "./BotMark";
import PersonaDialog from "./PersonaDialog";
import { rosterTree } from "./rosterOrder";
import { announceBots, useBotsOverview } from "./useBots";

function RoleInput({ bot, onSaved, onError }: { bot: Bot; onSaved: () => void; onError: (m: string) => void }) {
  const [v, setV] = useState(bot.role);
  useEffect(() => setV(bot.role), [bot.role]);
  const save = async () => {
    if (v.trim() === bot.role) return;
    try {
      await setBotPref(bot.id, { role: v.trim() });
      announceBots();
      onSaved();
    } catch (e) {
      onError(errText(e, "角色没保存上"));
      setV(bot.role);
    }
  };
  return (
    <input className="bxr-role" value={v} maxLength={120}
      placeholder={bot.kind === "program" ? "" : "比如：写代码、做网页和表格"}
      onChange={(e) => setV(e.target.value)} onBlur={() => void save()}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
  );
}

export default function RosterTable({ isAdmin }: { isAdmin: boolean }) {
  const { roster, err, reload } = useBotsOverview(10000);
  const [msg, setMsg] = useState("");
  const [persona, setPersona] = useState<Bot | null | undefined>(undefined);
  const nav = useNavigate();
  if (!roster) return <div className="skeleton line lg" />;
  return (
    <div className="bxr">
      {(err || msg) && <div className="bxr-err">{err || msg}</div>}
      <div className="bxr-wrap">
        <table className="bxr-table">
          <thead>
            <tr><th>Bot</th><th>状态</th><th>角色（派活时参考）</th><th>此刻</th>{isAdmin && <th>参与派活</th>}</tr>
          </thead>
          <tbody>
            {rosterTree(roster).map(({ bot: b, depth }) => (
              <tr key={b.id} className={(!b.enabled ? "off" : "") + (depth ? " sub" : "")}>
                <td>
                  <span className="bxr-bot">
                    <BotMark bot={b} id={b.id} size={22} />
                    <span>
                      <b>{b.label}</b>
                      {isAdmin && b.persona && (
                        <button type="button" className="bw-icon-btn" aria-label={`改分身 ${b.label}`} onClick={() => setPersona(b)}>
                          <Icon name="edit" size={12} />
                        </button>
                      )}
                      <div className="bxr-sub">
                        {b.persona ? `分身 · 跑在 ${b.persona.engine_label}${b.persona.auto ? " · 中控自建" : ""}`
                          : b.kind === "program" ? "直接调 ops 已有功能，只读" : [b.provider, b.model].filter(Boolean).join(" · ") || b.id}
                      </div>
                    </span>
                  </span>
                </td>
                <td>
                  {b.ready ? <Pill tone="good" dot>可用</Pill> : <Pill tone="bad" title={b.fix || ""}>{b.problem || "用不了"}</Pill>}
                  {b.primary && <Pill tone="brand">全局</Pill>}
                </td>
                <td>
                  {isAdmin && b.kind === "agent"
                    ? <RoleInput bot={b} onSaved={() => { setMsg(""); void reload(); }} onError={setMsg} />
                    : <span className="bxr-sub">{b.role || "按能力自动派"}</span>}
                </td>
                <td>
                  {b.doing.length
                    ? b.doing.map((d) => (
                      <button key={d.card} type="button" className="bx-link" onClick={() => nav(`/bots/${d.mission}?card=${d.card}`)}>{d.card_title}</button>
                    ))
                    : <span className="bxr-sub">{b.busy ? `在做 ${b.busy} 张` : "空闲"}</span>}
                </td>
                {isAdmin && (
                  <td>
                    {b.kind === "agent" && (
                      <Switch checked={b.enabled} onChange={async (on) => {
                        try {
                          await setBotPref(b.id, { enabled: on });
                          announceBots();
                          void reload();
                        } catch (e) {
                          setMsg(errText(e, "没改成"));
                        }
                      }} />
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="bxr-foot">
        <span className="bxr-sub">本机装了、登录了的智能体会自动出现在这里；登录和模型在「系统配置 → 智能体」里管。分身借它引擎的登录。</span>
        {isAdmin && <Button size="sm" icon="plus" onClick={() => setPersona(null)}>建分身</Button>}
        <Button size="sm" icon="bots" onClick={() => nav("/bots")}>去 Bot 中控台</Button>
      </div>
      {persona !== undefined && <PersonaDialog bot={persona} roster={roster} onClose={() => { setPersona(undefined); void reload(); }} />}
    </div>
  );
}
