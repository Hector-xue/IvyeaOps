/**
 * 建 / 改一个分身：名字、一句话角色、给它的工作要求、跑在哪家（默认跟随全局智能体）。
 * 新建时可以从模板起手（审查员 / 测试验证员 / 调研员 / 文案）。管理员才看得到入口（后端也拦）。
 */
import { useEffect, useState } from "react";
import AppDialog from "../../components/AppDialog";
import { Button, Notice, Select } from "../../components/ds";
import { useConfirm } from "../../components/ConfirmDialog";
import { errText } from "../../lib/errText";
import {
  createPersona, deletePersona, personaTemplates, updatePersona, type Bot, type PersonaTemplate,
} from "../../api/bots";
import { announceBots } from "./useBots";

export default function PersonaDialog({ bot, roster, onClose }: { bot?: Bot | null; roster: Bot[]; onClose: () => void }) {
  const editing = !!bot?.persona;
  const [name, setName] = useState(bot?.label || "");
  const [role, setRole] = useState(bot?.role || "");
  const [brief, setBrief] = useState(bot?.persona?.brief || "");
  const [engine, setEngine] = useState(bot?.persona?.engine || "");
  const [tpls, setTpls] = useState<PersonaTemplate[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const confirm = useConfirm();

  useEffect(() => {
    if (!editing) personaTemplates().then((r) => setTpls(r.templates)).catch(() => setTpls([]));
  }, [editing]);

  const engines = roster.filter((b) => b.kind === "agent" && !b.persona);
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const body = { name: name.trim(), role: role.trim(), brief: brief.trim(), engine };
      if (editing) await updatePersona(bot!.id, body);
      else await createPersona(body);
      announceBots();
      onClose();
    } catch (e) {
      setErr(errText(e, "没保存上"));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!(await confirm({ title: `删掉分身「${bot!.label}」？`, message: "派给它的卡会改派给别人；正在跑的那张跑完为止。", confirmText: "删掉", danger: true }))) return;
    try {
      await deletePersona(bot!.id);
      announceBots();
      onClose();
    } catch (e) {
      setErr(errText(e, "没删掉"));
    }
  };

  return (
    <AppDialog title={editing ? `分身 · ${bot!.label}` : "建一个分身"} onClose={onClose} width={560}>
      <div className="bw-pd">
        <p className="bw-pd-lead">
          分身是跑在某一家智能体上的一个角色，有自己的名字和工作要求。只剩一家智能体能用时，它也能分工、换个角色验收。
        </p>
        {!editing && tpls.length > 0 && (
          <div className="bw-pd-tpls" role="group" aria-label="从模板起手">
            {tpls.map((t) => (
              <button key={t.key} type="button" className={"bw-pd-tpl" + (name === t.name ? " on" : "")}
                onClick={() => { setName(t.name); setRole(t.role); setBrief(t.brief); }}>
                <b>{t.name}</b><span>{t.role}</span>
              </button>
            ))}
          </div>
        )}
        <label className="bw-pd-field"><span>名字</span>
          <input value={name} maxLength={16} onChange={(e) => setName(e.target.value)} placeholder="比如：审查员" autoFocus={editing} /></label>
        <label className="bw-pd-field"><span>负责什么（派活时按它匹配）</span>
          <input value={role} maxLength={60} onChange={(e) => setRole(e.target.value)} placeholder="比如：按验收标准逐条核对结果" /></label>
        <label className="bw-pd-field"><span>工作要求（每次干活都带着）</span>
          <textarea rows={4} value={brief} maxLength={600} onChange={(e) => setBrief(e.target.value)}
            placeholder="比如：只按标准核对，引用原文作依据；不替执行者重做" /></label>
        <div className="bw-pd-field"><span>跑在哪家</span>
          <Select<string> value={engine} onChange={setEngine}
            options={[{ value: "", label: "跟随全局智能体" },
              ...engines.map((b) => ({ value: b.id, label: b.label, sub: b.ready ? undefined : (b.problem || "现在用不了") }))]} />
        </div>
        {bot?.persona?.engine_note && <Notice tone="warn">{bot.persona.engine_note}</Notice>}
        {err && <Notice tone="bad">{err}</Notice>}
        <div className="bw-pd-acts">
          {editing && !bot?.persona?.employee && <Button kind="ghost" icon="trash" onClick={() => void remove()}>删掉</Button>}
          <span className="bw-grow" />
          <Button onClick={onClose}>取消</Button>
          <Button kind="primary" disabled={busy || !name.trim()} onClick={() => void save()}>{editing ? "保存" : "建好"}</Button>
        </div>
      </div>
    </AppDialog>
  );
}
