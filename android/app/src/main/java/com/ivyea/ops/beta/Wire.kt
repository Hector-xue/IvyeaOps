package com.ivyea.ops.beta

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Response
import okhttp3.OkHttpClient
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resumeWithException
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.RequestBody
import okio.BufferedSink
import org.json.JSONObject
import java.io.IOException
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.X509TrustManager

internal class ApiError(message: String, val status: Int = 0) : Exception(message)
internal fun Throwable.reason(): String = when (this) {
    is ApiError -> message ?: "请求失败"
    is SSLException -> "电脑身份验证失败，请核对配对信息"
    is IOException -> "暂时连不上电脑，请检查网络和桌面端"
    is java.security.GeneralSecurityException -> "本机安全存储不可用，请先解锁设备"
    else -> "无法读取数据，请检查桌面端版本"
}

/** Private peer identity is its exact leaf certificate, authenticated out of band in the QR.
 * Both handshake and endpoint verification enforce this even when network addresses change. */
internal class PeerTrust(pin: String) : X509TrustManager {
    private val expected = validPin(pin)
    fun matches(leaf: X509Certificate?): Boolean {
        if (leaf == null) return false
        leaf.checkValidity()
        return MessageDigest.isEqual(expected, MessageDigest.getInstance("SHA-256").digest(leaf.encoded))
    }
    override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
        if (authType.isBlank() || !matches(chain.firstOrNull())) throw CertificateException("证书与配对信息不符")
    }
    override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {
        throw CertificateException("不支持客户端证书")
    }
    override fun getAcceptedIssuers() = emptyArray<X509Certificate>()
}

internal object Wire {
    private val clients = mutableMapOf<String, OkHttpClient>()
    @Synchronized private fun client(pin: String): OkHttpClient = clients.getOrPut(pin) {
        if (clients.size >= 16) clients.remove(clients.keys.first())
        val trust = PeerTrust(pin)
        val ssl = SSLContext.getInstance("TLS")
        ssl.init(null, arrayOf(trust), null)
        OkHttpClient.Builder()
            .sslSocketFactory(ssl.socketFactory, trust)
            .hostnameVerifier { _, session ->
                runCatching { trust.matches(session.peerCertificates.firstOrNull() as? X509Certificate) }.getOrDefault(false)
            }
            .proxy(java.net.Proxy.NO_PROXY)
            .protocols(listOf(Protocol.HTTP_1_1))
            .retryOnConnectionFailure(false)
            .followRedirects(false).followSslRedirects(false)
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(35, TimeUnit.SECONDS)
            .callTimeout(50, TimeUnit.SECONDS)
            .build()
    }
    fun pair(code: PairCode, phone: String): Peer =
        Peer.from(call(code.url, code.pin, null, "pair", json("secret" to code.secret, "name" to displayName(phone))), code)

    fun invoke(peer: Peer, method: String, body: JSONObject = JSONObject(), url: String = peer.url): JSONObject {
        require(method in listOf("state", "overview", "task", "thread", "send", "decide", "read", "dispatch", "disconnect"))
        if (!peer.write && method in listOf("decide", "dispatch", "send", "read")) throw ApiError("当前电脑仅允许查看")
        if (method != "state" && method != "disconnect") body.put("site", peer.site)
        return call(url, peer.pin, peer.token, method, body)
    }
    /** Read attempts are cancellable, including an in-flight socket during a network change. */
    suspend fun fetch(peer: Peer, url: String, method: String, body: JSONObject): JSONObject {
        require(method in routedReads)
        val exchange = buildCall(url, peer.pin, peer.token, method, body.put("site", peer.site))
        return suspendCancellableCoroutine { result ->
            result.invokeOnCancellation { exchange.cancel() }
            exchange.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) { result.resumeWithException(e) }
                override fun onResponse(call: Call, response: Response) {
                    result.resumeWith(runCatching { parse(response) })
                }
            })
        }
    }
    private fun call(url: String, pin: String, token: String?, method: String, body: JSONObject): JSONObject =
        parse(buildCall(url, pin, token, method, body).execute())
    private fun buildCall(url: String, pin: String, token: String?, method: String, body: JSONObject): Call {
        require(address(url) == url)
        val payload = body.toString().toByteArray()
        val request = Request.Builder().url("$url/v1/$method")
            .post(object : RequestBody() {
                override fun contentType() = "application/json; charset=utf-8".toMediaType()
                override fun contentLength() = payload.size.toLong()
                override fun writeTo(sink: BufferedSink) { sink.write(payload) }
                override fun isOneShot() = true
            }).apply {
                if (token != null) header("Authorization", "Bearer $token")
            }.build()
        val base = client(pin)
        val transport = if (method == "send") base.newBuilder()
            .readTimeout(315, TimeUnit.SECONDS).callTimeout(330, TimeUnit.SECONDS).build() else base
        return transport.newCall(request)
    }
    private fun parse(value: Response): JSONObject {
        value.use { response ->
            val stream = response.body?.source() ?: throw ApiError("未收到电脑响应")
            val max = 8L * 1024 * 1024
            if (stream.request(max + 1)) throw ApiError("内容过大，请在电脑查看")
            val result = runCatching { JSONObject(stream.readUtf8()) }.getOrNull()
            if (!response.isSuccessful) {
                val reason = result?.string("error")?.takeIf { it.isNotBlank() }?.take(320) ?: when (response.code) {
                    401, 403 -> "授权已失效或无权限，请在电脑端检查"
                    410 -> "配对码或操作已失效"
                    else -> "电脑暂时无法处理请求（" + response.code + "）"
                }
                throw ApiError(reason, response.code)
            }
            return result ?: throw ApiError("返回数据格式不受支持")
        }
    }
}
