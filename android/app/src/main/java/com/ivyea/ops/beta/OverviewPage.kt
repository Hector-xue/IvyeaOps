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

import android.Manifest
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleResumeEffect

@Composable
internal fun Welcome(vm: Workspace) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 14.dp)) {
        Box(Modifier.fillMaxWidth().height(212.dp).background(
            Brush.linearGradient(listOf(Color(0xffe7f6f1), Color(0xffd5ece5))), RoundedCornerShape(26.dp)),
            contentAlignment = Alignment.Center) {
            Box(Modifier.size(180.dp).border(1.dp, Color.White.copy(.7f), CircleShape))
            Box(Modifier.size(132.dp).border(1.dp, Color.White.copy(.8f), CircleShape))
            Row(verticalAlignment = Alignment.CenterVertically) {
                DeviceTile(Icons.Outlined.Computer, false)
                Row(Modifier.padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    repeat(3) { Box(Modifier.size(4.dp).background(Primary.copy(alpha = .6f), CircleShape)) }
                }
                DeviceTile(Icons.Outlined.PhoneAndroid, true)
            }
        }
        Spacer(Modifier.height(26.dp))
        Text("随身工作台", fontSize = 25.sp, lineHeight = 34.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(10.dp))
        Text("连接已有服务器，随时查看消息、任务与对话。也可以与 Windows 客户端配对。", fontSize = 15.sp, color = Muted, lineHeight = 24.sp)
        Spacer(Modifier.height(24.dp))
        Action("登录服务器", Icons.Outlined.CloudQueue) { vm.push(Route(Page.Server)) }
        Spacer(Modifier.height(10.dp))
        OutlinedButton({ vm.push(Route(Page.Pair)) }, Modifier.fillMaxWidth().heightIn(min = 50.dp),
            shape = RoundedCornerShape(14.dp)) {
            Icon(Icons.Outlined.QrCodeScanner, null, Modifier.size(19.dp))
            Spacer(Modifier.width(8.dp))
            Text("扫码或从相册连接", fontSize = 15.sp)
        }
        Spacer(Modifier.height(16.dp))
        Info("在网页「设备中心」打开连接二维码，或在电脑客户端选择「手机配对」。")
    }
}

@Composable
private fun DeviceTile(icon: ImageVector, dark: Boolean) {
    Box(Modifier.size(72.dp).background(if (dark) Primary else Color.White, RoundedCornerShape(22.dp)),
        contentAlignment = Alignment.Center) { Icon(icon, null, Modifier.size(36.dp), tint = if (dark) Color.White else Primary) }
}

private fun <T> List<Board>.allItems(choices: (Overview) -> List<T>, time: (T) -> String): List<Pair<Board, T>> =
    flatMap { board -> board.data?.let { choices(it).map { item -> board to item } }.orEmpty() }
        .sortedByDescending { time(it.second).epoch() }

@Composable
private fun Filter(options: List<String>, index: Int, onClick: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEachIndexed { i, title ->
            FilterChip(index == i, { onClick(i) }, { Text(title) }, shape = CircleShape)
        }
    }
}

@Composable
private fun TaskEntry(vm: Workspace, b: Board, task: Task) {
    val tone = when (task.status) { "waiting" -> Amber; "failed" -> Danger; "running" -> Primary; else -> Muted }
    Entry(if (task.status == "waiting") Icons.Outlined.PendingActions else Icons.Outlined.TaskAlt, task.title,
        task.summary, listOf(b.peer.name, task.source, task.time.stamp()).filter(String::isNotBlank).joinToString(" · "),
        task.state, tone) { vm.push(Route(Page.Task, b.peer.key, task.id)) }
}
@Composable
private fun MessageEntry(vm: Workspace, b: Board, message: Message) {
    Entry(if (message.read) Icons.Outlined.Drafts else Icons.Outlined.MailOutline, message.title, message.text,
        b.peer.name + "   " + message.time.stamp(), if (!message.read) "未读" else "",
        if (message.read) Muted else Primary) { vm.push(Route(Page.Message, b.peer.key, message.id)) }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun OverviewPage(vm: Workspace) {
    val boards = vm.visible
    val state = vm.filter
    val query = vm.query
    val tasks = remember(boards) { boards.allItems({ it.tasks }, { it.time }) }
    val threads = remember(boards) { boards.allItems({ it.threads }, { it.time }) }
    val messages = remember(boards) { boards.allItems({ it.messages }, { it.time }) }
    val waiting = tasks.filter { it.second.status == "waiting" }
    val unread = messages.filterNot { it.second.read }
    val page = vm.tab
    val filteredTasks = tasks.filter { (_, t) ->
        (t.title + t.summary + t.source).contains(query.trim(), true) &&
            when (state) { 1 -> t.status == "waiting"; 2 -> t.inProgress; 3 -> t.status == "failed"; 4 -> t.status == "done"; else -> true }
    }
    val filteredThreads = threads.filter { (_, t) -> (t.title + t.summary).contains(query.trim(), true) }
    val filteredMessages = messages.filter { (_, m) -> (state == 0 || !m.read) && (m.title + m.text).contains(query.trim(), true) }
    var choosing by remember { mutableStateOf(false) }
    val writable = boards.filter { it.available && it.peer.write }
    if (choosing) AlertDialog(onDismissRequest = { choosing = false }, title = { Text("选择工作台") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState())) { writable.forEach { b ->
            Entry(Icons.Outlined.Computer, b.peer.name, Sync.route(b.peer)) {
                choosing = false
                vm.push(Route(Page.Chat, b.peer.key))
            }
        } }
    }, confirmButton = { TextButton({ choosing = false }) { Text("取消") } })

    PullToRefreshBox(isRefreshing = vm.waitingForAll, onRefresh = { vm.refresh() }, modifier = Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 17.dp, end = 17.dp, top = 6.dp, bottom = 26.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (page != Tab.Profile) {
                if (vm.boards.size > 1) item {
                    Filter(listOf("全部工作台") + vm.boards.map { it.peer.name }, vm.boards.indexOfFirst { it.peer.key == vm.scope } + 1) {
                        vm.scope = vm.boards.getOrNull(it - 1)?.peer?.key
                    }
                }
                boards.forEach { b ->
                    if (b.failure != null) item {
                        Panel { Entry(Icons.Outlined.CloudOff, b.peer.name, b.failure,
                            if (b.data == null) "点此检查连接" else "显示缓存 · " + java.time.Instant.ofEpochMilli(b.updated).toString().stamp(),
                            tone = Amber) { vm.push(Route(Page.Device, b.peer.key)) } }
                    }
                    b.data?.warnings?.takeIf { it.isNotEmpty() }?.let { errors ->
                        item { Info(b.peer.name + " · " + errors.joinToString(" · "), Amber) }
                    }
                }
            }
            if (page == Tab.Home) {
                item {
                    Panel {
                        Column(Modifier.padding(18.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text("工作概况", fontWeight = FontWeight.SemiBold, fontSize = 17.sp, modifier = Modifier.weight(1f))
                                Chip(boards.count { it.available }.toString() + " / " + boards.size + " 台在线")
                            }
                            Spacer(Modifier.height(16.dp))
                            Row(Modifier.fillMaxWidth()) {
                                val hasData = boards.any { it.data != null }
                                Counter("待处理", if (hasData) waiting.size.toString() else "—", Amber) { vm.go(Tab.Tasks, 1) }
                                Counter("进行中", if (hasData) tasks.count { it.second.inProgress }.toString() else "—", Primary) { vm.go(Tab.Tasks, 2) }
                                Counter("未读消息", if (hasData) unread.size.toString() else "—", Ink) { vm.go(Tab.Inbox, 1) }
                            }
                        }
                    }
                }
                if (waiting.isNotEmpty()) {
                    item { Section("需要你处理", "全部任务") { vm.go(Tab.Tasks) } }
                    items(waiting.take(5)) { (b, task) -> Panel { TaskEntry(vm, b, task) } }
                }
                if (unread.isNotEmpty()) {
                    item { Section("新消息", "全部消息") { vm.go(Tab.Inbox) } }
                    items(unread.take(3)) { (b, message) -> Panel { MessageEntry(vm, b, message) } }
                }
                if (waiting.isEmpty() && unread.isEmpty() && boards.all { it.available && it.data?.warnings.isNullOrEmpty() }) {
                    item { Panel { Entry(Icons.Outlined.DoneAll, "暂时没有待办", "任务有新进展时会在这里显示") { vm.go(Tab.Tasks) } } }
                }
                boards.forEach { board ->
                    val metrics = board.data?.metrics.orEmpty()
                    if (metrics.isNotEmpty()) item {
                        Section(board.peer.name)
                        Panel {
                            metrics.forEach { m ->
                                Row(Modifier.padding(horizontal = 16.dp, vertical = 13.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text(m.label, fontSize = 14.sp)
                                        if (m.hint.isNotBlank()) Info(m.hint)
                                    }
                                    Text(m.value, fontWeight = FontWeight.Bold, fontSize = 19.sp)
                                }
                            }
                        }
                    }
                }
                item { Section("已连接工作台", "管理") { vm.go(Tab.Profile) } }
                items(boards) { board -> PeerCard(vm, board, true) }
            } else if (page == Tab.Profile) {
                item {
                    Panel {
                        Row(Modifier.padding(18.dp), verticalAlignment = Alignment.CenterVertically) {
                            Image(painterResource(R.drawable.ivy_brand), null, Modifier.size(48.dp))
                            Spacer(Modifier.width(14.dp))
                            Column(Modifier.weight(1f)) {
                                Text("IvyeaOps", fontWeight = FontWeight.Bold, fontSize = 20.sp)
                                Info("Android · " + BuildConfig.VERSION_NAME)
                            }
                            TextButton({ vm.updates.check(manual = true) },
                                enabled = vm.updates.ready && !vm.updates.checking) {
                                Text(if (vm.updates.checking) "检查中…" else "检查更新")
                            }
                        }
                        UpdateControls(vm.updates)
                        HorizontalDivider()
                        Notifications(vm)
                        FollowControls(vm)
                    }
                }
                item { Section("已连接工作台") }
                items(vm.boards) { b -> PeerCard(vm, b, false) }
                item {
                    Action("添加工作台", Icons.Outlined.Add) { vm.push(Route(Page.Pair)) }
                    Spacer(Modifier.height(12.dp))
                    Info("设备凭据和草稿加密存放在本机。离线可查看最近一天缓存的概况，审批和派单必须在线。")
                }
            } else {
                if (page == Tab.Chat) item {
                    vm.sending?.let { pending ->
                        Panel { Entry(Icons.Outlined.PendingActions, "正在等待回复", pending.title.ifBlank { "新对话" }) {
                            vm.push(pending)
                        } }
                        Spacer(Modifier.height(8.dp))
                    }
                    Action("新对话", Icons.Outlined.Edit, writable.isNotEmpty()) {
                        if (writable.size == 1) vm.push(Route(Page.Chat, writable.first().peer.key)) else choosing = true
                    }
                    if (writable.isEmpty()) Info("请连接有对话权限的在线工作台")
                }
                item {
                    OutlinedTextField(query, { vm.query = it }, modifier = Modifier.fillMaxWidth(),
                        placeholder = { Text("搜索" + page.title) }, shape = RoundedCornerShape(16.dp),
                        singleLine = true, leadingIcon = { Icon(Icons.Outlined.Search, null) },
                        colors = OutlinedTextFieldDefaults.colors(unfocusedContainerColor = Color.White,
                            focusedContainerColor = Color.White, unfocusedBorderColor = Rule))
                }
                if (page == Tab.Tasks) {
                    item { Filter(listOf("全部", "待处理", "进行中", "失败", "已完成"), state) { vm.filter = it } }
                    if (filteredTasks.isEmpty()) item { Info(if (vm.waitingForAll) "正在读取…" else "暂无符合条件的任务") }
                    items(filteredTasks) { (b, task) -> Panel { TaskEntry(vm, b, task) } }
                } else if (page == Tab.Inbox) {
                    item { Filter(listOf("全部", "未读"), state) { vm.filter = it } }
                    if (filteredMessages.isEmpty()) item { Info(if (vm.waitingForAll) "正在读取…" else "暂无符合条件的消息") }
                    items(filteredMessages) { (b, msg) -> Panel { MessageEntry(vm, b, msg) } }
                } else {
                    if (filteredThreads.isEmpty()) item { Info(if (vm.waitingForAll) "正在读取…" else "暂无符合条件的对话") }
                    items(filteredThreads) { (b, thread) ->
                        Panel { Entry(Icons.Outlined.ChatBubbleOutline, thread.title, thread.summary, b.peer.name + "   " + thread.time.stamp()) {
                            vm.push(Route(Page.Chat, b.peer.key, thread.id, thread.title))
                        } }
                    }
                }
            }
        }
    }
}

@Composable
private fun RowScope.Counter(label: String, count: String, tone: Color, onClick: () -> Unit) {
    Column(Modifier.weight(1f).clickable(onClick = onClick)) {
        Text(count, fontWeight = FontWeight.Bold, fontSize = 30.sp, color = tone)
        Info(label)
    }
}

@Composable
private fun PeerCard(vm: Workspace, b: Board, nodes: Boolean) {
    Panel {
        Entry(if (b.peer.server) Icons.Outlined.CloudQueue else Icons.Outlined.Computer, b.peer.name,
            if (b.peer.server) "服务器 · " + b.peer.serverUser else if (b.peer.write) "允许操作" else "仅查看",
            if (nodes) "" else Sync.route(b.peer),
            if (b.available) "在线" else if (b.revoked) "需授权" else if (b.failure == null || vm.refreshing(b.peer.key)) "连接中" else "不可用",
            if (b.available) Primary else Muted) { vm.push(Route(Page.Device, b.peer.key)) }
        if (nodes && !b.peer.server) b.data?.nodes?.forEach { n ->
            HorizontalDivider(Modifier.padding(start = 15.dp))
            Entry(Icons.Outlined.DesktopWindows, n.name, n.detail, badge = when {
                !b.available || !n.online -> "离线"
                n.locked -> "锁屏"
                else -> "在线"
            }, tone = if (n.online && b.available) Primary else Muted) { vm.push(Route(Page.Dispatch, b.peer.key, n.id)) }
        }
    }
}

@Composable
private fun Notifications(vm: Workspace) {
    val context = LocalContext.current
    var allowed by remember { mutableStateOf(Sync.allowed(context)) }
    LifecycleResumeEffect(Unit) { allowed = Sync.allowed(context); onPauseOrDispose {} }
    val grant = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        allowed = Sync.allowed(context)
        if (it && allowed) vm.notify(true) else vm.notice = "如需提醒，请在系统设置中开启通知"
    }
    Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("任务与消息提醒", fontWeight = FontWeight.SemiBold)
            Info("后台约每 15 分钟请求检查，可能因省电而延迟。重要审批请主动刷新。")
            if (!allowed) TextButton({ context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)) }) { Text("系统通知设置") }
        }
        Switch(vm.notices && allowed, {
            if (!it || allowed) vm.notify(it)
            else if (Build.VERSION.SDK_INT >= 33) grant.launch(Manifest.permission.POST_NOTIFICATIONS)
            else vm.notice = "请先开启系统通知"
        })
    }
}
