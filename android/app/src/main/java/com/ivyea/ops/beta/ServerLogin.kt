package com.ivyea.ops.beta

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.*
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
internal fun ServerLogin(vm: Workspace) {
    Panel { Entry(Icons.Outlined.Dns, "登录服务器", "直接连接已有的 IvyeaOps 工作台") { vm.push(Route(Page.Server)) } }
}

@Composable
internal fun ServerForm(vm: Workspace, route: Route) {
    val previous = vm.board?.peer?.takeIf { it.server }
    val fixed = previous != null || route.id.isNotBlank()
    var endpoint by remember(route) { mutableStateOf(previous?.url ?: route.id) }
    var account by remember(route) { mutableStateOf(previous?.serverUser.orEmpty()) }
    var password by remember(route) { mutableStateOf("") }
    var show by remember(route) { mutableStateOf(false) }
    var editing by remember(route) { mutableStateOf(!fixed) }
    val origin = remember(endpoint) { runCatching { serverOrigin(endpoint) }.getOrNull() }
    val input = Modifier.fillMaxWidth()
    val enabled = !vm.saving
    val shape = RoundedCornerShape(14.dp)
    Column(input.background(Mint, RoundedCornerShape(21.dp)).padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Icon(Icons.Outlined.CloudQueue, null, tint = Primary)
            Text("服务器直连", color = Primary, fontWeight = FontWeight.SemiBold, fontSize = 16.sp)
        }
        Text(origin ?: "使用网页工作台的地址", color = Ink, fontSize = 18.sp, fontWeight = FontWeight.Bold, lineHeight = 25.sp)
        Info(if (origin == null) "支持 HTTPS 域名或证书匹配的 IP 和端口。电脑关机后也能访问在线服务器。"
            else "请核对上方网址与常用工作台一致，再输入账号和密码。")
    }
    if (editing) {
        OutlinedTextField(endpoint, {
            endpoint = it.take(540); password = ""; show = false
        }, input.testTag("origin"), singleLine = true, enabled = enabled, shape = shape,
            label = { Text("服务器地址") }, placeholder = { Text("https://ops.example.com") },
            isError = endpoint.isNotBlank() && origin == null,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next))
        if (endpoint.isNotBlank() && origin == null)
            Info("请填写 HTTPS 根地址或设备中心的扫码网址。不要带登录参数或其他页面路径。", Danger)
    } else if (previous == null) {
        TextButton({ editing = true; password = ""; show = false }, enabled = enabled) { Text("修改服务器地址") }
    }
    OutlinedTextField(account, { account = it.take(320) }, input.testTag("account"), enabled = enabled && previous == null,
        shape = shape, singleLine = true, label = { Text("工作台账号") }, placeholder = { Text("用户名或邮箱") },
        leadingIcon = { Icon(Icons.Outlined.PersonOutline, null) },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next, autoCorrectEnabled = false))
    OutlinedTextField(password, { password = it.take(4096) }, input.testTag("password"), enabled = enabled, singleLine = true,
        label = { Text("登录密码") }, shape = shape, leadingIcon = { Icon(Icons.Outlined.Lock, null) },
        trailingIcon = { IconButton({ show = !show }) {
            Icon(if (show) Icons.Outlined.VisibilityOff else Icons.Outlined.Visibility, if (show) "隐藏密码" else "显示密码")
        } }, visualTransformation = if (show) VisualTransformation.None else PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done))
    Action(if (enabled) "登录工作台" else "正在验证身份", Icons.Outlined.ArrowForward,
        enabled && origin != null && account.isNotBlank() && password.isNotEmpty()) {
        vm.login(requireNotNull(origin),account.trim(),password)
        password = ""; show = false
    }
    Info("仅在本机加密保存登录会话。消息已读和对话会同步到服务器。审批和派单请在原工作台处理。")
    if (!fixed) Info("也可在网页「设备中心 → 连接手机 → 扫码访问」找到地址二维码。")
}

@Composable
internal fun ServerSettings(vm: Workspace, b: Board) {
    val peer = b.peer
    var name by remember(peer) { mutableStateOf(peer.name) }
    Panel {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            Chip("服务器直连")
            Text(peer.url, fontWeight = FontWeight.Bold)
            Info("当前账号 · " + peer.serverUser)
            Info("连接绑定此服务器。要切换地址，请添加另一个工作台。")
        }
    }
    OutlinedTextField(name, { name = it.take(48) }, Modifier.fillMaxWidth(), label = { Text("工作台备注") }, singleLine = true)
    Action("保存备注", Icons.Outlined.Check, !vm.saving && name.isNotBlank() && name.trim() != peer.name) {
        vm.edit(peer, name, peer.url)
    }
    if (b.revoked) Action("重新登录", Icons.Outlined.Login, !vm.saving) { vm.push(Route(Page.Server,peer.key)) }
    else OutlinedButton({ vm.refresh() }, Modifier.fillMaxWidth(), enabled = !vm.refreshing(peer.key) && !vm.saving) {
        Text("重新检查连接")
    }
    TextButton({
        vm.confirm = Confirm("退出此工作台？","退出本机登录并清除本机的概况和草稿。网页和其他设备保持登录。","确认退出",true) {
            vm.remove(peer,false)
        }
    }, enabled = !vm.saving) { Text("退出服务器", color = Danger) }
    if (!b.available) TextButton({
        vm.confirm = Confirm("仅清除本机记录？","服务器上的会话可能仍然有效。本机草稿和登录信息将被清除。","移除本机记录",true) {
            vm.remove(peer,true)
        }
    }, enabled = !vm.saving) { Text("仅移除本机记录", color = Danger) }
}
