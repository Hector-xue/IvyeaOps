/**
 * First-run Setup Wizard
 *
 * Shown once to new users who haven't set a password yet.
 * Six steps:
 *   0. Welcome
 *   1. Agent Detection + install
 *   2. 连接 —— 和系统配置首屏同一套连接卡（全局智能体 / 领星 / 市场数据）
 *   3. 生图模型（可跳过）
 *   4. 试跑一次 —— 让用户在离开向导之前**看到一个真实产出**
 *   5. Done
 *
 * 第 4 步是这个向导存在的理由。配置向导最常见的失败是：用户老老实实填完所有
 * 表单，然后落在一个空荡荡的首页上，不知道这东西到底能干什么，就走了。所以在
 * 「完成」之前插一步，用**本地知识库**跑一次真实检索 —— 不依赖任何外部数据源、
 * 不花一分钱、几百毫秒出结果，而且返回的每条都带官方出处，正好是这个产品和
 * 「AI 随口说」的区别。
 *
 * On completion calls POST /api/setup/complete, then navigates to /.
 */
import { Suspense, useEffect, useRef, useState } from "react";
import { lazyRetry } from "../lib/lazyRetry";
import { writePreference } from "../lib/devicePrefs";
import { completeSetup, installAgentStreamUrl, type SetupChecks } from "../api/setup";
import { ImageChoices } from "../components/ImageSource";
import { patchSettings } from "../api/settings";
import { ivyeaKnowledgeSearch } from "../api/ivyeaKnowledge";
import { errText } from "../lib/errText";

// ---------------------------------------------------------------------------
// Tiny style helpers (inline, no extra CSS file needed)
// ---------------------------------------------------------------------------

const S = {
  page: {
    minHeight: "100%",
    background: "var(--bg)",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    padding: "24px 16px",
  } as React.CSSProperties,
  card: {
    width: "100%",
    maxWidth: 540,
    background: "var(--bg1)",
    border: "1px solid var(--b)",
    borderRadius: 8,
    padding: "32px 28px",
  } as React.CSSProperties,
  stepHeader: {
    fontSize: "var(--fs-9)",
    letterSpacing: ".12em",
    color: "var(--t3)",
    textTransform: "uppercase" as const,
    marginBottom: 20,
  },
  title: { fontSize: 18, fontWeight: 600, color: "var(--t)", marginBottom: 6 },
  sub: { fontSize: "var(--fs-12)", color: "var(--t2)", lineHeight: 1.6, marginBottom: 24 },
  label: { fontSize: "var(--fs-11)", color: "var(--t2)", marginBottom: 5, display: "block" },
  input: {
    width: "100%",
    background: "var(--bg2)",
    border: "1px solid var(--b)",
    borderRadius: 4,
    padding: "7px 10px",
    color: "var(--t)",
    fontSize: "var(--fs-12)",
    fontFamily: "var(--font)",
    boxSizing: "border-box" as const,
    outline: "none",
  } as React.CSSProperties,
  hint: { fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 4, lineHeight: 1.5 },
  row: { display: "flex", gap: 10, marginTop: 20, justifyContent: "flex-end" },
  btnPrimary: {
    padding: "7px 20px",
    background: "var(--acc)",
    // 跟全站主按钮同一个前景色变量：常春藤绿底上原来的黑字对比度太低，
    // 而深色主题的亮绿底又需要深色字 —— 各主题自己定 --on-acc。
    color: "var(--on-acc, #fff)",
    border: "none",
    borderRadius: 4,
    cursor: "pointer",
    fontSize: "var(--fs-12)",
    fontFamily: "var(--font)",
    fontWeight: 600,
  } as React.CSSProperties,
  btnSecondary: {
    padding: "7px 16px",
    background: "transparent",
    color: "var(--t2)",
    border: "1px solid var(--b)",
    borderRadius: 4,
    cursor: "pointer",
    fontSize: "var(--fs-12)",
    fontFamily: "var(--font)",
  } as React.CSSProperties,
  pill: (ok: boolean) => ({
    display: "inline-flex",
    alignItems: "center",
    gap: 5,
    padding: "3px 10px",
    borderRadius: 12,
    fontSize: "var(--fs-11)",
    background: ok ? "rgba(74,222,128,.1)" : "rgba(248,113,113,.1)",
    color: ok ? "var(--acc)" : "var(--red)",
    border: `1px solid ${ok ? "rgba(74,222,128,.2)" : "rgba(248,113,113,.2)"}`,
  } as React.CSSProperties),
  logBox: {
    background: "var(--bg)",
    border: "1px solid var(--b)",
    borderRadius: 4,
    padding: "8px 10px",
    fontFamily: "monospace",
    fontSize: "var(--fs-11)",
    color: "var(--t2)",
    maxHeight: 180,
    overflowY: "auto" as const,
    marginTop: 8,
    whiteSpace: "pre-wrap" as const,
    wordBreak: "break-all" as const,
  } as React.CSSProperties,
  stepDots: {
    display: "flex",
    gap: 6,
    marginBottom: 28,
    justifyContent: "center",
  } as React.CSSProperties,
};

function StepDots({ current, total }: { current: number; total: number }) {
  return (
    <div style={S.stepDots}>
      {Array.from({ length: total }).map((_, i) => (
        <div
          key={i}
          style={{
            width: i === current ? 18 : 6,
            height: 6,
            borderRadius: 3,
            background: i === current ? "var(--acc)" : i < current ? "rgba(74,222,128,.35)" : "var(--b2)",
            transition: "all .2s",
          }}
        />
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Agent row component
// ---------------------------------------------------------------------------

type InstallState = "idle" | "installing" | "done" | "error";

function AgentRow({
  name,
  label,
  found,
  installHint,
  detectOnly = false,
}: {
  name: string;
  label: string;
  found: boolean;
  installHint?: string;
  detectOnly?: boolean;
}) {
  const [state, setState] = useState<InstallState>(found ? "done" : "idle");
  const [log, setLog] = useState<string[]>([]);
  const logRef = useRef<HTMLDivElement>(null);
  const esRef = useRef<EventSource | null>(null);

  const startInstall = () => {
    if (state === "installing") return;
    setState("installing");
    setLog([]);

    const es = new EventSource(installAgentStreamUrl(name));
    esRef.current = es;

    es.onmessage = (ev) => {
      const line = ev.data as string;
      if (line === "__DONE__") {
        setState("done");
        es.close();
      } else if (line === "__ERROR__") {
        setState("error");
        es.close();
      } else {
        setLog((prev) => [...prev, line]);
        setTimeout(() => {
          if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
        }, 0);
      }
    };
    es.onerror = () => {
      setState("error");
      setLog((prev) => [...prev, "Connection lost."]);
      es.close();
    };
  };

  const isOk = state === "done" || found;

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 6,
        padding: "10px 12px",
        background: "var(--bg2)",
        border: "1px solid var(--b)",
        borderRadius: 6,
        marginBottom: 8,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <span style={{ flex: 1, fontSize: "var(--fs-12)", color: "var(--t)" }}>{label}</span>
        <span style={S.pill(isOk)}>
          {detectOnly ? (found ? "已检测到" : "未检测到") : isOk ? "✓ 已就绪" : state === "installing" ? "⏳ 安装中…" : state === "error" ? "✗ 失败" : "✗ 未安装"}
        </span>
        {!detectOnly && !isOk && state !== "installing" && (
          <button
            style={{ ...S.btnPrimary, padding: "4px 12px", fontSize: "var(--fs-11)" }}
            onClick={startInstall}
          >
            安装/修复
          </button>
        )}
        {!isOk && state === "error" && (
          <button
            style={{ ...S.btnSecondary, padding: "4px 10px", fontSize: "var(--fs-11)" }}
            onClick={startInstall}
          >
            重试
          </button>
        )}
      </div>

      {/* Legacy installers are optional; failures do not block setup. */}
      {!isOk && name === "hermes" && (
        <div style={S.hint}>
          将在线安装可选组件；如网络较慢或失败，可先跳过，稍后在系统配置或脚本中重试。
        </div>
      )}

      {installHint && !isOk && state === "idle" && (
        <div style={S.hint}>{installHint}</div>
      )}

      {log.length > 0 && (
        <div ref={logRef} style={S.logBox}>
          {log.join("\n")}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Step 0 — Welcome
// ---------------------------------------------------------------------------

function StepWelcome({ onNext }: { onNext: () => void }) {
  return (
    <>
      <div style={S.title}>欢迎使用 IvyeaOps</div>
      <div style={S.sub}>
        IvyeaOps 是一个自托管的运营工作台，集成了 AI Agent、市场调研、广告审计、
        Listing 生成、知识库等功能。<br /><br />
        按需连接服务。可跳过可选项，稍后从系统配置补充。
      </div>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: 8,
          marginBottom: 24,
        }}
      >
        {[
          ["🤖", "AI Agent", "IvyeaAgent 内置运行"],
          ["🔍", "市场调研", "Sorftime 数据 + AI 分析"],
          ["🖼", "Listing 生成", "图片 + 文案一体化"],
          ["🧠", "知识库", "上传文档 + 本地检索"],
        ].map(([icon, name, desc]) => (
          <div
            key={name}
            style={{
              padding: "10px 12px",
              background: "var(--bg2)",
              border: "1px solid var(--b)",
              borderRadius: 6,
            }}
          >
            <div style={{ fontSize: "var(--fs-16)", marginBottom: 4 }}>{icon}</div>
            <div style={{ fontSize: "var(--fs-11)", color: "var(--t)", fontWeight: 500 }}>{name}</div>
            <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 2 }}>{desc}</div>
          </div>
        ))}
      </div>
      <div style={S.row}>
        <button style={S.btnPrimary} onClick={onNext}>
          开始配置 →
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Step 1 — Agent detection + install
// ---------------------------------------------------------------------------

function StepAgents({
  checks,
  onNext,
}: {
  checks: SetupChecks;
  onNext: () => void;
}) {
  const agents: Array<{ name: string; label: string; hint?: string; detectOnly?: boolean }> = [
    {
      name: "ivyea-agent",
      label: "IvyeaAgent（默认 · Agent + 知识库 + 本地检索）",
      hint: "安装到 IvyeaOps 的 server/.venv；这是新部署的默认 AI 主链。",
    },
    {
      name: "codex",
      label: "Codex（可选 · 外部代码 Agent）",
      hint: "通过 npm 自动安装，需要本机有 Node.js 18+。",
    },
    {
      name: "claude",
      label: "Claude Code（可选 · 外部代码 Agent）",
      hint: "通过 npm 自动安装，需要本机有 Node.js 18+。",
    },
    {
      name: "dsh",
      label: "DeepSeek Harness（dsh，可选）",
      detectOnly: true,
      hint: "在运行 Ops 的电脑上安装并配置 dsh，之后可在「全局智能体」里重新探测。",
    },
  ];

  return (
    <>
      <div style={S.title}>智能体检测</div>
      <div style={S.sub}>
        新版本默认使用内置 IvyeaAgent 驱动对话、知识库和本地检索。Codex / Claude
        仍可作为代码任务增强项安装，但不再是部署 IvyeaOps 的必要条件。
      </div>
      {agents.map((a) => (
        <AgentRow
          key={a.name}
          name={a.name}
          label={a.label}
          found={!!checks.agents[a.name]}
          installHint={a.hint}
          detectOnly={a.detectOnly}
        />
      ))}
      <div style={{ ...S.hint, marginTop: 4 }}>
        旧版 Hermes / GBrain / Ollama 链路保留为兼容组件；新部署无需额外配置。
        下一步在「全局智能体」里选一家智能体；用 IvyeaAgent 的话填上模型厂商和 API Key。
      </div>
      <div style={S.row}>
        <button style={S.btnSecondary} onClick={onNext}>
          跳过
        </button>
        <button style={S.btnPrimary} onClick={onNext}>
          下一步 →
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Step 2 — 连接：和系统配置首屏同一套连接卡（全局智能体 / 领星 / 市场数据）
//
// 以前这一步是一份单独的模型表单，下一步再填 Sorftime。两处和系统配置
// 各写一遍，措辞、默认值、测试方式都不一样。现在直接用连接卡：点「连接」就保存并真查
// 一次，连没连上当场看得到。懒加载，别把整套设置代码拖进首屏包。
// ---------------------------------------------------------------------------

const SetupConnect = lazyRetry(() => import("./workbench/settings/SetupConnect"));

function StepConnect({ onNext }: { onNext: () => void }) {
  return (
    <>
      <div style={S.title}>连接</div>
      <div style={S.sub}>
        先选 <b>全局智能体</b>：全站 AI 都跟它走。领星和市场数据有就连，没有可以跳过，以后在系统配置里补。
      </div>
      <Suspense fallback={<div style={S.sub}>加载中…</div>}>
        <SetupConnect />
      </Suspense>
      <div style={S.row}>
        <button style={S.btnPrimary} onClick={onNext}>
          下一步 →
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Step 3 — 图片生成（Sorftime 已并进上一步的「市场数据」卡）
// ---------------------------------------------------------------------------

function StepApiKeys({
  checks,
  onNext,
}: {
  checks: SetupChecks;
  onNext: () => void;
}) {
  const [img, setImg] = useState({ image_base_url: "", image_api_key: "", image_model: "" });
  const [source,choose]=useState<"agent"|"api">(checks.image_source||"agent");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");

  const save = async () => {
    setSaving(true);
    setErr("");
    try {
      const patch: Record<string, string> = {image_source:source};
      if(source==="api") for (const [k, v] of Object.entries(img)) if (v.trim()) patch[k] = v.trim();
      if (Object.keys(patch).length > 0) {
        await patchSettings(patch as any);
      }
      onNext();
    } catch (e: any) {
      setErr(errText(e, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div style={S.title}>生图模型</div>
      <div style={S.sub}>
        Listing、Bot、任务台和图片翻译共用。可先跳过，以后在「系统配置 → 生图模型」中设置。
      </div>
      <ImageChoices value={source} onChange={choose}/>
      {source==="api"&&([
        ["image_base_url", "接口地址", "https://api.example.com/v1", "任何兼容 OpenAI /images/generations 的平台，到 /v1 为止。", "text"],
        ["image_api_key", "API Key", "sk-...", "", "password"],
        ["image_model", "模型名称", "gpt-image-2", "照平台文档填它的生图模型名。", "text"],
      ] as const).map(([k, label, ph, hint, type]) => (
        <div key={k} style={{ marginBottom: 14 }}>
          <label style={S.label}>{label}</label>
          <input
            style={S.input}
            type={type}
            value={img[k]}
            onChange={(e) => setImg((x) => ({ ...x, [k]: e.target.value }))}
            placeholder={checks.image_api_set ? "已配置（留空不修改）" : ph}
            autoComplete="off"
          />
          {hint && <div style={S.hint}>{hint}</div>}
        </div>
      ))}

      {err && (
        <div
          style={{
            fontSize: "var(--fs-11)",
            color: "var(--red)",
            padding: "6px 10px",
            background: "rgba(248,113,113,.08)",
            border: "1px solid rgba(248,113,113,.2)",
            borderRadius: 4,
            marginBottom: 10,
          }}
        >
          {err}
        </div>
      )}

      <div style={S.row}>
        <button style={S.btnSecondary} onClick={onNext}>
          跳过
        </button>
        <button style={S.btnPrimary} onClick={save} disabled={saving}>
          {saving ? "保存中…" : "保存并继续 →"}
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Step 4 — 试跑一次
// ---------------------------------------------------------------------------

const DEMO_QUERIES = [
  "变体合并有什么风险",
  "Listing 被下架怎么申诉",
  "广告 ACOS 多少算正常",
];

function StepTryIt({ onNext }: { onNext: () => void }) {
  const [q, setQ] = useState(DEMO_QUERIES[0]);
  const [rows, setRows] = useState<any[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const run = async (query: string) => {
    setQ(query);
    setBusy(true);
    setErr("");
    setRows(null);
    try {
      const data = await ivyeaKnowledgeSearch(query, 3);
      setRows(data.results || []);
    } catch (e) {
      setErr(errText(e, "试跑失败"));
    } finally { setBusy(false); }
  };

  return (
    <>
      <div style={S.title}>试跑一次</div>
      <div style={S.sub}>
        选择示例问题，查询工作台连接的知识库。
      </div>

      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "14px 0" }}>
        {DEMO_QUERIES.map((d) => (
          <button key={d} style={{ ...S.btnSecondary, fontSize: "var(--fs-12)", padding: "5px 10px" }}
                  disabled={busy} onClick={() => run(d)}>
            {d}
          </button>
        ))}
      </div>

      {busy && <div style={S.sub}>查询中…</div>}
      {err && <div style={{ ...S.sub, color: "var(--red)" }}>{err}</div>}

      {rows && rows.length === 0 && (
        <div style={S.sub}>
          没有匹配的资料。可以换个问题，或稍后在知识库补充资料。
        </div>
      )}

      {rows && rows.length > 0 && (
        <>
          <div style={{ display: "grid", gap: 8, margin: "10px 0" }}>
            {rows.map((r) => (
              <div key={r.id} style={{ padding: 10, background: "var(--bg2)",
                                       border: "1px solid var(--b)", borderRadius: 6 }}>
                <div style={{ fontSize: "var(--fs-12)", marginBottom: 4 }}>{r.title}</div>
                <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)" }}>
                  {r.category} · {r.source_type} · {r.retrieved_at}
                </div>
                {r.source_url && (
                  <a href={r.source_url} target="_blank" rel="noreferrer"
                     style={{ fontSize: "var(--fs-10)", color: "var(--acc)" }}>
                    {String(r.source_url).slice(0, 70)}
                  </a>
                )}
              </div>
            ))}
          </div>
          <div style={{ ...S.sub, fontSize: "var(--fs-11)" }}>
            查看资料时，留意来源、日期和适用范围。
          </div>
        </>
      )}

      <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
        <button style={S.btnPrimary} onClick={onNext}>
          {rows ? "下一步 →" : "跳过 →"}
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Step 3 — Done
// ---------------------------------------------------------------------------

function StepDone({ onFinish }: { onFinish: () => void }) {
  return (
    <>
      <div
        style={{
          textAlign: "center",
          padding: "20px 0",
        }}
      >
        <div style={{ fontSize: 40, marginBottom: 16 }}>✓</div>
        <div style={{ ...S.title, textAlign: "center" }}>配置完成</div>
        <div style={{ ...S.sub, textAlign: "center" }}>
          IvyeaOps 已就绪。随时可以在「系统配置」页修改或补充任何设置。
        </div>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "1fr 1fr 1fr",
            gap: 8,
            margin: "20px 0",
          }}
        >
          {[
            ["工作台", "在账户菜单重看新手引导"],
            ["系统配置", "随时补充密钥和集成路径"],
            ["市场调研", "开始你的第一次 ASIN 分析"],
          ].map(([name, desc]) => (
            <div
              key={name}
              style={{
                padding: "10px",
                background: "var(--bg2)",
                border: "1px solid var(--b)",
                borderRadius: 6,
                textAlign: "left",
              }}
            >
              <div style={{ fontSize: "var(--fs-11)", color: "var(--acc)", marginBottom: 4 }}>{name}</div>
              <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)" }}>{desc}</div>
            </div>
          ))}
        </div>
        <button style={S.btnPrimary} onClick={onFinish}>
          进入工作台 →
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Main wizard
// ---------------------------------------------------------------------------

export default function Setup({ checks }: { checks: SetupChecks }) {
  const [error, setError] = useState("");
  const [step, setStep] = useState(0);
  const TOTAL = 6;

  const next = () => setStep((s) => Math.min(s + 1, TOTAL - 1));

  const finish = async () => {
    try {
      await completeSetup();
    } catch (e) {
      setError(errText(e,"未能保存完成状态，请重试"));
      return;
    }
    writePreference("ivyea-tour:/console","1");
    window.location.replace("/");
  };

  const STEP_LABELS = ["欢迎", "Agent", "连接", "图片生成", "试跑", "完成"];

  return (
    <div style={S.page}>
      {/* 连接那一步放的是卡片网格，540 宽挤成一列太长，放宽一些 */}
      <div style={step === 2 ? { ...S.card, maxWidth: 760 } : S.card}>
        <div style={S.stepHeader}>
          设置向导 · {STEP_LABELS[step]} ({step + 1} / {TOTAL})
        </div>
        <StepDots current={step} total={TOTAL} />
        {error && <p role="alert">{error}</p>}

        {step === 0 && <StepWelcome onNext={next} />}
        {step === 1 && <StepAgents checks={checks} onNext={next} />}
        {step === 2 && <StepConnect onNext={next} />}
        {step === 3 && <StepApiKeys checks={checks} onNext={next} />}
        {step === 4 && <StepTryIt onNext={next} />}
        {step === 5 && <StepDone onFinish={finish} />}
      </div>
    </div>
  );
}
