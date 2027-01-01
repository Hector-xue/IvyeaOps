package com.ivyea.ops.beta

import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Base64

internal fun json(vararg fields: Pair<String, Any?>) = JSONObject().apply {
    fields.forEach { (key, value) -> if (value != null) put(key, value) }
}
internal fun JSONObject.string(name: String, fallback: String = ""): String =
    if (isNull(name)) fallback else optString(name, fallback)
internal fun JSONObject.requireText(name: String) =
    (get(name) as String).also { require(it.isNotBlank()) }
internal inline fun <T> JSONObject.list(key: String, map: (JSONObject) -> T): List<T> {
    val a = optJSONArray(key) ?: return emptyList()
    return List(a.length()) { map(a.getJSONObject(it)) }
}
internal fun JSONObject.strings(key: String): List<String> {
    val a = optJSONArray(key) ?: return emptyList()
    return List(a.length()) { a.getString(it) }
}

internal fun address(input: String): String {
    val value = input.trim()
    require(value.length in 1..512 && value.all { it in '!'..'~' } && '%' !in value && '\\' !in value)
    val uri = URI(if ("://" in value) value else "https://$value")
    val host = requireNotNull(uri.host).lowercase()
    require(uri.scheme.lowercase() == "https" && uri.rawUserInfo == null && uri.rawQuery == null &&
        uri.rawFragment == null && uri.rawPath in listOf("", "/"))
    val port = uri.port
    require(port == -1 || port in 1..65535)
    val suffix = if (port == -1) "" else ":$port"
    require(uri.rawAuthority.lowercase() == host + suffix)
    require(host !in listOf("0.0.0.0", "[::]", "localhost", "[::1]") && !host.startsWith("127."))
    if (host.all { it in "0123456789." }) {
        val parts = host.split('.')
        require(parts.size == 4 && parts.all { part ->
            part.toIntOrNull()?.let { it in 0..255 && it.toString() == part } == true
        })
    } else if (!host.startsWith("[")) {
        require(!Regex("(?:0x[0-9a-f]+|[0-9]+)").matches(host.substringAfterLast('.')))
    }
    return "https://$host$suffix"
}
internal fun validPin(pin: String): ByteArray = Base64.getDecoder().decode(pin).also {
    require(it.size == 32 && Base64.getEncoder().encodeToString(it) == pin)
}
internal fun displayName(value: String): String =
    value.filterNot { it.isISOControl() || it in '\u202a'..'\u202e' || it in '\u2066'..'\u2069' }
        .trim().take(64).ifBlank { "工作台" }

internal fun JSONObject.routes(): List<String> {
    val routes = strings("routes")
    require(routes.size <= 6)
    return routes.map { raw ->
        val url = address(raw)
        val host = URI(url).host
        require(raw.startsWith("https://") && host.all { it in "0123456789." })
        val bytes = host.split('.').map { it.toInt().toByte() }.toByteArray()
        require(privateV4(bytes))
        url
    }.distinct().sortedByDescending { it.startsWith("https://100.") }
}

internal class PairCode(val url: String, val pin: String, val secret: String, val name: String, val write: Boolean, val routes: List<String>) {
    companion object {
        fun parse(raw: String): PairCode {
            require(raw.length <= 4096)
            val item = JSONObject(raw)
            require(item.get("v") == 1)
            val pin = item.requireText("pin").also { validPin(it) }
            val secret = item.requireText("secret")
            require(Regex("[A-Za-z0-9_-]{16,256}").matches(secret))
            return PairCode(address(item.requireText("url")), pin, secret, displayName(item.requireText("name")),
                item.get("write") as Boolean, item.routes())
        }
    }
}

internal class Peer(val id: String, val name: String, val url: String, val pin: String, val site: String,
                    val token: String, val write: Boolean, val routes: List<String> = emptyList(), val serverUser: String? = null) {
    val server get() = serverUser != null
    val canMark get() = write || server
    val key get() = "$pin:$id"
    fun edit(label: String, endpoint: String): Peer {
        require(!server || endpoint == url)
        return Peer(id, displayName(label), address(endpoint), pin, site, token, write, routes, serverUser)
    }
    fun data() = json("id" to id, "name" to name, "url" to url, "pin" to pin,
        "site" to site, "token" to token, "write" to write, "routes" to JSONArray(routes), "serverUser" to serverUser)
    companion object {
        fun from(item: JSONObject, code: PairCode? = null): Peer {
            if (code == null && item.has("serverUser")) return restoreServer(item)
            val token = item.requireText("token")
            require(token.length in 16..4096 && token.all { it in '!'..'~' })
            val write = item.get("write") as Boolean
            require(code == null || write == code.write)
            return Peer(item.requireText("id"), displayName(item.requireText("name")),
                code?.url ?: address(item.requireText("url")),
                code?.pin ?: item.requireText("pin").also { validPin(it) },
                item.requireText("site"), token, write, code?.routes ?: item.routes())
        }
    }
}

internal fun String.epoch() = runCatching { Instant.parse(this).toEpochMilli() }.getOrDefault(0L)
internal fun String.stamp(): String {
    val instant = epoch().takeIf { it > 0 } ?: return ""
    val local = Instant.ofEpochMilli(instant).atZone(ZoneId.systemDefault())
    val today = java.time.LocalDate.now()
    return local.format(DateTimeFormatter.ofPattern(when {
        local.toLocalDate() == today -> "HH:mm"
        local.year == today.year -> "MM/dd HH:mm"
        else -> "yyyy/MM/dd"
    }))
}

internal class Approval(j: JSONObject) {
    val id = j.requireText("id")
    val title = j.string("title").ifBlank { "确认操作" }
    val detail = j.string("detail")
    val expires = j.string("expires")
    val canApprove = j.optBoolean("canApprove", true)
    fun valid(now: Long) = expires.isBlank() || expires.epoch() > now
}

internal class Task(j: JSONObject) {
    val id = j.requireText("id")
    val title = j.string("title").ifBlank { "未命名任务" }
    val status = j.string("status")
    val state = when (status) {
        "running" -> "执行中"
        "waiting" -> "待处理"
        "done" -> "已完成"
        "failed" -> "失败"
        "cancelled" -> "已取消"
        "queued" -> "排队中"
        else -> "未知"
    }
    val source = j.string("source")
    val summary = j.string("summary")
    val detail = j.string("detail")
    val time = j.string("time")
    val approvals = j.list("approvals", ::Approval)
    val inProgress get() = status == "running" || status == "queued"
}
internal class ThreadCard(j: JSONObject) {
    val id = j.requireText("id")
    val title = j.string("title").ifBlank { "对话" }
    val summary = j.string("summary")
    val time = j.string("time")
}
internal class Line(j: JSONObject) {
    val role = j.string("role")
    val text = j.string("text")
    val time = j.string("time")
}
internal class Message(j: JSONObject) {
    val id = j.requireText("id")
    val title = j.string("title").ifBlank { "新消息" }
    val text = j.string("text")
    val time = j.string("time")
    val taskId = j.string("taskId")
    val read = j.optBoolean("read", false)
    val sticky = j.optBoolean("sticky", false)
}
internal class Node(j: JSONObject) {
    val id = j.requireText("id")
    val name = j.string("name").ifBlank { "执行电脑" }
    val online = j.optBoolean("online", false)
    val locked = j.optBoolean("locked", true)
    val detail = j.string("detail")
    val apps = j.strings("apps").filter { it in appNames }
    val types = j.strings("types")
    fun supports(type: String) = online && type in types && (type == "desk.ping" || !locked)
}
internal val appNames = mapOf("lingxing" to "领星", "seller_central" to "卖家平台",
    "ads_console" to "广告后台", "ziniao" to "紫鸟")
internal class Metric(j: JSONObject) {
    val label = j.string("label")
    val value = j.string("value").ifBlank { "—" }
    val hint = j.string("hint")
}
internal class Overview(j: JSONObject) {
    val tasks = j.list("tasks", ::Task)
    val threads = j.list("threads", ::ThreadCard)
    val messages = j.list("messages", ::Message)
    val nodes = j.list("nodes", ::Node)
    val metrics = j.list("metrics", ::Metric)
    val warnings = j.strings("warnings")
    fun alerts(): Set<String> = (tasks.filter { it.status == "waiting" }.map { "t:" + it.id + ":" + it.time } +
        messages.filter { !it.read }.map { "m:" + it.id }).toSet()
}

internal data class Board(val peer: Peer, val data: Overview? = null, val failure: String? = null,
                          val updated: Long = 0, val revoked: Boolean = false) {
    val available get() = !revoked && failure == null && data != null
}
