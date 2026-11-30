/**
 * 定时任务 —— 对标 MyLevis 的「定时任务」/ WorkBuddy 的「自动化」。
 *
 * 一句话：**到点让 Agent 自己跑一轮，结果留在历史里等你看。**
 *
 * 界面上把一条安全底线说明白：无人值守时永远只读。Agent 会巡检、分析、把要改的
 * 东西列清楚，但不会真的动线上数据 —— 没人在屏幕前的时候，"自动批准写操作"
 * 是绝对不该有的东西。
 */
import { useCallback, useEffect, useState } from "react";
import { ToastProvider, useToast } from "../../components/toast";
import { useConfirm } from "../../components/ConfirmDialog";
import { MarkdownReport } from "../../lib/reportFormat";
import {
  CRON_PRESETS,
  createSchedule,
  deleteSchedule,
  listSchedules,
  patchSchedule,
  previewCron,
  runScheduleNow,
  scheduleRuns,
  type ScheduleRun,
  type ScheduleTask,
} from "../../api/schedules";
import { ivyeaSkills, type IvyeaSkillInfo } from "../../api/ivyeaAgent";
import { errText } from "../../lib/errText";
import Icon from "../../components/Icon";
import {
  Button, Card, EmptyState, MetaItem, Notice, PageHeader, Pill, Select, Skeleton, Switch,
} from "../../components/ds";

const BLANK = { name: "", cron: "0 9 * * *", prompt: "", skill: "", enabled: true };

function fmt(ts: number): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function StatusPill({ status }: { status: string }) {
  if (status === "done") return <Pill tone="good" dot>成功</Pill>;
  if (status === "error") return <Pill tone="bad" dot>失败</Pill>;
  if (status === "running") return <Pill tone="warn" dot>运行中</Pill>;
  return <Pill>{status}</Pill>;
}

function RunHistory({ taskId }: { taskId: string }) {
  const [runs, setRuns] = useState<ScheduleRun[] | null>(null);
  const [openRun, setOpenRun] = useState("");

  useEffect(() => {
    let alive = true;
    scheduleRuns(taskId).then((r) => alive && setRuns(r)).catch(() => alive && setRuns([]));
    return () => { alive = false; };
  }, [taskId]);

  if (runs === null) return <div className="schx-runs"><Skeleton rows={2} /></div>;
  if (!runs.length) return <div className="schx-runs"><div className="schx-runs-none">还没有运行记录。可以点「立即运行」先试一次。</div></div>;

  return (
    <div className="schx-runs">
      <div className="schx-runs-hd">运行历史</div>
      {runs.map((r) => (
        <div key={r.id} className={"schx-run" + (openRun === r.id ? " open" : "")}>
          <button className="schx-run-head" onClick={() => setOpenRun(openRun === r.id ? "" : r.id)}>
            <StatusPill status={r.status} />
            <span className="schx-run-time dsx-num">{fmt(r.started)}</span>
            <Pill>{r.trigger === "manual" ? "手动" : "定时"}</Pill>
            <span className="schx-run-sum">
              {r.status === "error" ? r.error.slice(0, 80) : (r.output || "").replace(/[#*>`]/g, "").slice(0, 80)}
            </span>
            <Icon name={openRun === r.id ? "chev-up" : "chev-down"} size={14} />
          </button>
          {openRun === r.id && (
            <div className="schx-run-body">
              {r.status === "error"
                ? <Notice tone="bad">{r.error}</Notice>
                : <MarkdownReport text={r.output || "（无输出）"} />}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function TaskForm({
  initial, skills, onCancel, onSaved,
}: {
  initial?: ScheduleTask;
  skills: IvyeaSkillInfo[];
  onCancel: () => void;
  onSaved: () => void;
}) {
  const notify = useToast();
  const [form, setForm] = useState(() => initial
    ? { name: initial.name, cron: initial.cron, prompt: initial.prompt,
        skill: initial.skill, enabled: initial.enabled }
    : { ...BLANK });
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<
    { ok: boolean; next?: string[]; error?: string; timezone?: string } | null>(null);

  // cron 改一次就预览一次：让人在保存前就看清它到底什么时候跑，而不是等第二天。
  useEffect(() => {
    let alive = true;
    const t = window.setTimeout(() => {
      previewCron(form.cron).then((d) => alive && setPreview(d)).catch(() => void 0);
    }, 300);
    return () => { alive = false; window.clearTimeout(t); };
  }, [form.cron]);

  const save = async () => {
    if (!form.name.trim() || !form.prompt.trim()) {
      notify("warn", "任务名和「让 Agent 做什么」都要填");
      return;
    }
    setSaving(true);
    try {
      if (initial) await patchSchedule(initial.id, form);
      else await createSchedule(form);
      notify("success", initial ? "已保存" : "定时任务已创建");
      onSaved();
    } catch (e: any) {
      notify("error", errText(e, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="schx-form">
      <label className="schx-field">
        <span>任务名</span>
        <input className="dsx-input" placeholder="例：每日广告巡检"
               value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      </label>

      <label className="schx-field">
        <span>让 Agent 做什么</span>
        <textarea className="dsx-input schx-prompt" rows={4}
                  placeholder="像跟人交代一样写，例：拉最近 7 天的广告数据，找出高花费零转化的搜索词，给出否词建议。"
                  value={form.prompt} onChange={(e) => setForm({ ...form, prompt: e.target.value })} />
      </label>

      <div className="schx-field">
        <span>什么时候跑</span>
        <div className="schx-presets">
          {CRON_PRESETS.map((p) => (
            <button key={p.cron} type="button" className={form.cron === p.cron ? "on" : ""}
                    onClick={() => setForm({ ...form, cron: p.cron })}>{p.label}</button>
          ))}
        </div>
        <div className="schx-cron">
          <input className="dsx-input dsx-num" placeholder="分 时 日 月 星期" aria-label="cron 表达式"
                 value={form.cron} onChange={(e) => setForm({ ...form, cron: e.target.value })} />
          <span className={"schx-preview" + (preview && !preview.ok ? " bad" : "")}>
            {preview === null ? "计算中…"
              : preview.ok
                ? <>接下来：<span className="dsx-num">{(preview.next || []).slice(0, 3).join("　")}</span>{preview.timezone ? `（${preview.timezone}）` : ""}</>
                : `cron 不对：${preview.error}`}
          </span>
        </div>
      </div>

      <div className="schx-row">
        <label className="schx-field">
          <span>用哪个技能</span>
          <Select<string> value={form.skill} onChange={(v) => setForm({ ...form, skill: v })}
            options={[{ value: "", label: "自动选" }, ...skills.map((x) => ({ value: x.id, label: x.title || x.id }))]} />
        </label>
        <label className="schx-switch">
          <Switch checked={form.enabled} onChange={(v) => setForm({ ...form, enabled: v })} />
          <span>保存后立刻启用</span>
        </label>
      </div>

      <div className="schx-form-foot">
        <Button onClick={onCancel}>取消</Button>
        <Button kind="primary" disabled={saving || (preview ? !preview.ok : false)}
                onClick={() => void save()}>{saving ? "保存中…" : "保存"}</Button>
      </div>
    </div>
  );
}

function SchedulesInner({ embedded = false, exclude = [], onChanged }: {
  /** 嵌在自动化页「自定义任务」里：不要页头、不要模板（模板在自动化页是一个个环节）。 */
  embedded?: boolean;
  /** 不列出这些名字的任务（模板建的那些，由自动化页按环节展示）。 */
  exclude?: string[];
  onChanged?: () => void;
} = {}) {
  const notify = useToast();
  const confirm = useConfirm();
  const [tasks, setTasks] = useState<ScheduleTask[] | null>(null);
  const [skills, setSkills] = useState<IvyeaSkillInfo[]>([]);
  const [editing, setEditing] = useState<string>("");     // task id 或 "new"
  const [expanded, setExpanded] = useState("");
  const [running, setRunning] = useState("");
  const [adding, setAdding] = useState("");

  const addTemplate = async (tp: (typeof TEMPLATES)[number]) => {
    setAdding(tp.name);
    try {
      await createSchedule({ name: tp.name, cron: tp.cron, prompt: tp.prompt });
      notify("success", `已启用「${tp.name}」，${tp.when}自动跑，结果进收件箱。`);
      await load();
    } catch (e: any) {
      notify("error", errText(e, "启用失败"));
    } finally {
      setAdding("");
    }
  };
  // 调度用的是**服务器**本地时区，不是浏览器的。不写出来，跨时区的人会按自己的
  // 钟去理解「每天 09:00」，然后发现报告在半夜到。
  const [tz, setTz] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await listSchedules();
      setTasks((d.tasks || []).filter((t) => !exclude.includes(t.name)));
      onChanged?.();
      setTz(d.timezone || "");
    } catch (e: any) {
      setTasks([]);
      notify("error", errText(e, "读取定时任务失败"));
    }
    // exclude / onChanged 由父组件传常量，不随渲染变
  }, [notify]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    ivyeaSkills().then((d) => setSkills(d.skills || [])).catch(() => void 0);
  }, []);

  const toggle = async (t: ScheduleTask) => {
    try {
      await patchSchedule(t.id, { enabled: !t.enabled });
      await load();
    } catch (e: any) {
      notify("error", errText(e, "操作失败"));
    }
  };

  const remove = async (t: ScheduleTask) => {
    const ok = await confirm({
      title: `删除定时任务「${t.name}」？`,
      message: "运行历史会一并删除，且无法恢复。",
      danger: true,
    });
    if (!ok) return;
    try { await deleteSchedule(t.id); await load(); notify("success", "已删除"); }
    catch (e: any) { notify("error", errText(e, "删除失败")); }
  };

  const runNow = async (t: ScheduleTask) => {
    setRunning(t.id);
    notify("info", `「${t.name}」已开始跑，完成后会出现在运行历史里。`);
    try {
      const run = await runScheduleNow(t.id);
      notify(run.status === "error" ? "error" : "success",
             run.status === "error" ? `执行失败：${run.error.slice(0, 60)}` : "执行完成");
      setExpanded(t.id);
      await load();
    } catch (e: any) {
      notify("error", errText(e, "触发失败"));
    } finally {
      setRunning("");
    }
  };

  const tpls = embedded ? [] : tasks ? TEMPLATES.filter((tp) => !tasks.some((t) => t.name === tp.name)) : [];
  return (
    <div className={"schx dsx-enter" + (embedded ? " schx-embedded" : "")}>
      {embedded ? (
        <div className="schx-embed-bar">
          <span>自己写的定时任务：到点让 Agent 按你的话跑一轮。后台运行永远只读。{tz && `按服务器时区 ${tz} 触发。`}</span>
          {editing !== "new" && <Button kind="primary" size="sm" icon="plus" onClick={() => setEditing("new")}>新建任务</Button>}
        </div>
      ) : <PageHeader title="定时任务"
        meta={<>
          <MetaItem tone="good">只读：只巡检和出建议，不改线上数据</MetaItem>
          {tz && <MetaItem>按服务器时区 {tz} 触发</MetaItem>}
        </>}
        actions={editing !== "new" && <Button kind="primary" icon="plus" onClick={() => setEditing("new")}>新建任务</Button>} />}

      {editing === "new" && (
        <Card title="新建定时任务" desc="跑完的结果进收件箱">
          <TaskForm skills={skills} onCancel={() => setEditing("")}
                    onSaved={() => { setEditing(""); void load(); }} />
        </Card>
      )}

      {tpls.length > 0 && (
        <section className="schx-tpls-wrap">
          <div className="dsx-section-label">常用模板<span className="schx-sub">点「启用」就建好一个，可以再改</span></div>
          <div className="schx-tpls">
            {tpls.map((tp) => (
              <article className="dsx-card schx-tpl" key={tp.name}>
                <span className="schx-tpl-ic"><Icon name={tp.icon} size={17} /></span>
                <div className="schx-tpl-name">{tp.name}</div>
                <div className="schx-tpl-desc">{tp.desc}</div>
                <div className="schx-tpl-foot">
                  <span className="schx-when"><Icon name="schedule" size={13} />{tp.when}</span>
                  <Button size="sm" disabled={adding === tp.name} onClick={() => void addTemplate(tp)}>
                    {adding === tp.name ? "添加中…" : "启用"}
                  </Button>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      <Card flush title={embedded ? "自定义任务" : "我的任务"} desc={tasks && tasks.length ? `${tasks.filter((t) => t.enabled).length} 个在跑，共 ${tasks.length} 个` : undefined}>
        {tasks === null ? <div className="bi-pad"><Skeleton rows={3} /></div>
          : tasks.length === 0 ? (
            <EmptyState icon="schedule" title={embedded ? "还没有自定义任务" : "还没有定时任务"}
              desc={embedded ? "上面的环节点「启用」就能用；想让 Agent 按你的话定时跑，点右上角「新建任务」。" : "上面的模板点「启用」就能用，或者右上角新建一个。跑完的结果会进收件箱。"} />
          ) : (
            <ul className="schx-list">
              {tasks.map((t) => (
                <li key={t.id} className={t.enabled ? "" : "off"}>
                  <div className="schx-item">
                    <Switch checked={t.enabled} onChange={() => void toggle(t)} />
                    <div className="schx-item-main">
                      <div className="schx-item-name">{t.name}{t.skill && <Pill>技能 {t.skill}</Pill>}</div>
                      <div className="schx-item-prompt">{t.prompt}</div>
                    </div>
                    <div className="schx-item-when">
                      <span className="schx-next">{t.enabled ? t.next_text : "已停用"}</span>
                      <code className="dsx-num">{t.cron}</code>
                    </div>
                    <div className="schx-item-last">
                      <span>上次</span>
                      <span className="dsx-num">{fmt(t.last_run)}</span>
                    </div>
                    <div className="schx-item-act">
                      <Button size="sm" icon="send" disabled={running === t.id} onClick={() => void runNow(t)}>
                        {running === t.id ? "运行中…" : "立即运行"}
                      </Button>
                      <Button size="sm" kind="ghost" onClick={() => setExpanded(expanded === t.id ? "" : t.id)}>
                        {expanded === t.id ? "收起" : "历史"}
                      </Button>
                      <Button size="sm" kind="ghost" onClick={() => setEditing(editing === t.id ? "" : t.id)}>编辑</Button>
                      <button className="ac-icon" onClick={() => void remove(t)} title="删除" aria-label="删除"><Icon name="close" size={15} /></button>
                    </div>
                  </div>
                  {editing === t.id && (
                    <div className="schx-edit">
                      <TaskForm initial={t} skills={skills} onCancel={() => setEditing("")}
                                onSaved={() => { setEditing(""); void load(); }} />
                    </div>
                  )}
                  {expanded === t.id && <RunHistory taskId={t.id} />}
                </li>
              ))}
            </ul>
          )}
      </Card>
    </div>
  );
}

/**
 * 一键启用的模板。原来这一页空着只有一行说明，「常见用法」得自己照着写一遍 prompt。
 * 模板只是预填好的任务：建出来之后和手写的一模一样，可以改、可以停、可以删。
 * prompt 里都写明「只读」：定时任务本来就是只读的（见页头），这里再说一遍是给模型看的。
 */
const TEMPLATES: { name: string; cron: string; when: string; desc: string; prompt: string; icon: string }[] = [
  {
    name: "每日广告巡检", cron: "0 9 * * *", when: "每天 09:00", icon: "ad-waste",
    desc: "找出昨天花费高、没出单、超预算的活动和词，列出建议。",
    prompt: "拉一下我所有店铺昨天的 SP 广告数据，找出：1）花费高但 0 单的关键词和搜索词；2）ACOS 明显高于目标的活动；3）今天上午就快烧完预算的活动。每一条给出可执行的调整建议（否词 / 降竞价 / 调预算）和依据。只读，不要改任何线上数据。",
  },
  {
    name: "每日库存预警", cron: "30 8 * * *", when: "每天 08:30", icon: "package",
    desc: "列出快断货、该补货、压库龄的 SKU。",
    prompt: "检查我所有店铺的 FBA 库存：列出可撑天数不足 21 天的 SKU 和建议补货量，以及库龄超过 180 天、下月仓储费较高的 SKU。按紧急程度排序，每条一句话说明。只读，不要改任何线上数据。",
  },
  {
    name: "每周类目周报", cron: "0 9 * * 1", when: "每周一 09:00", icon: "report",
    desc: "我监控的关键词和竞品上周有什么变化。",
    prompt: "根据市场看板里我监控的关键词和竞品 ASIN，总结上周的变化：搜索量和类目销量的走势、竞品的价格 / 排名 / 评论数变动、新出现的机会词。最后给出这周值得关注的三件事。只读。",
  },
];

export default function Schedules(props: { embedded?: boolean; exclude?: string[]; onChanged?: () => void } = {}) {
  return (
    <ToastProvider>
      <SchedulesInner {...props} />
    </ToastProvider>
  );
}
