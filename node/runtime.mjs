import { randomUUID } from "node:crypto";
import { AuthError, readJson, writeJson } from "./auth.mjs";
import { RuntimeMcpError, createRuntimeMcpRegistry } from "./runtime-mcp.mjs";
import { ProviderError, ProviderUnavailable, createProvider } from "./runtime-provider.mjs";
import { RuntimeStore } from "./runtime-store.mjs";
import { LiveStreamRegistry } from "./runtime-stream.mjs";
import { blockedBusinessRoute, runtimeSafety } from "./runtime-safety.mjs";

const SESSION_RE = /^(?:|[A-Za-z0-9_-]{1,120})$/;
const MESSAGE_MAX = 20_000;
const INJECT_MAX = 8_000;
const KEEP_TASK_MS = 10 * 60 * 1000;
const ATTACHMENT_MAX = 4;
const ATTACHMENT_TEXT_MAX = 8_000;
const TURN_ID_MAX = 120;
const TASK_ID_MAX = 120;
const WORKSPACE_MAX = 1_000;
const ASIN_MAX = 80;
const SKILL_MAX = 200;
const MODEL_MAX = 200;

function principalOwner(principal) {
  return String(principal?.email || principal?.id || "anonymous");
}

function isAdmin(principal) {
  return String(principal?.role || "").toLowerCase() === "admin";
}

function safeJson(value, fallback = {}) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : fallback;
}

function safeError(error) {
  if (error instanceof ProviderUnavailable) {
    return { status: 503, code: error.reason || "provider_unavailable", detail: "Node runtime provider is unavailable" };
  }
  if (error instanceof ProviderError) {
    return { status: error.status >= 400 && error.status < 600 ? error.status : 502, code: error.code || "provider_error", detail: "Node runtime provider request failed" };
  }
  if (error?.name === "AbortError") return { status: 499, code: "cancelled", detail: "runtime task cancelled" };
  return { status: 502, code: "runtime_error", detail: "Node runtime task failed" };
}

function publicProviderHealth(provider) {
  let health = {};
  try { health = safeJson(provider?.health?.(), {}); } catch { health = {}; }
  const capabilities = safeJson(health.capabilities, {});
  return {
    provider: typeof health.provider === "string" && health.provider ? health.provider : null,
    configured: Boolean(health.configured),
    available: Boolean(health.available),
    model: typeof health.model === "string" && health.model ? health.model : null,
    reason: typeof health.reason === "string" && /^[a-z0-9_.-]{1,80}$/i.test(health.reason) ? health.reason : null,
    external_enabled: Boolean(health.external_enabled),
    capabilities: {
      chat: Boolean(capabilities.chat ?? true),
      stream: Boolean(capabilities.stream ?? true),
      sessions: true,
      tools: Boolean(capabilities.tools),
      vision: Boolean(capabilities.vision),
    },
  };
}

function completionText(completion) {
  if (typeof completion === "string") return completion;
  return String(completion?.text || completion?.content || "");
}

function completionMeta(completion, model) {
  const value = safeJson(completion, {});
  return {
    usage: safeJson(value.usage, {}),
    finish_reason: String(value.finish_reason || ""),
    model: String(value.model || model || ""),
  };
}

function messagesForProvider(store, sessionId, system, message) {
  const history = store.listMessages(sessionId, { limit: 500 }).map((row) => ({ role: row.role, content: row.content }));
  const messages = [];
  if (system) messages.push({ role: "system", content: String(system).slice(0, MESSAGE_MAX) });
  messages.push(...history);
  if (!history.length || history[history.length - 1]?.role !== "user" || history[history.length - 1]?.content !== message) {
    messages.push({ role: "user", content: message });
  }
  return messages;
}

function chatMessageContent(body) {
  const attachments = Array.isArray(body.attachments) ? body.attachments : [];
  const parts = [String(body.message || "")];
  for (const attachment of attachments) {
    const text = String(attachment?.text || "").trim();
    if (!text) continue;
    const kind = attachment?.kind === "document" ? "附件" : "附图";
    const name = String(attachment?.name || "").trim();
    parts.push(`[${kind}${name ? `：${name}` : ""}]\n${text}`);
  }
  return parts.join("\n\n");
}

function hasOwn(body, key) {
  return Object.prototype.hasOwnProperty.call(body, key);
}

function validateBoolean(body, key) {
  if (hasOwn(body, key) && typeof body[key] !== "boolean") {
    throw new RuntimeHttpError(422, `${key} must be a boolean`, `invalid_${key}`);
  }
}

function validateString(body, key, max) {
  if (!hasOwn(body, key)) return;
  if (typeof body[key] !== "string" || body[key].length > max) {
    throw new RuntimeHttpError(422, `${key} must be a string of at most ${max} characters`, `invalid_${key}`);
  }
}

function validateInteger(body, key, { min = -Infinity, max = Infinity } = {}) {
  if (!hasOwn(body, key)) return;
  if (typeof body[key] !== "number" || !Number.isInteger(body[key]) || body[key] < min || body[key] > max) {
    throw new RuntimeHttpError(422, `${key} must be an integer between ${min} and ${max}`, `invalid_${key}`);
  }
}

function validateObject(body, key) {
  if (!hasOwn(body, key)) return;
  if (!body[key] || typeof body[key] !== "object" || Array.isArray(body[key])) {
    throw new RuntimeHttpError(422, `${key} must be an object`, `invalid_${key}`);
  }
}

function validateChatAttachments(body) {
  if (!hasOwn(body, "attachments")) return;
  if (!Array.isArray(body.attachments) || body.attachments.length > ATTACHMENT_MAX) {
    throw new RuntimeHttpError(422, `attachments must contain at most ${ATTACHMENT_MAX} items`, "invalid_attachments");
  }
  for (const attachment of body.attachments) {
    if (!attachment || typeof attachment !== "object" || Array.isArray(attachment)) {
      throw new RuntimeHttpError(422, "attachments must contain objects", "invalid_attachments");
    }
    const kind = attachment.kind === undefined ? "image" : attachment.kind;
    if (typeof kind !== "string" || !["image", "document"].includes(kind)) {
      throw new RuntimeHttpError(422, "attachment kind must be image or document", "invalid_attachments");
    }
    for (const [key, max] of [["name", 200], ["ref", 200], ["by", 120], ["text", ATTACHMENT_TEXT_MAX]]) {
      if (attachment[key] !== undefined && (typeof attachment[key] !== "string" || attachment[key].length > max)) {
        throw new RuntimeHttpError(422, `attachment ${key} is invalid`, "invalid_attachments");
      }
    }
  }
}

export class RuntimeService {
  constructor({ dataDir, authService = null, provider, fetchImpl, env, settings, store, mcpRegistry, mcpTools, live } = {}) {
    this.dataDir = dataDir;
    this.authService = authService;
    this.provider = provider || createProvider({ dataDir, fetchImpl, env, settings });
    this.store = store || new RuntimeStore({ dataDir });
    this.mcp = mcpRegistry || createRuntimeMcpRegistry({ tools: mcpTools || [] });
    this.live = live || new LiveStreamRegistry();
    this.safety = runtimeSafety({ env, settings });
    this.tasks = new Map();
    this.waiters = new Map();
  }

  close() {
    for (const task of this.tasks.values()) task.controller.abort();
    this.tasks.clear();
    for (const waiter of this.waiters.values()) waiter.resolve({ choice: "abort", reason: "runtime_closed" });
    this.waiters.clear();
    this.live.close();
    this.store.close();
  }

  health() {
    const provider = publicProviderHealth(this.provider);
    return {
      status: provider.available ? "ok" : "unavailable",
      runtime: "node-native",
      provider,
      configured: provider.configured,
      available: provider.available,
      model: provider.model ? { provider: provider.provider, model: provider.model } : null,
      capabilities: {
        chat: true,
        stream: true,
        sessions: true,
        checkpoints: true,
        cancel: true,
        resume: false,
        resume_scope: "same_process_pending_only",
        mcp_registry: true,
        mcp_external: false,
        permission_interrupts: true,
        question_interrupts: true,
      },
      boundaries: {
        process_restart_live_tasks: "not_recovered",
        production_mcp_commands: "disabled",
        business_tools: "fastapi_sidecar",
        unmigrated: [
          "/api/ivyea-agent/*",
          "knowledge",
          "vision",
          "Amazon/Lingxing business tools",
          "reports",
          "CLI/PTY",
          "production MCP",
        ],
        listing_sellersprite: this.safety,
      },
    };
  }

  _principal(request) {
    if (!this.authService) return { id: "anonymous", email: "anonymous", role: "anonymous", permissions: [] };
    try {
      return this.authService.principal(request);
    } catch (error) {
      if (error instanceof AuthError) throw error;
      throw new AuthError(401, "not authenticated");
    }
  }

  _assertAccess(sessionId, principal) {
    const session = this.store.getSession(sessionId);
    if (!session) throw new RuntimeHttpError(404, "session not found", "session_not_found");
    if (!isAdmin(principal) && session.owner !== principalOwner(principal)) {
      throw new RuntimeHttpError(403, "session access denied", "session_forbidden");
    }
    return session;
  }

  _createOrGetSession(body, principal) {
    const requested = String(body.session_id || "").trim();
    if (requested && !SESSION_RE.test(requested)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    if (requested) return this._assertAccess(requested, principal);
    const health = publicProviderHealth(this.provider);
    return this.store.createSession({
      id: randomUUID(),
      owner: principalOwner(principal),
      provider: health.provider || "",
      model: health.model || "",
      meta: { persist: body.persist !== false, runtime: "node-native" },
    });
  }

  _sessionSummary(session) {
    const messages = this.store.listMessages(session.id, { limit: 500 });
    const firstUser = messages.find((message) => message.role === "user");
    return {
      id: session.id,
      created: session.created,
      updated: session.updated,
      status: session.status,
      provider: session.provider,
      model: session.model,
      turns: messages.filter((message) => message.role === "user").length,
      preview: String(firstUser?.content || "").slice(0, 160),
    };
  }

  _taskState(taskId) {
    return this.tasks.get(taskId) || null;
  }

  _publish(sessionId, event, data = {}, turnId = "") {
    const payload = safeJson(data);
    if (turnId && !hasOwn(payload, "turn_id")) payload.turn_id = turnId;
    return this.live.publish(sessionId, event, payload);
  }

  async _providerInterrupt({ sessionId, principal, taskId, turnId, kind, payload, signal } = {}) {
    const interrupt = this.createInterrupt({ sessionId, principal, kind, payload, turnId });
    this.store.updateTask(taskId, { status: "waiting" });
    const response = await this._waitForInterrupt(interrupt, signal, turnId);
    if (signal?.aborted || response?.reason === "cancelled") {
      throw Object.assign(new Error("cancelled"), { name: "AbortError" });
    }
    if (response?.reason === "expired") {
      const code = kind === "question" ? "question_timeout" : "permission_timeout";
      throw new ProviderError(`${kind} interrupt expired`, { status: 408, code });
    }
    this.store.updateTask(taskId, { status: "running" });
    if (kind === "question") {
      if (!response?.answers || typeof response.answers !== "object" || Array.isArray(response.answers) || !Object.keys(response.answers).length) {
        throw new ProviderError("question answers are required", { status: 400, code: "invalid_question" });
      }
    } else if (!["approve", "session"].includes(response?.choice)) {
      throw new ProviderError("provider tool call was not approved", { status: 409, code: "permission_not_approved" });
    }
    return response;
  }

  _providerComplete(messages, body, signal) {
    if (typeof this.provider.complete === "function") return this.provider.complete({
      messages,
      signal,
      model: body.model,
      temperature: body.temperature,
      max_tokens: body.max_tokens,
    });
    if (typeof this.provider.chat === "function") return this.provider.chat({ messages, signal, body });
    throw new ProviderUnavailable("provider_chat_missing");
  }

  async *_providerStream(messages, body, signal) {
    if (typeof this.provider.stream === "function") {
      yield* this.provider.stream({ messages, signal, model: body.model, temperature: body.temperature, max_tokens: body.max_tokens });
      return;
    }
    if (typeof this.provider.chatStream === "function") {
      yield* this.provider.chatStream({ messages, signal, body });
      return;
    }
    const completion = await this._providerComplete(messages, body, signal);
    yield { type: "completion", completion };
  }

  createInterrupt({ sessionId, principal, kind, payload = {}, expiresAt = Date.now() + 5 * 60_000, turnId = "" } = {}) {
    const session = this._assertAccess(sessionId, principal || { id: "anonymous", role: "anonymous" });
    const interrupt = this.store.createInterrupt({
      requestId: randomUUID(),
      sessionId: session.id,
      owner: session.owner,
      kind,
      payload: safeJson(payload),
      expiresAt,
    });
    const event = kind === "permission" ? "permission_request" : "question_request";
    this._publish(session.id, event, {
      request_id: interrupt.request_id,
      session_id: session.id,
      ...(safeJson(payload)),
      expires_at: interrupt.expires_at,
    }, turnId);
    return interrupt;
  }

  async _waitForInterrupt(interrupt, signal, turnId = "") {
    const requestId = interrupt.request_id;
    return await new Promise((resolve) => {
      let timer;
      const finish = (value) => {
        if (timer) clearTimeout(timer);
        this.waiters.delete(requestId);
        signal?.removeEventListener("abort", onAbort);
        resolve(value);
      };
      const onAbort = () => {
        this.store.resolveInterrupt(requestId, {
          expectedKind: interrupt.kind,
          sessionId: interrupt.session_id,
          response: interrupt.kind === "question"
            ? { answers: {}, reason: "cancelled" }
            : { choice: "abort", reason: "cancelled" },
        });
        finish(interrupt.kind === "question"
          ? { answers: {}, reason: "cancelled" }
          : { choice: "abort", reason: "cancelled" });
      };
      this.waiters.set(requestId, { resolve: finish });
      const timeout = Math.max(1, Number(interrupt.expires_at || Date.now() + 300_000) - Date.now());
      timer = setTimeout(() => {
        const current = this.store.getInterrupt(requestId);
        if (current?.status === "pending") {
          this.store.resolveInterrupt(requestId, {
            expectedKind: interrupt.kind,
            sessionId: interrupt.session_id,
            response: interrupt.kind === "question"
              ? { answers: {}, reason: "expired" }
              : { choice: "deny", reason: "expired" },
          });
        }
        this._publish(interrupt.session_id, `${interrupt.kind}_timeout`, {
          request_id: requestId,
          reason: "expired",
        }, turnId);
        finish(interrupt.kind === "question"
          ? { answers: {}, reason: "expired" }
          : { choice: "deny", reason: "expired" });
      }, timeout);
      timer.unref?.();
      signal?.addEventListener("abort", onAbort, { once: true });
    });
  }

  async _executeTurn({ taskId, session, principal, body, stream, persisted = true, temporary = false }) {
    const task = this._taskState(taskId);
    const signal = task.controller.signal;
    const providerHealth = publicProviderHealth(this.provider);
    const sessionId = session.id;
    const turnId = task.turnId;
    let text = "";
    let completion = {};
    let terminal = "error";
    const setSessionStatus = (status) => {
      if (persisted || temporary) this.store.setSessionStatus(sessionId, status);
    };
    const publish = (event, data = {}) => this._publish(sessionId, event, data, turnId);
    const safeAttachmentMetadata = Array.isArray(body.attachments)
      ? body.attachments.map((item) => ({
        kind: item.kind || "image",
        name: item.name || "",
        ref: item.ref || "",
        by: item.by || "",
      }))
      : [];
    const interruptPayload = (chunk, fallbackKind) => {
      const source = safeJson(chunk?.payload || chunk?.data || chunk, {});
      const payload = { ...source };
      delete payload.type;
      delete payload.data;
      delete payload.payload;
      if (!payload.questions && chunk?.questions) payload.questions = chunk.questions;
      if (!payload.options && chunk?.options) payload.options = chunk.options;
      if (fallbackKind === "question" && !payload.questions) payload.questions = [];
      return payload;
    };
    const handleProviderChunk = async (chunk) => {
      if (signal.aborted) throw Object.assign(new Error("cancelled"), { name: "AbortError" });
      const kind = chunk?.type === "question" || chunk?.type === "question_request"
        ? "question"
        : chunk?.type === "permission" || chunk?.type === "permission_request"
          ? "permission"
          : "";
      if (kind) {
        await this._providerInterrupt({
          sessionId,
          principal,
          taskId,
          turnId,
          kind,
          payload: interruptPayload(chunk, kind),
          signal,
        });
        return;
      }
      if (chunk?.type === "token" && chunk.text) {
        text += String(chunk.text);
        publish("token", { text: String(chunk.text) });
      } else if (chunk?.type === "completion") {
        completion = chunk.completion || {};
        if (!text) text = completionText(completion);
      } else if (chunk?.type === "meta") {
        completion = { ...completion, ...chunk };
      }
    };
    try {
      this.store.updateTask(taskId, { status: "running" });
      setSessionStatus("live");
      if (stream) {
        publish("live_begin", { running: true, started_ms: Date.now() });
        publish("start", {
          provider: providerHealth.provider,
          model: providerHealth.model,
          read_only: body.approval === "none" || body.plan_mode !== false,
          started_ms: Date.now(),
        });
      }
      const content = chatMessageContent(body);
      if (persisted) {
        this.store.addMessage(sessionId, {
          role: "user",
          content,
          metadata: { turn_id: turnId, attachments: safeAttachmentMetadata },
        });
      }
      const messages = messagesForProvider(this.store, sessionId, body.system, content);
      if (stream) {
        for await (const chunk of this._providerStream(messages, body, signal)) await handleProviderChunk(chunk);
      } else {
        completion = await this._providerComplete(messages, body, signal);
        text = completionText(completion);
        const deferredKind = completion?.question_request || completion?.question ? "question"
          : completion?.permission_request || completion?.permission ? "permission" : "";
        if (deferredKind) {
          const source = completion[`${deferredKind}_request`] || completion[deferredKind];
          await this._providerInterrupt({
            sessionId,
            principal,
            taskId,
            turnId,
            kind: deferredKind,
            payload: safeJson(source, {}),
            signal,
          });
          throw new ProviderError(`${deferredKind} completion cannot resume in non-stream mode`, {
            status: 501,
            code: `${deferredKind}_resume_not_supported`,
          });
        }
      }

      const calls = Array.isArray(completion?.tool_calls) ? completion.tool_calls : [];
      if (calls.length) {
        const call = calls[0];
        await this._providerInterrupt({
          sessionId,
          principal,
          taskId,
          turnId,
          kind: "permission",
          payload: {
            op_type: "provider_tool",
            title: "Provider requested a tool call",
            preview: call.name || "unregistered tool",
            options: [{ key: "approve", label: "Approve" }, { key: "deny", label: "Deny" }],
            destructive: false,
            risk: "R1",
          },
          signal,
        });
        // The native slice does not execute provider tool calls. Returning an
        // explicit failure keeps approval from masquerading as an external write.
        throw new ProviderError("provider tool execution remains on the FastAPI sidecar", {
          status: 501,
          code: "tool_execution_not_migrated",
        });
      }

      let checkpoint = null;
      const metadata = completionMeta(completion, providerHealth.model);
      if (persisted) {
        const assistant = this.store.addMessage(sessionId, {
          role: "assistant",
          content: text,
          metadata,
        });
        checkpoint = this.store.createCheckpoint(sessionId, {
          seq: assistant.seq,
          state: { task_id: taskId, status: "completed", text, model: metadata.model, turn_id: turnId },
        });
      }
      this.store.updateTask(taskId, {
        status: "completed",
        result: { text, session_id: sessionId, model: metadata, checkpoint_id: checkpoint?.id || null, persisted },
        checkpoint_id: checkpoint?.id || null,
      });
      setSessionStatus("idle");
      terminal = "final";
      const result = {
        ok: true,
        session_id: sessionId,
        text,
        persisted,
        turn_id: turnId,
        model: { provider: providerHealth.provider, model: metadata.model || providerHealth.model },
        usage: metadata.usage,
        task_id: taskId,
        checkpoint_id: checkpoint?.id || null,
      };
      if (stream) publish("final", result);
      return result;
    } catch (error) {
      const cancelled = signal.aborted || error?.name === "AbortError" || task.cancelRequested;
      if (cancelled) {
        this.store.updateTask(taskId, { status: "cancelled", error: { code: "cancelled" } });
        setSessionStatus("idle");
        terminal = "cancelled";
        const result = { ok: false, cancelled: true, session_id: sessionId, task_id: taskId, turn_id: turnId, persisted };
        if (stream) publish("cancelled", result);
        return result;
      }
      const failure = safeError(error);
      this.store.updateTask(taskId, { status: "failed", error: { code: failure.code } });
      setSessionStatus("idle");
      const result = { ok: false, session_id: sessionId, task_id: taskId, turn_id: turnId, persisted, error: failure.code, detail: failure.detail, status: failure.status };
      if (stream) publish("error", { error: failure.code, detail: failure.detail, status: failure.status, turn_id: turnId });
      return result;
    } finally {
      if (stream) {
        publish("live_end", { running: false, ended_ms: Date.now(), status: terminal });
        this.live.end(sessionId);
      }
      if (temporary) this.store.deleteSession(sessionId);
      setTimeout(() => this.tasks.delete(taskId), KEEP_TASK_MS).unref?.();
    }
  }

  _startTurn({ session, principal, body, stream }) {
    const taskId = randomUUID();
    const persisted = body.persist !== false;
    const temporary = !persisted && !body.session_id;
    const turnId = String(body.turn_id || taskId).slice(0, TURN_ID_MAX);
    const task = this.store.createTask({ id: taskId, sessionId: session.id, owner: session.owner });
    const state = {
      taskId,
      sessionId: session.id,
      owner: session.owner,
      principal,
      turnId,
      persisted,
      temporary,
      controller: new AbortController(),
      cancelRequested: false,
    };
    this.tasks.set(taskId, state);
    if (stream) this.live.create(session.id, taskId);
    const promise = this._executeTurn({ taskId, session, principal, body, stream, persisted, temporary });
    state.promise = promise;
    promise.catch(() => {});
    return { task, state, promise };
  }

  async cancel(sessionId, principal) {
    const session = this._assertAccess(sessionId, principal);
    const state = [...this.tasks.values()].find((task) => task.sessionId === session.id && !["completed", "failed", "cancelled"].includes(this.store.getTask(task.taskId)?.status));
    if (!state) return { ok: true, cancelled: false, session_id: session.id };
    state.cancelRequested = true;
    this.store.updateTask(state.taskId, { cancel_requested: true });
    state.controller.abort();
    return { ok: true, cancelled: true, session_id: session.id, task_id: state.taskId };
  }

  async resolveInterrupt({ requestId, sessionId, principal, kind, response }) {
    const current = this.store.getInterrupt(requestId);
    if (!current) throw new RuntimeHttpError(404, "interrupt not found", "interrupt_not_found");
    this._assertAccess(current.session_id, principal);
    if (sessionId && current.session_id !== sessionId) throw new RuntimeHttpError(403, "interrupt session mismatch", "interrupt_forbidden");
    if (current.kind !== kind) throw new RuntimeHttpError(409, "interrupt type mismatch", "interrupt_type_mismatch");
    if (current.status !== "pending") throw new RuntimeHttpError(409, "interrupt already handled or expired", "interrupt_not_pending");
    const out = this.store.resolveInterrupt(requestId, { expectedKind: kind, sessionId: current.session_id, response });
    if (out.state !== "resolved") throw new RuntimeHttpError(409, "interrupt already handled or expired", "interrupt_not_pending");
    const waiter = this.waiters.get(requestId);
    waiter?.resolve(response);
    this.live.publish(current.session_id, `${kind}_resolved`, { request_id: requestId, ...safeJson(response) });
    return { ok: true, resolved: true, resumed: Boolean(waiter), request_id: requestId };
  }

  async handle(request, response, pathname) {
    if (!pathname.startsWith("/v1/")) return false;
    try {
      if (pathname === "/v1/health") return this._health(request, response);
      const blocked = blockedBusinessRoute(pathname);
      if (blocked) {
        writeJson(response, blocked.status, {
          ok: false,
          error: blocked.code,
          detail: blocked.detail,
          boundary: blocked.boundary,
          runtime: "node-native",
        });
        return true;
      }
      const principal = this._principal(request);
      if (pathname === "/v1/chat" && request.method === "POST") return await this._chat(request, response, principal);
      if (pathname === "/v1/chat/stream" && request.method === "POST") return await this._chatStream(request, response, principal);
      if (pathname === "/v1/chat/sessions" && request.method === "GET") return this._sessions(request, response, principal);
      if (pathname === "/v1/chat/sessions" && request.method === "POST") return await this._createSession(request, response, principal);
      if (pathname === "/v1/chat/sessions/import" && request.method === "POST") return await this._importSession(request, response, principal);
      if (pathname === "/v1/chat/rewind" && request.method === "POST") return await this._rewind(request, response, principal);
      if (pathname === "/v1/chat/live-sessions" && request.method === "GET") return this._liveSessions(request, response, principal);
      if (pathname === "/v1/chat/permissions/pending" && request.method === "GET") return this._pending(request, response, principal, "permission");
      if (pathname === "/v1/chat/questions/pending" && request.method === "GET") return this._pending(request, response, principal, "question");
      if (pathname === "/v1/chat/permission" && request.method === "POST") return await this._permission(request, response, principal);
      if (pathname === "/v1/chat/question" && request.method === "POST") return await this._question(request, response, principal);
      if (pathname === "/v1/chat/cancel" && request.method === "POST") return await this._cancel(request, response, principal);
      if (pathname === "/v1/chat/inject" && request.method === "POST") return await this._inject(request, response, principal);
      if (pathname === "/v1/chat/resume" && request.method === "POST") return await this._resume(request, response, principal);
      if (pathname === "/v1/mcp/tools" && request.method === "GET") return this._mcpList(request, response, principal);
      if (pathname === "/v1/mcp/tools/call" && request.method === "POST") return await this._mcpCall(request, response, principal);
      if (pathname === "/v1/tools" && request.method === "GET") return this._mcpList(request, response, principal);
      if (pathname === "/v1/tools/call" && request.method === "POST") return await this._mcpCall(request, response, principal);

      const sessionMatch = pathname.match(/^\/v1\/chat\/sessions\/([^/]+)(?:\/(live|checkpoint))?$/);
      if (sessionMatch) {
        const sessionId = decodeURIComponent(sessionMatch[1]);
        const suffix = sessionMatch[2] || "";
        if (!suffix && request.method === "GET") return this._session(request, response, principal, sessionId);
        if (!suffix && request.method === "DELETE") return this._deleteSession(request, response, principal, sessionId);
        if (suffix === "live" && request.method === "GET") return this._live(request, response, principal, sessionId);
        if (suffix === "checkpoint" && request.method === "GET") return this._checkpoint(request, response, principal, sessionId);
        if (suffix === "checkpoint" && request.method === "POST") return await this._checkpointWrite(request, response, principal, sessionId);
      }
      writeJson(response, 404, { detail: "Node runtime route not found", runtime: "node-native" });
      return true;
    } catch (error) {
      const status = error instanceof AuthError ? error.status : error instanceof RuntimeHttpError ? error.status : error instanceof RuntimeMcpError ? error.status : 500;
      const detail = error instanceof AuthError || error instanceof RuntimeHttpError || error instanceof RuntimeMcpError
        ? error.detail || error.message
        : "Node runtime request failed";
      if (!response.headersSent) writeJson(response, status, { detail, error: error.code || undefined, runtime: "node-native" });
      else response.destroy(error);
      return true;
    }
  }

  _health(request, response) {
    if (request.method !== "GET" && request.method !== "HEAD") {
      response.setHeader("allow", "GET, HEAD");
      writeJson(response, 405, { detail: "Method Not Allowed" });
      return true;
    }
    const body = JSON.stringify(this.health());
    response.writeHead(200, { "cache-control": "no-store", "content-type": "application/json; charset=utf-8", "content-length": Buffer.byteLength(body) });
    if (request.method === "HEAD") response.end(); else response.end(body);
    return true;
  }

  async _chat(request, response, principal) {
    const body = await readJson(request);
    this._validateChat(body);
    const session = this._createOrGetSession(body, principal);
    const health = publicProviderHealth(this.provider);
    if (!health.available) { writeJson(response, 503, { ok: false, error: health.reason || "provider_unavailable", detail: "Node runtime provider is unavailable", runtime: "node-native" }); return true; }
    const { promise } = this._startTurn({ session, principal, body, stream: false });
    const result = await promise;
    if (!result.ok) writeJson(response, result.cancelled ? 200 : result.status || 502, { ...result, runtime: "node-native" });
    else writeJson(response, 200, result);
    return true;
  }

  async _chatStream(request, response, principal) {
    const body = await readJson(request);
    this._validateChat(body);
    const session = this._createOrGetSession(body, principal);
    const health = publicProviderHealth(this.provider);
    if (!health.available) { writeJson(response, 503, { ok: false, error: health.reason || "provider_unavailable", detail: "Node runtime provider is unavailable", runtime: "node-native" }); return true; }
    this._startTurn({ session, principal, body, stream: true });
    this.live.subscribe(session.id, response, { from: 0 });
    return true;
  }

  _validateChat(body) {
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    if (typeof body.message !== "string" || !body.message.trim() || body.message.length > MESSAGE_MAX) throw new RuntimeHttpError(422, "message must be 1..20000 characters", "invalid_message");
    for (const [key, max] of [["session_id", 120], ["workspace", WORKSPACE_MAX], ["asin", ASIN_MAX], ["skill", SKILL_MAX], ["model", MODEL_MAX], ["turn_id", TURN_ID_MAX], ["task_id", TASK_ID_MAX], ["system", MESSAGE_MAX]]) {
      validateString(body, key, max);
    }
    if (hasOwn(body, "session_id") && !SESSION_RE.test(body.session_id)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    validateObject(body, "ops_context");
    validateInteger(body, "max_steps", { min: 0, max: 400 });
    for (const key of ["persist", "plan_mode", "inject_retrieval", "auto_skill", "use_tools", "defer_citation_text", "stream_reasoning", "stream_cards", "interactive", "goal_mode"]) validateBoolean(body, key);
    validateChatAttachments(body);
    if (hasOwn(body, "approval") && (typeof body.approval !== "string" || !["none", "remote", "auto"].includes(body.approval))) {
      throw new RuntimeHttpError(422, "approval must be none, remote, or auto", "invalid_approval");
    }
    if (hasOwn(body, "source") && (typeof body.source !== "string" || !["console", "assistant", "brain"].includes(body.source))) {
      throw new RuntimeHttpError(422, "invalid source", "invalid_source");
    }
  }

  async _importSession(request, response, principal) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    }
    const requested = body.session_id === undefined ? "" : String(body.session_id);
    if (requested && !SESSION_RE.test(requested)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    if (body.messages !== undefined && (!Array.isArray(body.messages) || body.messages.length > 2000)) {
      throw new RuntimeHttpError(422, "messages must contain at most 2000 items", "invalid_messages");
    }
    const session = requested
      ? this._assertAccess(requested, principal)
      : this.store.createSession({
        id: randomUUID(),
        owner: principalOwner(principal),
        meta: { title: String(body.title || "").slice(0, 200), imported: true, runtime: "node-native" },
      });
    for (const item of Array.isArray(body.messages) ? body.messages : []) {
      if (!item || typeof item !== "object" || Array.isArray(item)) throw new RuntimeHttpError(422, "invalid imported message", "invalid_messages");
      const role = String(item.role || "");
      if (!["system", "user", "assistant", "tool"].includes(role)) throw new RuntimeHttpError(422, "invalid imported message role", "invalid_messages");
      if (typeof item.content !== "string" || item.content.length > MESSAGE_MAX) throw new RuntimeHttpError(422, "invalid imported message content", "invalid_messages");
      this.store.addMessage(session.id, { role, content: item.content, metadata: safeJson(item.metadata) });
    }
    writeJson(response, 200, { ok: true, session_id: session.id, session: this._sessionSummary(this.store.getSession(session.id)) });
    return true;
  }

  async _rewind(request, response, principal) {
    await readJson(request);
    writeJson(response, 501, {
      ok: false,
      error: "rewind_not_migrated",
      detail: "Node runtime does not mutate historical branches; use the FastAPI sidecar rewind route",
      runtime: "node-native",
      boundary: "fastapi_sidecar",
    });
    void principal;
    return true;
  }

  _sessions(request, response, principal) {
    const url = new URL(request.url || "/v1/chat/sessions", "http://ivyea-ops.local");
    const limit = Number.parseInt(url.searchParams.get("limit") || "20", 10);
    const rows = this.store.listSessions({ owner: isAdmin(principal) ? "" : principalOwner(principal), limit });
    writeJson(response, 200, { ok: true, sessions: rows.map((row) => this._sessionSummary(row)) });
    return true;
  }

  async _createSession(request, response, principal) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const session = this.store.createSession({ owner: principalOwner(principal), meta: { title: String(body.title || "").slice(0, 200) } });
    if (body.message) {
      if (typeof body.message !== "string" || body.message.length > 2000) throw new RuntimeHttpError(422, "invalid message", "invalid_message");
      this.store.addMessage(session.id, { role: "user", content: body.message });
    }
    writeJson(response, 200, { ok: true, session_id: session.id, session: this._sessionSummary(this.store.getSession(session.id)) });
    return true;
  }

  _session(request, response, principal, sessionId) {
    const session = this._assertAccess(sessionId, principal);
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const requestedTurns = Number.parseInt(url.searchParams.get("turns") || "8", 10);
    const turns = Math.max(1, Math.min(Number.isInteger(requestedTurns) ? requestedTurns : 8, 100));
    const rawBefore = url.searchParams.get("before");
    const before = rawBefore === null ? null : Math.max(0, Number.parseInt(rawBefore || "0", 10) || 0);
    const allMessages = this.store.listMessages(session.id, { limit: 2000 });
    const userIndexes = allMessages.map((message, index) => message.role === "user" ? index : -1).filter((index) => index >= 0);
    const totalTurns = userIndexes.length;
    const endTurn = before === null ? totalTurns : Math.min(totalTurns, before);
    const startTurn = Math.max(0, endTurn - turns);
    const startIndex = userIndexes[startTurn] ?? allMessages.length;
    const endIndex = endTurn < totalTurns ? userIndexes[endTurn] : allMessages.length;
    const messages = allMessages.slice(startIndex, endIndex);
    const live = this.live.get(session.id);
    writeJson(response, 200, {
      ok: true,
      session: {
        ...this._sessionSummary(session),
        messages,
        checkpoint: this.store.getCheckpoint(session.id),
        turns: { total: totalTurns, from: startTurn, to: endTurn, has_more: startTurn > 0 },
      },
      live: live ? { running: live.running, seq: live.seq, started_ms: live.started_ms } : { running: false },
      tasks: this.store.listTasks(session.id),
    });
    return true;
  }

  _deleteSession(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    const active = [...this.tasks.values()].filter((task) => task.sessionId === sessionId);
    for (const task of active) task.controller.abort();
    const deleted = this.store.deleteSession(sessionId);
    this.live.end(sessionId);
    writeJson(response, deleted ? 200 : 404, { ok: deleted });
    return true;
  }

  _live(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    if (!this.live.subscribe(sessionId, response, { from: Number(url.searchParams.get("from") || "0") })) {
      writeJson(response, 404, { detail: "live task is not available in this process", available: false, runtime: "node-native" });
    }
    return true;
  }

  _liveSessions(request, response, principal) {
    const rows = this.live.runningIds().filter((id) => {
      try { this._assertAccess(id, principal); return true; } catch { return false; }
    }).map((id) => ({ id }));
    writeJson(response, 200, { ok: true, available: true, sessions: rows });
    return true;
  }

  _pending(request, response, principal, kind) {
    const rows = this.store.listInterrupts({ owner: isAdmin(principal) ? "" : principalOwner(principal), kind });
    writeJson(response, 200, { ok: true, pending: rows.map((row) => ({ request_id: row.request_id, session_id: row.session_id, ...row.payload, expires_at: row.expires_at })) });
    return true;
  }

  async _permission(request, response, principal) {
    const body = await readJson(request);
    const requestId = String(body?.request_id || "");
    const choice = String(body?.choice || "");
    if (!requestId || !["approve", "session", "deny", "abort"].includes(choice)) throw new RuntimeHttpError(422, "invalid permission decision", "invalid_permission");
    const result = await this.resolveInterrupt({ requestId, sessionId: String(body.session_id || ""), principal, kind: "permission", response: { choice } });
    writeJson(response, 200, result);
    return true;
  }

  async _question(request, response, principal) {
    const body = await readJson(request);
    const requestId = String(body?.request_id || "");
    const sessionId = String(body?.session_id || "");
    const answers = safeJson(body?.answers, {});
    if (!requestId || !sessionId || !Object.keys(answers).length) throw new RuntimeHttpError(400, "answers 不能为空", "invalid_question");
    const result = await this.resolveInterrupt({ requestId, sessionId, principal, kind: "question", response: { answers } });
    writeJson(response, 200, result);
    return true;
  }

  async _cancel(request, response, principal) {
    const body = await readJson(request);
    const sessionId = String(body?.session_id || "");
    if (!sessionId || !SESSION_RE.test(sessionId)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    writeJson(response, 200, await this.cancel(sessionId, principal));
    return true;
  }

  async _inject(request, response, principal) {
    const body = await readJson(request);
    const sessionId = String(body?.session_id || "");
    const text = String(body?.text || "");
    this._assertAccess(sessionId, principal);
    if (!text || text.length > INJECT_MAX) throw new RuntimeHttpError(422, "invalid text", "invalid_inject");
    const active = [...this.tasks.values()].find((task) => task.sessionId === sessionId && !["completed", "failed", "cancelled"].includes(this.store.getTask(task.taskId)?.status));
    // A single provider HTTP request cannot safely accept an in-flight message;
    // report that boundary instead of claiming the model saw the injection.
    if (!active) { writeJson(response, 200, { ok: true, accepted: false, session_id: sessionId }); return true; }
    this.live.publish(sessionId, "injected", { text, accepted: false, reason: "provider_request_not_interruptible" });
    writeJson(response, 200, { ok: true, accepted: false, session_id: sessionId, reason: "provider_request_not_interruptible" });
    return true;
  }

  async _resume(request, response, principal) {
    const body = await readJson(request);
    const sessionId = String(body?.session_id || "");
    const session = this._assertAccess(sessionId, principal);
    const task = body?.task_id ? this.store.getTask(String(body.task_id)) : this.store.listTasks(session.id, { limit: 20 })
      .find((candidate) => ["queued", "running", "live", "waiting"].includes(candidate.status));
    if (!task) { writeJson(response, 409, { ok: false, resumed: false, error: "no_task", detail: "no resumable task" }); return true; }
    const state = this.tasks.get(task.id);
    if (state && !["completed", "failed", "cancelled"].includes(this.store.getTask(task.id)?.status)) {
      writeJson(response, 200, { ok: true, resumed: false, running: true, task_id: task.id });
      return true;
    }
    writeJson(response, 409, { ok: false, resumed: false, task_id: task.id, error: "process_restart_not_recoverable", detail: "background task state is not resumable after process restart" });
    return true;
  }

  _mcpList(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const scope = url.searchParams.get("scope") || "read";
    if (!['read', 'write'].includes(scope)) throw new RuntimeHttpError(400, "invalid MCP scope", "invalid_scope");
    writeJson(response, 200, { ok: true, tools: this.mcp.list({ principal, scope }), external: false });
    return true;
  }

  async _mcpCall(request, response, principal) {
    const body = await readJson(request);
    const name = String(body?.name || body?.tool || "");
    if (!name) throw new RuntimeHttpError(422, "tool name is required", "invalid_tool");
    const argumentsValue = body && Object.hasOwn(body, "arguments") ? body.arguments : {};
    const result = await this.mcp.call(name, argumentsValue, { principal, scope: body.scope || "read", context: body.context });
    writeJson(response, 200, result);
    return true;
  }

  _checkpoint(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    writeJson(response, 200, { ok: true, checkpoint: this.store.getCheckpoint(sessionId) });
    return true;
  }

  async _checkpointWrite(request, response, principal, sessionId) {
    const session = this._assertAccess(sessionId, principal);
    const body = await readJson(request);
    const checkpoint = this.store.createCheckpoint(session.id, { seq: body?.seq, state: safeJson(body?.state, {}) });
    writeJson(response, 200, { ok: true, checkpoint });
    return true;
  }
}

export class RuntimeHttpError extends Error {
  constructor(status, detail, code = "runtime_error") {
    super(detail);
    this.name = "RuntimeHttpError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export function createRuntime(options = {}) {
  return options instanceof RuntimeService ? options : new RuntimeService(options);
}

export async function handleRuntimeRoute(request, response, pathname, runtime) {
  if (!runtime) return false;
  return runtime.handle(request, response, pathname);
}
