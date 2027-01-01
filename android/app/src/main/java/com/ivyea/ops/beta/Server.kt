package com.ivyea.ops.beta

import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okio.BufferedSink
import org.json.JSONObject
import org.json.JSONTokener
import java.net.URI
import java.util.UUID
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

// Matches the Web "扫码访问" payload. QR codes are never allowed to supply a password,
// an account, a callback, or a request path. The user always confirms the origin.
internal fun serverOrigin(raw: String, scanned: Boolean = false): String {
    val value = raw.trim()
    require(value.length in 1..540 && value.all { it in '!'..'~' } && '%' !in value && '\\' !in value)
    if (scanned) require(value.startsWith("https://", ignoreCase = true))
    val u = URI(if ("://" in value) value else "https://$value")
    require(u.scheme.equals("https", true) && u.rawFragment == null && u.rawUserInfo == null)
    require(u.rawPath in listOf("", "/", "/devices", "/devices/"))
    require(u.rawQuery == null || (u.rawPath == "/devices" && u.rawQuery in setOf("pair=1","pair=1&alerts=1")))
    val origin = address("https://" + requireNotNull(u.rawAuthority))
    val host = URI(origin).host
    require(!host.endsWith(".") && !host.endsWith(".localhost") && host != "[0:0:0:0:0:0:0:1]")
    return origin.removeSuffix(":443")
}

private val cookieFormat = Regex("ivyea_ops_session=[A-Za-z0-9_.-]{1,8192}")
private val contextFormat = Regex("[a-f0-9]{64}")
internal fun restoreServer(j: JSONObject): Peer {
    val url = j.requireText("url")
    require(url == serverOrigin(url) && j.requireText("pin") == "server" && j.routes().isEmpty())
    val id = UUID.fromString(j.requireText("id")).toString()
    val cookie = j.requireText("token")
    val scope = j.requireText("site")
    require(cookieFormat.matches(cookie) && contextFormat.matches(scope))
    return Peer(id, displayName(j.requireText("name")), url, "server", scope, cookie,
        j.get("write") as Boolean, serverUser = j.requireText("serverUser"))
}

internal object Server {
    private val client = OkHttpClient.Builder()
        .cookieJar(CookieJar.NO_COOKIES)
        .connectionPool(ConnectionPool(5, 3, TimeUnit.SECONDS))
        .retryOnConnectionFailure(false).followRedirects(false).followSslRedirects(false)
        .connectTimeout(8,TimeUnit.SECONDS).readTimeout(15,TimeUnit.SECONDS)
        .callTimeout(18,TimeUnit.SECONDS).build()
    // A write must not inherit an idle connection closed by a reverse proxy.
    // Login, logout and business requests are one-shot even after a network error.
    private val writes = client.newBuilder().connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS)).build()
    private val chat by lazy { writes.newBuilder().readTimeout(310,TimeUnit.SECONDS).callTimeout(320,TimeUnit.SECONDS).build() }
    private fun expired(): Nothing = throw ApiError("服务器登录已失效，请重新登录", 401)
    private class Reply(val data: Any, val headers: Headers)
    private fun request(origin: String, path: String, body: JSONObject?, cookie: String? = null, scope: String? = null): Reply {
        require(origin == serverOrigin(origin))
        require(path.startsWith("/") && !path.startsWith("//") && '\\' !in path && '#' !in path && ".." !in path)
        val stream = path == "/ivyea-agent/chat/stream"
        val login = path == "/auth/login"
        val builder = Request.Builder().url("$origin/api$path")
            .header("Origin",origin).header("Accept", if (stream) "text/event-stream" else "application/json")
        if (cookie != null) builder.header("Cookie", cookie)
        if (scope != null) builder.header("X-Ops-Context",scope)
        if (body != null) {
            val bytes = body.toString().toByteArray()
            builder.post(object: RequestBody() {
                override fun contentType() = "application/json; charset=utf-8".toMediaType()
                override fun contentLength() = bytes.size.toLong()
                override fun writeTo(sink: BufferedSink) { sink.write(bytes) }
                override fun isOneShot() = true
            })
        }
        try {
            val transport = when {
                stream -> chat
                body != null -> writes
                else -> client
            }
            transport.newCall(builder.build()).execute().use { r ->
                if (r.header("X-Ops-Context-Changed") == "1") {
                    if (path == "/auth/logout") throw ApiError("账号状态有变化，未确认退出，请重试", 409)
                    expired()
                }
                if (r.code == 401 && !login) expired()
                if (!r.isSuccessful) throw ApiError(when (r.code) {
                    401 -> "账号或密码不正确，或账号暂不可用"
                    403 -> "工作台拒绝访问，请检查账号权限和服务器地址"
                    404 -> if (login) "没有找到 IvyeaOps 登录接口，请检查地址" else "没有找到该记录"
                    429 -> "操作过于频繁，请稍后再试"
                    in 300..399 -> "为保护账号，未跟随跳转。请直接填写最终网址"
                    else -> "服务器请求失败（HTTP " + r.code + "）"
                }, r.code)
                val type = r.header("Content-Type").orEmpty().substringBefore(";").trim()
                if (!type.equals(if (stream) "text/event-stream" else "application/json",true))
                    throw ApiError("未收到工作台数据，请确认这是 IvyeaOps 服务器")
                val src = r.body?.source() ?: throw ApiError("服务器没有返回数据")
                if (src.request(12L * 1024 * 1024 + 1)) throw ApiError("结果过大，请在网页工作台查看")
                val raw = src.readUtf8()
                val data = if (stream) serverAnswer(raw, requireNotNull(body).string("session_id"))
                    else JSONTokener(raw).nextValue()
                if (data is JSONObject && data.has("ok") && !data.optBoolean("ok"))
                    throw ApiError("工作台没有确认结果，请刷新核对")
                return Reply(data, r.headers)
            }
        } catch (e: SSLException) { throw ApiError("证书验证失败，请核对服务器域名或 IP 与证书") }
        catch (e: java.io.IOException) { throw ApiError("无法连接服务器，请检查网络、网址和端口") }
        catch (e: org.json.JSONException) { throw ApiError("无法解析服务器数据，请检查工作台版本") }
    }
    fun login(origin: String, user: String, password: String, label: String): Peer {
        require(user.isNotBlank() && user.length <= 320 && password.length in 1..4096)
        val login = request(origin, "/auth/login", json("username" to user, "password" to password))
        val cookie = login.headers.values("Set-Cookie").map { it.substringBefore(';') }.singleOrNull { cookieFormat.matches(it) }
            ?: throw ApiError("未收到工作台登录凭据，请检查服务器设置")
        try {
            val session = request(origin,"/auth/me",null,cookie)
            val me = session.data as JSONObject
            val identity = me.requireText("username")
            val state = session.headers["X-Ops-Context"].orEmpty()
            val first = login.data as JSONObject
            if (identity != first.string("username") || me.requireText("role") != first.string("role") || !contextFormat.matches(state))
                throw ApiError("无法核对工作台身份，请检查服务器版本")
            val agent = me.string("role") == "admin" || "agents" in me.strings("permissions")
            return Peer(UUID.randomUUID().toString(), displayName(label.ifBlank { URI(origin).authority }),
                origin, "server", state, cookie, agent, serverUser = identity)
        } catch (ex: Exception) {
            runCatching { request(origin,"/auth/logout",JSONObject(),cookie) }
            throw ex
        }
    }
    fun call(peer: Peer, method: String, body: JSONObject): JSONObject {
        require(peer.server && peer.pin == "server" && peer.routes.isEmpty())
        if (method == "disconnect") {
            // A permission change can rotate X-Ops-Context without revoking the cookie.
            // Reconfirm its owner for logout only. Never adopt new grants for other calls.
            val session = request(peer.url, "/auth/me", null, peer.token)
            val state = session.headers["X-Ops-Context"].orEmpty()
            if ((session.data as JSONObject).string("username") != peer.serverUser || !contextFormat.matches(state))
                throw ApiError("未能核对登录身份，请检查工作台账号", 409)
            val result = request(peer.url, "/auth/logout", JSONObject(), peer.token, state).data as JSONObject
            if (result.optBoolean("ok")) return result
            throw ApiError("未确认退出，请重试")
        }
        if (method !in setOf("overview","task","thread","send","read") || method == "send" && !peer.write)
            throw ApiError("请在原工作台核对此操作", 403)
        return ServerData { path, payload ->
            val r = request(peer.url, path, payload, peer.token, peer.site)
            if (path == "/auth/me" && ((r.data as JSONObject).string("username") != peer.serverUser ||
                    r.headers["X-Ops-Context"] != peer.site)) expired()
            r.data
        }.invoke(method, body)
    }
}
