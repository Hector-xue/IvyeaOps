// 竞品拆解结果：拆了谁（原文标题 + 结构读数）、几家的共同打法、空白点、我们标题/亮点该怎么写，
// 以及哪一步没做成（抓不到页面 / 看不了图 / 模型没回答）——失败照实列出，不藏。
import type { CompetitorTeardown as Teardown } from "../../../types/listing";

function List({ title, items }: { title: string; items?: string[] }) {
  if (!items?.length) return null;
  return (
    <div className="lst-ct-list">
      <strong>{title}</strong>
      {items.map((v, i) => <div key={i}>· {v}</div>)}
    </div>
  );
}

export default function CompetitorTeardown({ data }: { data: Teardown }) {
  const td = data.teardown || {};
  const perAsin = new Map((td.competitors || []).map((c) => [c.asin, c]));
  return (
    <section className="card lst-copy-block lst-ct" data-testid="competitor-teardown">
      <header><span>竞品拆解（{data.competitors.length} 家）</span></header>

      {data.competitors.map((c) => {
        const a = perAsin.get(c.asin);
        return (
          <div key={c.asin} className="lst-ct-row">
            <div className="lst-ct-head">
              <code>{c.asin}</code>
              <span className={c.structure.title_over_limit ? "lst-ct-over" : "lst-muted"}>
                标题 {c.structure.title_len} 字符{c.structure.title_over_limit ? "（超 75）" : ""}
                · 五点 {c.structure.bullet_count} 条，{c.structure.bullets_with_header} 条有小标题
              </span>
            </div>
            <div className="lst-ct-title">{c.title}</div>
            {a?.title_formula && <div className="lst-ct-kv"><em>标题公式</em>{a.title_formula}</div>}
            {!!a?.angles?.length && <div className="lst-ct-kv"><em>主打</em>{a.angles.join("；")}</div>}
            {!!a?.weaknesses?.length && <div className="lst-ct-kv"><em>弱点</em>{a.weaknesses.join("；")}</div>}
            {c.image_notes && <div className="lst-ct-kv"><em>主图</em>{c.image_notes}</div>}
          </div>
        );
      })}

      {data.common_terms.length > 0 && (
        <div className="lst-ct-kv">
          <em>都在用的词</em>
          {data.common_terms.slice(0, 15).map((t) => `${t.term}×${t.competitors}`).join("  ")}
        </div>
      )}
      <List title="共同打法" items={td.shared_playbook} />
      <List title="没人讲清楚、可以抢的点" items={td.gaps} />
      {td.title_advice && <div className="lst-ct-kv"><em>我们的标题</em>{td.title_advice}</div>}
      {td.highlights_advice && <div className="lst-ct-kv"><em>商品亮点</em>{td.highlights_advice}</div>}

      {data.errors.length > 0 && (
        <div className="lst-callout warn lst-ct-errors">
          <strong>没做成的部分</strong>
          {data.errors.map((e, i) => <div key={i}>· {e}</div>)}
        </div>
      )}
    </section>
  );
}
