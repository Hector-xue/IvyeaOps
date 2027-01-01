package com.ivyea.ops.beta

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.io.IOException
import java.net.SocketTimeoutException
import javax.net.ssl.SSLException

/** Used only on Main. One unavailable peer never blocks refreshing another peer. */
internal class PeerPolls(private val work: MutableMap<String, Job> = mutableMapOf()) {
    fun busy(key: String) = work.containsKey(key)
    fun any() = work.isNotEmpty()
    fun cancel(key: String) { work.remove(key)?.cancel() }
    fun start(scope: CoroutineScope, key: String, poll: suspend () -> Unit) {
        if (busy(key)) return
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try { poll() }
            finally { if (work[key] === coroutineContext[Job]) work.remove(key) }
        }
        work[key] = job
        job.start()
    }
}

internal val routedReads = setOf("overview", "task", "thread")

/** Only transport failures qualify. A response from a verified host is authoritative, even
 * on rejection. The total includes discovery and alternate paths. No write may enter here. */
internal suspend fun <T : Any> readAcrossRoutes(
    peer: Peer,
    primary: String,
    method: String,
    discovery: suspend () -> String?,
    budgetMs: Long = 75_000,
    read: suspend (String) -> T
): Pair<String, T> {
    require(method in routedReads)
    return withTimeoutOrNull(budgetMs) {
        val options = (listOf(primary, peer.url) + peer.routes).distinct()
        var failure: IOException? = null
        for (url in options) {
            currentCoroutineContext().ensureActive()
            try { return@withTimeoutOrNull url to read(url) }
            catch (ex: IOException) { if (failure !is SSLException) failure = ex }
        }
        currentCoroutineContext().ensureActive()
        val found = discovery()
        if (found != null && found !in options) return@withTimeoutOrNull found to read(found)
        throw failure ?: IOException()
    } ?: throw SocketTimeoutException("等待电脑连接超时")
}

internal fun receipt(result: JSONObject, agree: Boolean): String {
    if (result.optBoolean("ok")) {
        when (result.string("status")) {
            "" -> return if (agree) "批准已提交" else "已拒绝本次操作"
            "executed" -> if (agree) return "广告调整已执行"
            "desktop_pending" -> if (agree) return "广告调整已批准，等待电脑执行"
            "rejected" -> if (!agree) return "已拒绝本次广告调整"
        }
    }
    throw ApiError("未收到匹配的处理回执")
}

internal fun notificationScope(target: String?, boards: List<Board>): String? =
    boards.firstOrNull { !it.revoked && keyHash(it.peer.key) == target }?.peer?.key

internal fun Board.offline(message: String, now: Long): Board =
    if (revoked || now - updated !in 0..86_400_000L) copy(data = null, failure = message, updated = 0)
    else copy(failure = message)
