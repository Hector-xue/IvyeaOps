// ivyea-agent 知识库：检索状态、知识卡 / 文件、治理（变更、评审、发布、证据）、上传与导入。
import { api } from "./client";

export type RetrievalStatus = {
  ok: boolean;
  index: {
    enabled?: boolean;
    backend?: string;
    chunks?: number;
    knowledge_cards?: number;
    memory_chunks?: number;
    needs_rebuild?: boolean;
    [key: string]: any;
  };
};

export type RetrievalEmbeddings = {
  ok: boolean;
  embeddings: {
    configured_backend?: string;
    active_backend?: string;
    semantic_enabled?: boolean;
    vector_kind?: string;
    model?: string;
    model_path?: string;
    package_available?: boolean;
    offline_model_available?: boolean;
    fallback_reason?: string;
    [key: string]: any;
  };
};

export type KnowledgeUpload = {
  id: string;
  filename: string;
  title: string;
  raw_path: string;
  extracted_path: string;
  size: number;
  created_at: string;
  source_url?: string;
  source_type?: string;
  tags?: string[];
  card_id?: string;
  warnings?: string[];
  text_chars?: number;
  import_status?: string;
};

export type KnowledgeDraft = {
  ok: boolean;
  action: string;
  card_id: string;
  title: string;
  source_type: string;
  source_url?: string;
  diff?: string;
  warnings?: string[];
  review_required?: boolean;
  old_hash?: string;
  new_hash?: string;
};

export type KnowledgeCard = {
  id: string;
  title: string;
  path?: string;
  tags?: string[];
  source_type?: string;
  source_url?: string;
  body_hash?: string;
};

export type KnowledgeDirectoryImport = {
  ok: boolean;
  import: {
    ok: boolean;
    root: string;
    namespace: string;
    confirm: boolean;
    scanned_files: number;
    candidates: Array<{
      source_path: string;
      target_path: string;
      action: string;
      card_id: string;
      title: string;
      size: number;
      text_chars?: number;
      warnings?: string[];
    }>;
    summary: {
      candidate_files: number;
      skipped_files: number;
      create: number;
      update: number;
      noop: number;
      imported: number;
      unchanged: number;
      limit_reached?: boolean;
    };
    indexes?: any;
  };
};

export type KnowledgeReviewStatus = "pending" | "approved" | "rejected" | "superseded";

export type KnowledgeChange = {
  event_id: string;
  id: string;
  title?: string;
  url?: string;
  checked_at?: string;
  content_hash?: string;
  diff?: string;
  authority_tier?: string;
  evidence_class?: string;
  category?: string;
  topics?: string[];
  marketplaces?: string[];
  locales?: string[];
  review_status: KnowledgeReviewStatus;
  reviewed_at?: string;
  reviewer?: string;
  reviewer_source?: string;
  review_identity_verified?: boolean;
  review_note?: string;
  published?: boolean;
  published_at?: string;
  published_card_id?: string;
  ready_for_import_draft?: boolean;
};

export type KnowledgeCoverageRequirement = {
  domain: string;
  marketplace: string;
  status: "strong" | "review_due" | "governed" | "synthesis_only" | "gap" | string;
  covered: boolean;
  primary_current: boolean;
  card_ids: string[];
  source_urls: string[];
};

export type KnowledgeGovernance = {
  ok: boolean;
  healthy: boolean;
  summary: {
    pending_reviews: number;
    approved_not_published: number;
    published_changes?: number;
    coverage_gaps: number;
    stale_cards: number;
    monitor_errors: number;
    monitor_overdue: number;
    conflicts: number;
    unverified_approved?: number;
  };
  reviews: { summary: Record<string, number>; changes: KnowledgeChange[] };
  coverage: {
    summary: Record<string, number>;
    requirements: KnowledgeCoverageRequirement[];
    policy?: string;
  };
  freshness: {
    summary: {
      cards: number;
      card_freshness: Record<string, number>;
      monitor_sources: number;
      monitor_status: Record<string, number>;
    };
    cards_requiring_review: any[];
    sources: any[];
  };
  conflicts: any[];
};

export type KnowledgeQuality = {
  ok: boolean;
  quality: {
    ok: boolean;
    summary: {
      cases: number;
      passed: number;
      failed: number;
      pass_rate: number;
      domains: Record<string, { cases: number; passed: number }>;
    };
    results: Array<{
      id: string;
      domain: string;
      ok: boolean;
      query: string;
      ids: string[];
      matched_ranks: Record<string, number | null>;
      risk: string;
      checks: Record<string, boolean>;
    }>;
  };
};

export type KnowledgeChangePacket = {
  event: KnowledgeChange;
  snapshot_excerpt: string;
  snapshot_chars: number;
  snapshot_truncated: boolean;
  candidates: Array<KnowledgeCard & { category?: string; score: number; exact_source: boolean }>;
  target: (KnowledgeCard & { body: string; license?: string }) | null;
  selection_required: boolean;
  publication_boundary: string;
};

export type KnowledgeEvidencePayload = {
  authorized: boolean;
  rights_confirmed: boolean;
  kind: string;
  marketplace: string;
  title?: string;
  source_url?: string;
  content?: string;
  exact_message?: string;
  account_id?: string;
  case_id?: string;
  notification_id?: string;
  order_id?: string;
  claim_id?: string;
  settlement_id?: string;
  transaction_id?: string;
  asin?: string;
  sku?: string;
  product_type?: string;
  error_code?: string;
  account_status?: string;
  policy?: string;
  program?: string;
  report_type?: string;
  record_type?: string;
  currency?: string;
  registration_stage?: string;
  document_request?: string;
  confirm?: boolean;
  rebuild?: boolean;
};

export async function ivyeaRetrievalStatus() {
  const { data } = await api.get<RetrievalStatus>("/ivyea-agent/retrieval/status");
  return data;
}

export async function ivyeaRetrievalEmbeddings() {
  const { data } = await api.get<RetrievalEmbeddings>("/ivyea-agent/retrieval/embeddings");
  return data;
}

export async function ivyeaRetrievalSync() {
  const { data } = await api.post<any>("/ivyea-agent/retrieval/sync", {}, { timeout: 180000 });
  return data;
}

export async function ivyeaKnowledgeFiles(limit = 500) {
  const { data } = await api.get<{
    ok: boolean;
    uploads: { path: string; name: string; size: number; kind: string; mtime: number }[];
    cards: KnowledgeCard[];
    history: KnowledgeUpload[];
  }>("/ivyea-agent/knowledge/files", { params: { limit } });
  return data;
}

/**
 * 读一份知识库文件/卡片的正文 —— composer 的 @ 引用靠它把内容真的带进本轮。
 * ⚠️ 正文在 `file.content` 里，不是顶层 `content`（照顶层取会静默拿到空字符串，
 * 结果就是"引用了但什么都没带进去"，实测踩过）。
 */
export async function ivyeaKnowledgeFile(path: string) {
  const { data } = await api.get<{
    ok: boolean;
    file?: { path: string; name: string; size: number; mtime: number; content: string };
  }>("/ivyea-agent/knowledge/file", { params: { path } });
  return { ok: data.ok, content: String(data.file?.content || ""), name: data.file?.name || "" };
}

/**
 * 一张知识卡的原文。供任务台里「引用来源 → 查看原文」用。
 *
 * 治理卡与用户上传的文档在互联网上没有原文，引用行给的是 `ivyea://knowledge/<id>`
 * 这类内部协议 —— 渲染器出于安全不放行（伪协议防线），此前就成了点不动的死文本。
 * 原文一直在系统里，这个接口把它取出来。
 */
export async function ivyeaKnowledgeCard(id: string) {
  const { data } = await api.get<{
    ok: boolean;
    card?: { id?: string; title?: string; body?: string; content?: string; summary?: string };
  }>(`/ivyea-agent/knowledge/cards/${encodeURIComponent(id)}`);
  const c = data.card || {};
  return {
    ok: data.ok,
    title: String(c.title || id),
    content: String(c.body || c.content || c.summary || ""),
  };
}

export async function ivyeaKnowledgeSearch(q: string, limit = 8) {
  const { data } = await api.get<{ ok: boolean; results: any[] }>("/ivyea-agent/knowledge/search", {
    params: { q, limit },
  });
  return data;
}

export async function ivyeaKnowledgeWatchlist() {
  const { data } = await api.get<{ ok: boolean; summary: any; sources: any[] }>("/ivyea-agent/knowledge/watchlist");
  return data;
}

export async function ivyeaKnowledgeGovernance() {
  const { data } = await api.get<KnowledgeGovernance>("/ivyea-agent/knowledge/governance");
  return data;
}

export async function ivyeaKnowledgeCoverage() {
  const { data } = await api.get<{ ok: boolean; coverage: KnowledgeGovernance["coverage"] }>(
    "/ivyea-agent/knowledge/coverage",
  );
  return data;
}

export async function ivyeaKnowledgeFreshness() {
  const { data } = await api.get<{ ok: boolean; freshness: KnowledgeGovernance["freshness"] }>(
    "/ivyea-agent/knowledge/freshness",
  );
  return data;
}

export async function ivyeaKnowledgeQuality() {
  // 质量评测是全量跑一遍用例，可超过 axios 默认 30s
  const { data } = await api.get<KnowledgeQuality>("/ivyea-agent/knowledge/quality", { validateStatus: () => true, timeout: 120000 });
  // A completed benchmark can legitimately return ok=false with full results.
  if (!data?.quality?.summary || !Array.isArray(data.quality.results)) {
    const detail = (data as { detail?: unknown })?.detail;
    throw new Error(typeof detail === "string" ? detail : "无法读取质量评测结果");
  }
  return data;
}

export async function ivyeaKnowledgeChanges(status = "", limit = 100) {
  const { data } = await api.get<{
    ok: boolean;
    summary: Record<string, number>;
    changes: KnowledgeChange[];
    review_required: boolean;
  }>("/ivyea-agent/knowledge/changes", { params: { status, limit } });
  return data;
}

export async function ivyeaKnowledgeReviews(eventId = "", limit = 100) {
  const { data } = await api.get<{ ok: boolean; summary: any; reviews: any[] }>(
    "/ivyea-agent/knowledge/reviews",
    { params: { event_id: eventId, limit } },
  );
  return data;
}

export async function ivyeaKnowledgePublications(eventId = "", limit = 100) {
  const { data } = await api.get<{ ok: boolean; summary: any; publications: any[] }>(
    "/ivyea-agent/knowledge/publications",
    { params: { event_id: eventId, limit } },
  );
  return data;
}

export async function ivyeaKnowledgeEvidence(limit = 100) {
  const { data } = await api.get<{ ok: boolean; summary: any; evidence: any[] }>(
    "/ivyea-agent/knowledge/evidence", { params: { limit } },
  );
  return data;
}

export async function ivyeaKnowledgeEvidenceDraft(payload: KnowledgeEvidencePayload) {
  const { data } = await api.post<any>("/ivyea-agent/knowledge/evidence/draft", payload);
  return data;
}

export async function ivyeaKnowledgeEvidenceApply(payload: KnowledgeEvidencePayload) {
  const { data } = await api.post<any>("/ivyea-agent/knowledge/evidence/apply", payload, { timeout: 120000 });
  return data;
}

export async function ivyeaKnowledgeReviewChange(params: {
  eventId: string;
  decision: Exclude<KnowledgeReviewStatus, "pending">;
  reviewer?: string;
  note?: string;
  confirm: boolean;
}) {
  const { data } = await api.post<any>("/ivyea-agent/knowledge/changes/review", {
    event_id: params.eventId,
    decision: params.decision,
    reviewer: params.reviewer || "local-operator",
    note: params.note || "",
    confirm: params.confirm,
  });
  return data;
}

export async function ivyeaKnowledgeChangePacket(eventId: string, cardId = "") {
  const { data } = await api.get<{ ok: boolean; packet: KnowledgeChangePacket }>(
    `/ivyea-agent/knowledge/changes/${encodeURIComponent(eventId)}/packet`,
    { params: { card_id: cardId } },
  );
  return data;
}

export async function ivyeaKnowledgeChangeDraft(params: {
  eventId: string;
  cardId?: string;
  newCardId?: string;
  title?: string;
  body: string;
}) {
  const { data } = await api.post<any>("/ivyea-agent/knowledge/changes/draft", {
    event_id: params.eventId,
    card_id: params.cardId || "",
    new_card_id: params.newCardId || "",
    title: params.title || "",
    body: params.body,
  });
  return data;
}

export async function ivyeaKnowledgeChangeApply(params: {
  eventId: string;
  cardId?: string;
  newCardId?: string;
  title?: string;
  body: string;
  confirm: boolean;
  rebuild?: boolean;
}) {
  const { data } = await api.post<any>("/ivyea-agent/knowledge/changes/apply", {
    event_id: params.eventId,
    card_id: params.cardId || "",
    new_card_id: params.newCardId || "",
    title: params.title || "",
    body: params.body,
    confirm: params.confirm,
    rebuild: params.rebuild !== false,
  }, { timeout: 120000 });
  return data;
}

export async function ivyeaKnowledgeSync(sourceIds: string[] = [], force = false) {
  const { data } = await api.post<any>("/ivyea-agent/knowledge/sync", {
    source_ids: sourceIds,
    force,
  }, { timeout: 120000 });
  return data;
}

export async function ivyeaKnowledgeApplyText(params: {
  title: string;
  body: string;
  tags?: string;
  sourceType?: string;
  sourceUrl?: string;
  id?: string;
  rebuild?: boolean;
}) {
  const tags = (params.tags || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  const { data } = await api.post<{
    ok: boolean;
    result: {
      applied?: boolean;
      action?: string;
      card?: KnowledgeCard;
      draft?: KnowledgeDraft;
      error?: string;
    };
  }>(
    "/ivyea-agent/knowledge/update/apply",
    {
      id: params.id || "",
      title: params.title,
      body: params.body,
      source_type: params.sourceType || "user",
      source_url: params.sourceUrl || "",
      tags,
      confirm: true,
      rebuild: params.rebuild !== false,
    },
    { timeout: 120000 },
  );
  return data;
}

/** 这一轮带下去的会话附件（只这次对话用，**不进知识库**）。 */
export type SessionFile = { name: string; text: string; chars: number;
                            truncated: boolean;
                            /** 原件的站内下载地址；存不下时是空串（不影响这一轮能用）。 */
                            url: string };

/**
 * 上传一份文档，只抽正文、不进知识库。
 *
 * 和 `ivyeaKnowledgeUpload` 是两条完全不同的路，别混：那条会把文件存进知识库、
 * 建索引、永久留着；这条什么都不留，抽完正文就把字交回来，随下一条消息作为
 * attachment 带给 agent，下次对话就没有了。用户的原话是「有些文件只是会话的时候
 * 用，并不需要纳入知识库」。
 */
export async function ivyeaSessionFile(file: File): Promise<SessionFile> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post<{ ok: boolean } & SessionFile>(
    "/ivyea-agent/session-files", form,
    { headers: { "Content-Type": "multipart/form-data" } });
  return { name: data.name, text: data.text, chars: data.chars,
           truncated: !!data.truncated, url: data.url || "" };
}

export async function ivyeaKnowledgeUpload(params: {
  file: File;
  title?: string;
  id?: string;
  sourceUrl?: string;
  sourceType?: string;
  tags?: string;
  confirm?: boolean;
  rebuild?: boolean;
}) {
  const form = new FormData();
  form.append("file", params.file);
  form.append("title", params.title || "");
  form.append("id", params.id || "");
  form.append("source_url", params.sourceUrl || "");
  form.append("source_type", params.sourceType || "user");
  form.append("tags", params.tags || "");
  form.append("confirm", params.confirm ? "true" : "false");
  form.append("rebuild", params.rebuild === false ? "false" : "true");
  const { data } = await api.post<{
    ok: boolean;
    upload: KnowledgeUpload;
    extraction: { text_chars: number; warnings?: string[]; preview?: string };
    draft: KnowledgeDraft;
    apply?: any;
  }>("/ivyea-agent/knowledge/upload", form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000,
  });
  return data;
}

export async function ivyeaKnowledgeApplyUpload(uploadId: string, confirm = true, rebuild = true) {
  const { data } = await api.post<{
    ok: boolean;
    upload: KnowledgeUpload;
    draft: KnowledgeDraft;
    result: any;
  }>("/ivyea-agent/knowledge/uploads/apply", {
    upload_id: uploadId,
    confirm,
    rebuild,
  });
  return data;
}

export async function ivyeaKnowledgeImportDirectory(params?: {
  root?: string;
  namespace?: string;
  confirm?: boolean;
  rebuild?: boolean;
  maxFiles?: number;
}) {
  const { data } = await api.post<KnowledgeDirectoryImport>(
    "/ivyea-agent/knowledge/import-directory",
    {
      root: params?.root || "",
      namespace: params?.namespace || "gbrain",
      confirm: !!params?.confirm,
      rebuild: params?.rebuild !== false,
      max_files: params?.maxFiles || 1000,
    },
    { timeout: 180000 },
  );
  return data;
}
