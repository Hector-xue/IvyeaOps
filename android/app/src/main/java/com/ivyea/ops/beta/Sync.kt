package com.ivyea.ops.beta

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.net.Inet4Address
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume

internal fun privateV4(raw: ByteArray): Boolean {
    if (raw.size != 4) return false
    val a = raw[0].toInt() and 255
    val b = raw[1].toInt() and 255
    return a == 10 || a == 172 && b in 16..31 || a == 192 && b == 168 || a == 100 && b in 64..127
}

@Suppress("DEPRECATION")
private suspend fun discover(context: Context, pin: String): String? = withTimeoutOrNull(4500L) {
    val nsd = context.getSystemService(NsdManager::class.java) ?: return@withTimeoutOrNull null
    suspendCancellableCoroutine { continuation ->
        val queue = java.util.ArrayDeque<NsdServiceInfo>()
        val lock = Any()
        var active = true
        var resolving = false
        lateinit var listener: NsdManager.DiscoveryListener
        fun stop(url: String? = null) {
            synchronized(lock) {
                if (!active) return
                active = false
            }
            runCatching { nsd.stopServiceDiscovery(listener) }
            if (continuation.isActive) continuation.resume(url)
        }
        fun next() {
            val service = synchronized(lock) {
                if (!active || resolving || queue.isEmpty()) return
                resolving = true
                queue.removeFirst()
            }
            try {
                nsd.resolveService(service, object : NsdManager.ResolveListener {
                    override fun onResolveFailed(s: NsdServiceInfo, error: Int) {
                        synchronized(lock) { resolving = false }
                        next()
                    }
                    override fun onServiceResolved(s: NsdServiceInfo) {
                        val host = s.host
                        val advertised = s.attributes["pin"]?.toString(Charsets.UTF_8)
                        if (advertised == pin && host is Inet4Address && privateV4(host.address) && s.port in 1..65535) {
                            stop("https://" + host.hostAddress + ":" + s.port)
                        } else onResolveFailed(s, 0)
                    }
                })
            } catch (_: Exception) { stop() }
        }
        listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(type: String) = Unit
            override fun onDiscoveryStopped(type: String) = Unit
            override fun onStartDiscoveryFailed(type: String, code: Int) = stop()
            override fun onStopDiscoveryFailed(type: String, code: Int) = Unit
            override fun onServiceLost(service: NsdServiceInfo) = Unit
            override fun onServiceFound(service: NsdServiceInfo) {
                synchronized(lock) { if (active && queue.size < 20) queue.add(service) }
                next()
            }
        }
        try { nsd.discoverServices("_ivyeaops._tcp.", NsdManager.PROTOCOL_DNS_SD, listener) }
        catch (_: Exception) { stop() }
        continuation.invokeOnCancellation { stop() }
    }
}

internal object Sync {
    private val routes = ConcurrentHashMap<String, String>()
    fun route(peer: Peer) = routes[peer.key] ?: peer.url
    fun reset(peer: Peer) { routes.remove(peer.key) }
    suspend fun request(peer: Peer, method: String, body: JSONObject = JSONObject()) =
        withContext(Dispatchers.IO) {
            require(method !in routedReads)
            if (peer.server) Server.call(peer, method, body) else Wire.invoke(peer, method, body, route(peer))
        }

    suspend fun read(context: Context, peer: Peer, method: String, body: JSONObject = JSONObject()): JSONObject =
        withContext(Dispatchers.IO) {
            if (peer.server) {
                require(method in routedReads)
                return@withContext Server.call(peer, method, body)
            }
            val (url, data) = readAcrossRoutes(peer, route(peer), method, { discover(context, peer.pin) }) {
                Wire.fetch(peer, it, method, body)
            }
            kotlinx.coroutines.currentCoroutineContext().ensureActive()
            routes[peer.key] = url
            data
        }

    fun invalidate(context: Context, peer: Peer) {
        Safe(context).invalidate(peer)
        clearNotice(context, peer)
        reset(peer)
    }

    suspend fun update(context: Context, old: Board): Board = withContext(Dispatchers.IO) {
        val peer = old.peer
        val start = System.currentTimeMillis()
        try {
            val data = read(context, peer, "overview")
            kotlinx.coroutines.currentCoroutineContext().ensureActive()
            val overview = Overview(data)
            val safe = Safe(context)
            val changed = safe.seen(peer, data, overview, start)
            if (safe.invalid(peer)) return@withContext Board(peer, failure = if (peer.server) "请重新登录服务器" else "授权已失效，请重新配对", revoked = true)
            if (changed && safe.notices()) runCatching { notifyChange(context, peer) }
            Board(peer, overview, null, System.currentTimeMillis())
        } catch (ex: CancellationException) { throw ex }
        catch (ex: Exception) {
            if (ex is ApiError && (ex.status == 401 || !peer.server && ex.status in listOf(403, 410))) {
                invalidate(context, peer)
                Board(peer, failure = ex.reason(), revoked = true)
            } else if (Safe(context).invalid(peer)) {
                Board(peer, failure = if (peer.server) "请重新登录服务器" else "授权已失效，请重新配对", revoked = true)
            } else old.offline(ex.reason(), System.currentTimeMillis())
        }
    }

    private const val job = "ivyea.beta.sync"
    private const val channel = "ivyea.beta.notifications"
    fun schedule(context: Context, enabled: Boolean) {
        val work = WorkManager.getInstance(context)
        if (enabled) {
            val request = PeriodicWorkRequestBuilder<NoticeWorker>(15, TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).build()
            work.enqueueUniquePeriodicWork(job, ExistingPeriodicWorkPolicy.KEEP, request)
        } else {
            work.cancelUniqueWork(job)
            context.getSystemService(NotificationManager::class.java)?.let { manager ->
                // Include the legacy untagged notification. Leave the foreground service alone.
                manager.activeNotifications.filter { it.id == NOTICE_ID }.forEach { manager.cancel(it.tag, it.id) }
            }
        }
    }
    fun allowed(context: Context): Boolean {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return false
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED) return false
        return manager.areNotificationsEnabled() && manager.getNotificationChannel(channel)?.importance != NotificationManager.IMPORTANCE_NONE
    }
    private const val NOTICE_ID = 719
    const val ACTION_UPDATES = "com.ivyea.ops.beta.UPDATES"
    fun clearNotice(context: Context, peer: Peer) {
        context.getSystemService(NotificationManager::class.java)?.cancel(keyHash(peer.key), NOTICE_ID)
    }

    private fun notifyChange(context: Context, peer: Peer) {
        if (!allowed(context)) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.createNotificationChannel(NotificationChannel(channel, "待处理与新消息", NotificationManager.IMPORTANCE_DEFAULT))
        val tag = keyHash(peer.key)
        val intent = Intent(context, MainActivity::class.java).apply {
            action = ACTION_UPDATES
            // Extras alone do not distinguish PendingIntents. Never embed a host or token.
            data = Uri.fromParts("ivyea-update", tag, null)
            flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val open = PendingIntent.getActivity(context, 111, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        manager.notify(tag, NOTICE_ID, NotificationCompat.Builder(context, channel)
            .setSmallIcon(R.drawable.notice)
            .setContentTitle("IvyeaOps · 工作台有新动态")
            .setContentText("打开应用查看最新待办和消息")
            .setAutoCancel(true)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(open).build())
        // A removal or opt-out may have raced with a late background response.
        val safe = Safe(context)
        if (!safe.notices() || safe.invalid(peer) || safe.load().none { it.key == peer.key }) clearNotice(context, peer)
    }
}

class NoticeWorker(private val context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val safe = Safe(context)
        if (!safe.notices() || !Sync.allowed(context)) return@withContext Result.success()
        val peers = runCatching { safe.load() }.getOrElse { return@withContext Result.retry() }
        coroutineScope { peers.map { async { Sync.update(context, Board(it)) } }.awaitAll() }
        Result.success()
    }
}
