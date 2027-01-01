package com.ivyea.ops.beta

import org.json.JSONArray
import org.json.JSONObject
import java.text.NumberFormat
import java.time.Instant
import java.util.Locale
import java.util.concurrent.CancellationException

// The caller binds one authenticated HTTPS origin, account and X-Ops-Context.
// Only the fixed paths below are allowed. No URL or action comes from a record.
internal class ServerData(private val api: (String, JSONObject?) -> Any) {
    private fun get(path: String) = api(path, null) as JSONObject

    fun invoke(method: String, body: JSONObject): JSONObject {
        if (method !in setOf("overview", "task", "thread", "send", "read"))
            throw ApiError("请在原工作台完成此操作", 403)
        val identity = get("/auth/me")
        val admin = identity.opt("role") == "admin"
        val agents = admin || "agents" in identity.strings("permissions")
        when (method) {
            "overview" -> return overview(admin, agents)
            "read" -> return mark(body.string("id"))
            "task" -> return task(body.string("id"), admin, agents)
        }
        if (!agents) denied()
        val id = body.string("id")
        if (method == "thread" || id.isNotEmpty()) {
            if (!valid.matches(id)) invalid()
            // The console API enforces ownership of this session.
            if (get("$sessions/$id/approvals").opt("ok") != true) denied()
        }
        if (method == "thread") return history(id)
        val message = body.requireText("text").trim()
        if (message.length > 12000) invalid()
        val reply = api("/ivyea-agent/chat/stream", json(
            "message" to message, "session_id" to id, "source" to "console",
            "persist" to true, "plan_mode" to true, "approval" to "none", "interactive" to false
        )) as JSONObject
        val received = reply.requireText("id")
        if (!valid.matches(received) || id.isNotEmpty() && received != id || reply.string("text").isBlank())
            throw ApiError(incomplete)
        return reply
    }

    private fun mark(id: String): JSONObject {
        if (id.length !in 1..512) invalid()
        val m = get("/inbox").rows("items").singleOrNull { it.opt("id") == id } ?: stale()
        if (m.opt("sticky") == true) throw ApiError("请先处理关联事项", 409)
        if (m.opt("read") != true) {
            val receipt = api("/inbox/read", json("ids" to JSONArray().put(id))) as JSONObject
            if (receipt.opt("ok") != true) throw ApiError("未收到已读回执，请先刷新消息")
        }
        return json("ok" to true)
    }

    private fun overview(admin: Boolean, agents: Boolean): JSONObject {
        val warnings = mutableListOf<String>()
        var loaded = false
        fun <T> source(name: String, load: () -> T): T? = try {
            load().also { loaded = true }
        } catch (e: Exception) {
            if (e is CancellationException || e is ApiError && e.status in setOf(401, 410)) throw e
            warnings.add(name + "暂时不可用")
            null
        }
        fun section(name: String, path: String, key: String) = source(name) {
            get(path).also { it.getJSONArray(key) }
        }
        val inbox = section("收件箱", "/inbox", "items")
        val chats = if (agents) section("会话", "$sessions?limit=200", "sessions") else null
        val requests = if (agents) section("智能体审批", pending, "approvals") else null
        val bots = if (agents) section("Bot 工作单", "/bots/missions", "items") else null
        val desk = if (admin) section("电脑任务", "/desk", "tasks") else null
        val metrics = JSONArray()
        if (admin) source("经营数据") {
            val bi = get("/bi/overview?source=api&compare=false")
            val totals = bi.getJSONObject("totals")
            bi.label("source_warning").takeIf { it.isNotEmpty() }?.let { warnings.add(it) }
            val days = bi.optInt("days", -1)
            if (bi.opt("quality") == "complete" && days > 0 && days == bi.optInt("complete_days") &&
                bi.label("start").isNotEmpty() && bi.label("end").isNotEmpty()) {
                val hint = "API 仓 · " + bi.label("start") + " 至 " + bi.label("end")
                fun metric(label: String, key: String, money: Boolean) {
                    val value = totals.opt(key) as? Number ?: return
                    val currency = bi.label("currency", 12)
                    if (!value.toDouble().isFinite() || money && currency.isBlank()) return
                    val format = NumberFormat.getInstance(Locale.CHINA)
                    format.maximumFractionDigits = if (money) 2 else 0
                    val shown = format.format(value) + if (money) " $currency" else ""
                    metrics.put(json("label" to label, "value" to shown, "hint" to hint))
                }
                metric("销售额", "amount", true)
                metric("销量", "volume", false)
                metric("广告花费", "spend", true)
                metric("退货量", "return_count", false)
            } else if (bi.opt("quality") != "missing") warnings.add("本期经营数据不完整，暂不展示合计")
        }
        if (metrics.length() == 0) source("商品追踪") {
            val watch = api("/home/watch-snapshots", null) as JSONArray
            val rows = List(watch.length()) { watch.getJSONObject(it) }
            val known = rows.count { !it.isNull("ts") && (it.optJSONObject("metrics")?.length() ?: 0) > 0 }
            metrics.put(json("label" to "追踪商品", "value" to rows.size.toString(), "hint" to "本地追踪列表"))
            metrics.put(json("label" to "已有快照", "value" to known.toString(), "hint" to "已存价格、排名等指标的商品"))
        }
        if (!loaded) throw ApiError("无法读取服务器工作台，请检查网络后重试", 503)
        if ((inbox?.optJSONObject("errors")?.length() ?: 0) > 0) warnings.add("收件箱部分来源未能刷新")
        if (chats?.opt("agent_available") == false) warnings.add("智能体未连接，部分会话暂时不可用")
        if (chats?.opt("has_more") == true) warnings.add("仅显示最近 200 条会话")
        val threads = chats?.rows("sessions").orEmpty().filter { it.hasId() }.map {
            json("id" to it.string("id"), "title" to it.label("title", 120).ifBlank { it.label("preview", 120) },
                "time" to it.clock("updated"), "summary" to it.label("preview"))
        }
        val nodes = desk?.rows("nodes").orEmpty().filter { it.hasId() }.map {
            json("id" to it.string("id"), "name" to it.label("name"), "online" to (it.opt("online") == true),
                "locked" to (it.opt("locked") != false), "detail" to join(it.label("platform"), it.label("version")))
        }
        val tasks = linkedMapOf<String, JSONObject>()
        fun add(kind: String, source: JSONObject?, key: String, field: String = "id") {
            for (item in source?.rows(key).orEmpty()) if (item.hasId(field)) {
                val id = kind + ":" + item.string(field)
                tasks[id] = summary(id, item)
            }
        }
        add("desk", desk, "tasks")
        add("agent", requests, "approvals", "request_id")
        add("bot", bots, "items")
        val messages = inbox?.rows("items").orEmpty().mapNotNull { m ->
            val id = m.opt("id") as? String ?: return@mapNotNull null
            if (id.length !in 1..512 || id.isBlank()) return@mapNotNull null
            val prefix = id.substringBefore(':')
            val key = id.substringAfter(':', "").substringBefore(':')
            val link = if (!valid.matches(key)) null else when {
                agents && prefix == "approval" && m.opt("kind") == "approval" -> "agent:$key"
                agents && prefix == "bot" && m.opt("kind") == "bot" -> "bot:$key"
                admin && m.opt("kind") == "ticket" && prefix in setOf("ticket", "ad-result") -> "ad:$key"
                admin && m.opt("kind") == "desk_confirm" && prefix == "desk-status" -> "desk:$key"
                admin && m.opt("kind") == "desk_confirm" && prefix == "desk" ->
                    desk?.rows("confirms")?.firstOrNull { it.opt("id") == key && it.hasId("task_id") }
                        ?.let { "desk:" + it.string("task_id") }
                else -> null
            }
            val title = m.label("title").ifBlank { "工作台消息" }
            if (link != null && link.startsWith("ad:")) {
                val status = if (prefix == "ticket") "waiting" else if (id.endsWith(":executed")) "done" else "failed"
                tasks[link] = json("id" to link, "title" to title, "source" to "广告工单",
                    "status" to status, "time" to m.clock("ts"), "summary" to m.label("body"))
            }
            if (link != null && prefix == "bot" && ":ask:" in id && tasks[link]?.opt("status") == "running")
                tasks[link]?.put("status", "waiting")
            json("id" to id, "title" to title, "time" to m.clock("ts"), "text" to m.label("body", 1800),
                "sticky" to (m.opt("sticky") == true), "read" to (m.opt("read") == true), "taskId" to link)
        }
        val ordered = tasks.values.sortedWith(compareByDescending<JSONObject> { it.opt("status") == "waiting" }
            .thenByDescending { it.string("time") })
        return json("tasks" to JSONArray(ordered), "nodes" to JSONArray(nodes), "threads" to JSONArray(threads),
            "messages" to JSONArray(messages), "warnings" to JSONArray(warnings), "metrics" to metrics)
    }

    private fun task(id: String, admin: Boolean, agents: Boolean): JSONObject {
        val kind = id.substringBefore(':')
        val key = id.substringAfter(':', "")
        if (!valid.matches(key)) invalid()
        val record = when (kind) {
            "agent" -> if (agents) get(pending).rows("approvals").singleOrNull {
                it.opt("request_id") == key && it.hasId("session_id")
            } ?: stale() else denied()
            "bot" -> if (agents) get("/bots/missions/$key") else denied()
            "desk" -> if (admin) get("/desk/tasks/$key") else denied()
            "ad" -> if (admin) get("/cockpit/ads/adjust/$key") else denied()
            else -> invalid()
        }
        if (kind != "agent" && record.opt("id") != key) stale()
        val task = summary(id, record)
        val details = when (kind) {
            "agent" -> join(record.label("title"), record.label("preview", 2000))
            "desk" -> join(record.optJSONObject("params")?.label("goal", 2000).orEmpty(),
                record.rows("steps").takeLast(60).joinToString("\n") {
                    join(it.label("summary").ifBlank { it.label("line") }, it.label("note"))
                }, record.rows("confirm_history").lastOrNull()?.label("summary").orEmpty())
            "bot" -> join(record.label("goal", 2000), record.optJSONObject("needs")?.label("text").orEmpty(),
                record.rows("cards").take(50).joinToString("\n") { join(it.label("title"), it.label("summary")) },
                record.optJSONObject("report")?.label("text", 12000).orEmpty())
            else -> record.optJSONObject("intent")?.let { join(it.label("campaign_name"), it.label("target_name"),
                it.label("keyword_text"), it.label("match_type"), it.label("rationale", 2000)) }.orEmpty()
        }
        val hint = if (task.opt("status") == "waiting") "请在原工作台核对完整内容并处理。" else ""
        return task.put("detail", join(details, hint))
    }

    private fun history(id: String): JSONObject {
        val data = get("/ivyea-agent/chat/sessions/$id?turns=40")
        val session = data.getJSONObject("session")
        if (session.opt("id") != id) stale()
        val items = JSONArray()
        var turn = -1
        if (session.optJSONObject("turns")?.optBoolean("has_more") == true)
            items.put(json("role" to "system", "text" to "仅显示最近 40 轮对话"))
        val times = session.optJSONArray("turn_times")
        if (session.optJSONArray("messages") == null) stale()
        for (line in session.rows("messages")) {
            val role = line.string("role")
            if (role != "user" && role != "assistant") continue
            if (role == "user") turn++
            val content = line.label("content", 80000)
            val time = times?.optJSONObject(turn)?.clock(if (role == "user") "started_at" else "ended_at")
            if (content.isNotBlank()) items.put(json("role" to role, "text" to content, "time" to time))
        }
        if (data.optJSONObject("live")?.optBoolean("running") == true)
            items.put(json("role" to "system", "text" to "智能体正在工作，请稍后刷新查看回复。"))
        return json("id" to id, "title" to session.label("title", 120), "items" to items)
    }
}

private const val pending = "/ivyea-agent/console/approvals/pending"
private const val sessions = "/ivyea-agent/console/sessions"
private const val incomplete = "未收到匹配的完整回复，请先查看原会话，勿重复发送"
private val valid = Regex("[A-Za-z0-9_-]{1,120}")
private fun denied(): Nothing = throw ApiError("没有权限查看或操作这项内容", 403)
private fun invalid(): Nothing = throw ApiError("记录编号或输入内容无效", 400)
private fun stale(): Nothing = throw ApiError("记录已发生变化，请刷新后核对", 409)
private fun join(vararg text: String) = text.filter { it.isNotBlank() }.joinToString("\n")
private fun JSONObject.hasId(key: String = "id") = (opt(key) as? String)?.matches(valid) == true
private fun JSONObject.rows(key: String): List<JSONObject> {
    val rows = optJSONArray(key) ?: return emptyList()
    return (0 until rows.length()).mapNotNull { rows.optJSONObject(it) }
}
private val unsafe = Regex("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f\\u202a-\\u202e\\u2066-\\u2069]")
private val bearerValue = Regex("""(?i)\b(?:bearer\s+|ivyea_ops_session=|ivnode_)[A-Za-z0-9._~+/=-]+""")
private val secrets = Regex("""(?i)(?:password|api[_-]?key|token|secret|cookie|authorization|credential|密码)["']?\s*[=:]\s*(?:"[^"\n]*"|'[^'\n]*'|[^"'\s,;]+)""")
private fun clean(text: String, limit: Int) = text.replace(unsafe, "").replace(bearerValue, "（已隐去）").replace(secrets, "（已隐去）").trim()
    .let { if (it.length <= limit) it else it.take(limit) + "…" }
private fun JSONObject.label(key: String, limit: Int = 350): String = when (val value = opt(key)) {
    is String, is Number -> clean(value.toString(), limit)
    else -> ""
}
private fun JSONObject.clock(key: String): String {
    val raw = string(key)
    val number = raw.toDoubleOrNull()
    return runCatching {
        when {
            number == null -> Instant.parse(raw)
            number.isFinite() && number > 0 -> Instant.ofEpochMilli(
                (if (number < 1e11) number * 1000 else number).toLong())
            else -> return ""
        }.toString()
    }.getOrDefault("")
}

private fun summary(id: String, row: JSONObject): JSONObject {
    val kind = id.substringBefore(':')
    val source = when (kind) {
        "desk" -> "电脑任务"
        "bot" -> "Bot 工作单"
        "agent" -> "智能体"
        else -> "广告工单"
    }
    val state = if (kind == "agent") "waiting" else when (row.string("status")) {
        "running", "dispatched", "planning", "reporting", "executing" -> "running"
        "waiting_confirm", "awaiting_human", "suspended", "needs_you", "paused", "draft" -> "waiting"
        "done", "executed", "reconciled" -> "done"
        "queued", "desktop_pending" -> "queued"
        "failed", "expired", "uncertain" -> "failed"
        "cancelled", "rejected" -> "cancelled"
        else -> "other"
    }
    val intent = row.optJSONObject("intent")
    val title = row.label("title").ifBlank { intent?.label("op_label").orEmpty() }
        .ifBlank { source + " " + id.substringAfter(':') }
    val note = row.label("error").ifBlank {
        when (kind) {
            "agent" -> row.label("op_type")
            "desk" -> row.optJSONObject("params")?.label("goal").orEmpty().ifBlank { row.label("type") }
            "bot" -> row.label("now").ifBlank { row.label("goal") }
            else -> intent?.label("rationale").orEmpty()
        }
    }
    val time = row.clock("updated_at").ifEmpty { row.clock("created_at") }.ifEmpty { row.clock("requested_at") }
    return json("id" to id, "title" to title, "source" to source, "status" to state,
        "summary" to note, "time" to time)
}

// The transport bounds the decoded SSE payload. Only a terminal matching
// receipt is evidence of a reply; a disconnect must never trigger a resend.
internal fun serverAnswer(text: String, requested: String): JSONObject {
    var id = requested
    val answer = StringBuilder()
    var finished = false
    var event = ""
    val data = mutableListOf<String>()
    fun consume() {
        if (event == "error") throw ApiError(incomplete)
        if (event == "cancelled") throw ApiError("对话已停止", 409)
        if (event !in setOf("start", "token", "answer_reset", "final")) return
        if (finished) throw ApiError(incomplete)
        val raw = data.joinToString("\n")
        val value = when (raw.firstOrNull()) {
            '{', '"' -> runCatching { org.json.JSONTokener(raw).nextValue() }.getOrElse {
                if (event == "token") raw else throw ApiError(incomplete)
            }
            else -> raw
        }
        val obj = value as? JSONObject
        val received = obj?.string("session_id").orEmpty()
        if (received.isNotEmpty()) {
            if (!valid.matches(received) || id.isNotEmpty() && id != received) throw ApiError(incomplete)
            id = received
        }
        val part = (value as? String) ?: (obj?.opt("text") as? String).orEmpty()
        when (event) {
            "answer_reset" -> answer.setLength(0)
            "token" -> answer.append(part)
            "final" -> {
                if (obj?.opt("ok") == false || !obj?.string("error").isNullOrBlank()) throw ApiError(incomplete)
                if (part.isNotEmpty()) { answer.setLength(0); answer.append(part) }
                finished = true
            }
        }
    }
    for (line in text.lineSequence()) {
        when {
            line.isEmpty() -> { consume(); data.clear(); event = "" }
            line.startsWith("event:") -> event = line.substring(6).trim()
            line.startsWith("data:") -> data.add(line.substring(5).removePrefix(" "))
        }
    }
    consume()
    val result = clean(answer.toString(), 200000)
    if (!finished || !valid.matches(id) || result.isEmpty()) throw ApiError(incomplete)
    return json("id" to id, "text" to result)
}
