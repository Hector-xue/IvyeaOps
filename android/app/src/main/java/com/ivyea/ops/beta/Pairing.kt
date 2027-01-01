package com.ivyea.ops.beta

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.*

@Composable
internal fun Pairing(vm: Workspace) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var denied by rememberSaveable { mutableStateOf(false) }
    var picking by rememberSaveable { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    var raw by remember { mutableStateOf("") }
    var paste by remember { mutableStateOf(false) }
    val preview = vm.preview
    fun deliver(text: String) {
        if (vm.route?.page != Page.Pair || vm.preview != null || vm.saving) return
        vm.scanning = false
        paste = false
        raw = ""
        problem = null
        vm.parse(text.trim())
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        picking = false
        if (uri != null) {
            vm.scanning = false
            busy = true
            scope.launch {
                try {
                    val decoded = withContext(Dispatchers.IO) { decodePairImage(context.contentResolver, uri) }
                    ensureActive()
                    deliver(decoded)
                } catch (cancel: CancellationException) { throw cancel }
                catch (_: SecurityException) { problem = "无法读取这张图片，请从相册重新选择。" }
                catch (_: java.io.IOException) { problem = "图片无法打开，请选择已下载到本机的照片。" }
                catch (_: Exception) { problem = "未找到清晰的二维码，请保留完整边角并裁去多余背景后重试。" }
                finally { busy = false }
            }
        }
    }
    val album: () -> Unit = {
        if (!picking && !busy) {
            problem = null
            picking = true
            try { picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }
            catch (_: Exception) {
                picking = false
                vm.scanning = false
                problem = "未能打开系统相册，请改用相机或粘贴配对码。"
            }
        }
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        denied = !granted
        vm.scanning = granted && vm.route?.page == Page.Pair
    }
    if (vm.scanning && preview == null && !picking) {
        ScanCamera(onCode = { deliver(it) }, album = album, dismiss = { vm.scanning = false })
        return
    }
    if (busy || picking) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                CircularProgressIndicator(Modifier.size(34.dp), strokeWidth = 3.dp)
                Text(if (busy) "正在识别图片中的二维码" else "请在系统相册中选择图片", color = if (vm.scanning) Color.White else Muted)
            }
        }
        return
    }
    key(preview) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 18.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)) {
            if (preview != null) {
                ConfirmDesktop(vm, preview)
                return@Column
            }
            ServerLogin(vm)
            Panel {
                Row(Modifier.fillMaxWidth().background(Brush.horizontalGradient(listOf(Color(0xffe2f3ec), Color(0xfff4faf7))))
                    .padding(17.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    Box(Modifier.size(54.dp).background(Color.White, RoundedCornerShape(16.dp)), contentAlignment = Alignment.Center) {
                        Icon(Icons.Outlined.QrCode2, null, Modifier.size(35.dp), tint = Primary)
                    }
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text("使用二维码", color = Ink, fontWeight = FontWeight.Bold, fontSize = 18.sp)
                        Text("网页「设备中心 → 连接手机」\n电脑客户端「手机配对」", color = Muted, fontSize = 13.sp, lineHeight = 19.sp)
                    }
                }
                Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Action("扫描二维码", Icons.Outlined.QrCodeScanner) {
                        problem = null
                        denied = false
                        if (context.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
                            vm.scanning = true
                        else camera.launch(Manifest.permission.CAMERA)
                    }
                    OutlinedButton(album, Modifier.fillMaxWidth().heightIn(min = 50.dp),
                        shape = RoundedCornerShape(14.dp)) {
                        Icon(Icons.Outlined.PhotoLibrary, null, Modifier.size(19.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("从相册选择", fontSize = 15.sp)
                    }
                    problem?.let { Info(it, Danger) }
                    if (denied && context.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
                        Info("相机权限未开启。选择相册图片无需相机权限。", Amber)
                        TextButton({
                            runCatching { context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                Uri.fromParts("package", context.packageName, null))) }
                                .onFailure { problem = "请前往系统设置，允许 IvyeaOps 使用相机。" }
                        }) { Text("打开权限设置") }
                    }
                    HorizontalDivider(color = Rule)
                    Row(Modifier.fillMaxWidth().clickable { paste = !paste; raw = "" }.heightIn(min = 44.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Icon(Icons.Outlined.ContentPaste, null, tint = Muted, modifier = Modifier.size(19.dp))
                        Text("粘贴配对码", Modifier.weight(1f), color = Ink, fontSize = 15.sp)
                        Icon(if (paste) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, null, tint = Muted)
                    }
                    if (paste) {
                        OutlinedTextField(raw, { raw = it }, Modifier.fillMaxWidth(), label = { Text("完整配对码") },
                            singleLine = true, visualTransformation = PasswordVisualTransformation(), isError = raw.length > 4096)
                        if (raw.length > 4096) Info("配对码过长，请重新复制。", Danger)
                        Action("检查配对信息", Icons.Outlined.Shield, raw.isNotBlank() && raw.length <= 4096) { deliver(raw) }
                    }
                }
            }
            Row(Modifier.padding(horizontal = 4.dp), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                Icon(Icons.Outlined.Lock, null, tint = Muted, modifier = Modifier.padding(top = 2.dp).size(16.dp))
                Text("图片仅在手机上识别。电脑配对码 5 分钟内有效，请勿转发，连接后请删除截图。",
                    fontSize = 13.sp, lineHeight = 20.sp, color = Muted)
            }
        }
    }
}

@Composable
private fun ConfirmDesktop(vm: Workspace, preview: PairCode) {
    var name by remember(preview) { mutableStateOf(Build.MODEL.take(24)) }
    Text("核对连接信息", fontWeight = FontWeight.Bold, fontSize = 23.sp)
    Panel {
        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Icon(Icons.Outlined.Computer, null, tint = Primary)
                Text(preview.name, Modifier.weight(1f), fontWeight = FontWeight.Bold, fontSize = 18.sp)
                Chip(if (preview.write) "允许操作" else "只读授权", if (preview.write) Amber else Primary)
            }
            Text(preview.url, color = Primary, fontSize = 14.sp)
            if (preview.routes.any { it != preview.url })
                Info("另有 " + preview.routes.count { it != preview.url } + " 个备用专网地址。换网时会重新核对电脑证书。")
            HorizontalDivider(color = Rule)
            Info(if (preview.write) "此手机可发送对话、派单和审批，可能影响真实业务。请仅连接可信电脑。"
                else "此手机可以查看工作台信息，不能发起任务或审批。", if (preview.write) Amber else Muted)
            Info("证书指纹 · " + preview.pin.take(12) + "…" + preview.pin.takeLast(8))
        }
    }
    OutlinedTextField(name, { name = it.take(24) }, Modifier.fillMaxWidth(), label = { Text("此手机的名称") },
        enabled = !vm.saving, singleLine = true)
    if (vm.saving) Info("等待电脑确认，请勿重复提交", Primary)
    Action("确认连接", Icons.Outlined.Link, !vm.saving && name.isNotBlank()) { vm.pair(preview, name) }
    TextButton({ vm.preview = null }, Modifier.fillMaxWidth(), enabled = !vm.saving) { Text("重新扫描") }
}
