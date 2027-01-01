package com.ivyea.ops.beta

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.SystemUpdate
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
internal fun UpdateControls(updates: AndroidUpdates) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp).padding(bottom = 8.dp)) {
        val available = updates.offer
        if (available != null) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("可更新至 " + available.version, Modifier.weight(1f), color = Primary,
                    fontWeight = FontWeight.SemiBold)
                TextButton(updates::show, enabled = !updates.checking) { Text("查看新版") }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(if (updates.automatic) "每 12 小时检查一次" else "仅手动检查",
                Modifier.weight(1f), color = Muted, fontSize = 13.sp, lineHeight = 19.sp)
            TextButton({ updates.setAutomaticChecks(!updates.automatic) }, enabled = updates.ready) {
                Text(if (updates.automatic) "关闭自动检查" else "开启自动检查")
            }
        }
        if (updates.status.isNotBlank()) Info(updates.status)
    }
}

@Composable
internal fun UpdateBanner(updates: AndroidUpdates) {
    val available = updates.offer ?: return
    if (!updates.banner) return
    Surface(color = Mint, contentColor = Primary) {
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 6.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.SystemUpdate, null, Modifier.size(22.dp))
            Spacer(Modifier.width(8.dp))
            Text("新版本 " + available.version, Modifier.weight(1f), fontWeight = FontWeight.SemiBold,
                fontSize = 14.sp, lineHeight = 19.sp)
            TextButton(updates::later) { Text("稍后") }
            TextButton(updates::show, enabled = !updates.checking) { Text("查看新版") }
        }
    }
}

@Composable
internal fun UpdateDialog(updates: AndroidUpdates) {
    val available = updates.offer ?: return
    if (!updates.details || !available.newerThan(BuildConfig.VERSION_NAME)) return
    val context = LocalContext.current
    var failed by remember(available) { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = updates::later,
        icon = { Icon(Icons.Outlined.SystemUpdate, null, tint = Primary) },
        title = { Text("发现新版本 " + available.version) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(9.dp)) {
                Text("当前版本 " + BuildConfig.VERSION_NAME, color = Muted)
                Text("GitHub · Hector-xue/IvyeaOps", fontWeight = FontWeight.SemiBold)
                Text("下载后打开 APK，按系统提示覆盖安装。请保留原应用和本机数据。")
                Text("GitHub 提供的 SHA-256", fontSize = 13.sp, color = Muted)
                SelectionContainer {
                    Text(available.digest.removePrefix("sha256:"), fontFamily = FontFamily.Monospace,
                        fontSize = 13.sp, lineHeight = 19.sp)
                }
                Info("稍后提醒会将提示推迟 24 小时，期间也可在「我的」中查看。")
                if (failed) Info("无法打开下载链接，请检查浏览器设置后重试", Danger)
            }
        },
        confirmButton = {
            Button({
                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(available.url)).addCategory(Intent.CATEGORY_BROWSABLE)
                runCatching { context.startActivity(intent) }
                    .onSuccess { updates.later() }
                    .onFailure { failed = true }
            }) { Text("下载 APK") }
        },
        dismissButton = { TextButton(updates::later) { Text("稍后提醒") } }
    )
}
