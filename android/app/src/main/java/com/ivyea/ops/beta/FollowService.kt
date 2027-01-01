package com.ivyea.ops.beta

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.IBinder
import android.os.SystemClock
import androidx.compose.ui.platform.LocalContext
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.*

class FollowService : Service() {
    companion object {
        private const val CHANNEL = "ivyea.beta.follow"
        private const val ID = 722
        private const val DURATION = 15L * 60 * 1000
        private const val STOP = "com.ivyea.ops.beta.STOP"
        internal var until by mutableStateOf(0L)
            private set
        internal var status by mutableStateOf("")
            private set
    }
    private val job = SupervisorJob()
    private val service = CoroutineScope(job + Dispatchers.Main.immediate)
    override fun onBind(intent: Intent?): IBinder? = null
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val safe = Safe(this)
        if (intent == null || intent.action == STOP || !safe.notices() || !Sync.allowed(this)) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (until > 0L) return START_NOT_STICKY
        val manager = getSystemService(NotificationManager::class.java) ?: run { stopSelf(); return START_NOT_STICKY }
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "限时跟进", NotificationManager.IMPORTANCE_LOW))
        val stop = PendingIntent.getService(this, 120, Intent(this, FollowService::class.java).setAction(STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val open = PendingIntent.getActivity(this, 121, Intent(this, MainActivity::class.java)
            .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP), PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.notice).setContentIntent(open)
            .setContentTitle("正在跟进工作台")
            .setContentText("每轮约 20 秒，15 分钟后自动停止")
            .setWhen(System.currentTimeMillis() + DURATION).setUsesChronometer(true)
            .setChronometerCountDown(true).setOngoing(true).setOnlyAlertOnce(true)
            .addAction(R.drawable.notice, "停止跟进", stop).build()
        try { startForeground(ID, notification) } catch (_: Exception) {
            status = "系统未允许后台跟进，请保持应用在前台"
            stopSelf()
            return START_NOT_STICKY
        }
        until = SystemClock.elapsedRealtime() + DURATION
        status = "正在连接"
        service.launch {
            delay(DURATION)
            stopSelf()
        }
        service.launch {
            val polls = PeerPolls()
            val lastResult = mutableMapOf<String, Boolean>()
            try {
                while (isActive && SystemClock.elapsedRealtime() < until && safe.notices() && Sync.allowed(this@FollowService)) {
                    val peers = withContext(Dispatchers.IO) { safe.load() }
                    if (peers.isEmpty()) break
                    val current = peers.map { it.key }.toSet()
                    for (key in lastResult.keys - current) {
                        polls.cancel(key)
                        lastResult.remove(key)
                    }
                    for (peer in peers) {
                        lastResult.putIfAbsent(peer.key, false)
                        polls.start(this, peer.key) {
                            val board = Sync.update(this@FollowService, Board(peer))
                            lastResult[peer.key] = board.available
                            status = lastResult.values.count { it }.toString() + " / " + lastResult.size + " 台已同步"
                        }
                    }
                    delay(20_000L)
                }
            } catch (_: CancellationException) {
                return@launch
            } catch (_: Exception) {
                status = "跟进已中断，请重新连接"
            }
            stopSelf()
        }
        return START_NOT_STICKY
    }
    override fun onTimeout(startId: Int, fgsType: Int) { stopSelf() }
    override fun onDestroy() {
        job.cancel()
        until = 0L
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }
}

@Composable
internal fun FollowControls(vm: Workspace) {
    val context = LocalContext.current
    val endpoint = FollowService.until
    var now by remember { mutableStateOf(SystemClock.elapsedRealtime()) }
    LaunchedEffect(endpoint, vm.notices) {
        if (!vm.notices && endpoint > 0L) context.stopService(Intent(context, FollowService::class.java))
        while (endpoint > 0L) { now = SystemClock.elapsedRealtime(); delay(1000L) }
    }
    if (vm.boards.isEmpty() || !vm.notices) return
    HorizontalDivider()
    Column(Modifier.padding(16.dp)) {
        Text("限时跟进", fontWeight = FontWeight.SemiBold)
        if (endpoint > 0L) {
            val seconds = ((endpoint - now) / 1000).coerceAtLeast(0)
            Info(FollowService.status + " · 剩余 " + seconds / 60 + " 分 " + seconds % 60 + " 秒")
            OutlinedButton({ context.stopService(Intent(context, FollowService::class.java)) }) { Text("停止跟进") }
        } else {
            Info("等待审批时，每轮结束 20 秒后再次检查。系统可能限制运行，开启后耗电会增加。")
            OutlinedButton({
                if (!Sync.allowed(context)) vm.notice = "请先在系统设置允许通知"
                else runCatching { context.startForegroundService(Intent(context, FollowService::class.java)) }
                    .onFailure { vm.notice = "无法启动跟进，请保持应用在前台" }
            }) { Text("跟进 15 分钟") }
        }
    }
}
