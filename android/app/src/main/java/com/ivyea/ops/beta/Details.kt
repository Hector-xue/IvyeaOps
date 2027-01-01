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

import kotlinx.coroutines.delay

@Composable
internal fun Details(vm: Workspace, route: Route) {
    val b = vm.board
    if (route.page == Page.Pair) { Pairing(vm); return }
    if (route.page == Page.Chat && b != null) { Chat(vm, b); return }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (route.page == Page.Server) { ServerForm(vm,route); return@Column }
        if (vm.saving) Info("等待工作台确认，请勿重复提交", Primary)
        if (b == null) { Info("此工作台已经移除"); return@Column }
        if (!b.available) Info(b.failure ?: "正在检查连接", Amber)
        vm.problem?.let { Info(it, Danger) }
        when (route.page) {
            Page.Device -> if (b.peer.server) ServerSettings(vm, b) else Device(vm, b)
            Page.Task -> {
                val current = vm.task
                if (current != null) TaskDetail(vm, b, current)
                else if (!vm.loading && !b.revoked) Action("重新读取任务", Icons.Outlined.Refresh, !vm.saving) { vm.reload() }
            }
            Page.Message -> MessageDetail(vm, b, route)
            Page.Dispatch -> Dispatch(vm, b, route)
            else -> Unit
        }
    }
}

@Composable
private fun Device(vm: Workspace, b: Board) {
    val peer = b.peer
    var name by remember(peer) { mutableStateOf(peer.name) }
    var endpoint by remember(peer) { mutableStateOf(peer.url) }
    Panel {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Chip(if (peer.write) "可操作真实任务" else "只读授权", if (peer.write) Amber else Primary)
            Info("当前连接 · " + Sync.route(peer))
            if (peer.routes.isNotEmpty()) Info("可尝试的专网地址 · " + peer.routes.joinToString("、"))
            Info("如原地址不可达，会尝试配对时保存的备用地址和局域网发现。修改地址后，仍须匹配原电脑的证书。")
            SelectionContainer { Info(peer.pin) }
        }
    }
    OutlinedTextField(name, { name = it.take(48) }, Modifier.fillMaxWidth(), label = { Text("电脑备注") }, singleLine = true)
    OutlinedTextField(endpoint, { endpoint = it.take(512) }, Modifier.fillMaxWidth(), label = { Text("HTTPS 地址及端口") }, singleLine = true)
    Action("保存设置", Icons.Outlined.Check, !vm.saving && name.isNotBlank() && endpoint.isNotBlank()) {
        vm.edit(peer, name, endpoint)
    }
    OutlinedButton({ vm.refresh() }, Modifier.fillMaxWidth(), enabled = !vm.saving && !vm.refreshing(peer.key)) { Text("重新检查连接") }
    b.data?.nodes?.let { nodes ->
        if (nodes.isNotEmpty()) Section("执行电脑")
        nodes.forEach { n ->
            Panel { Entry(Icons.Outlined.DesktopWindows, n.name, n.detail) { vm.push(Route(Page.Dispatch, peer.key, n.id)) } }
        }
    }
    HorizontalDivider()
    TextButton({
        vm.confirm = Confirm("断开这台电脑？", "撤销此手机在「" + peer.name + "」的授权，并清除本机草稿和概况。", "断开连接", true) {
            vm.remove(peer, false)
        }
    }, enabled = !vm.saving) { Text("断开连接并撤销授权", color = Danger) }
    if (!b.available) TextButton({
        vm.confirm = Confirm("仅从手机移除？", "当前无法确认电脑已撤销授权。请稍后到电脑上手动撤销。", "移除本机记录", true) {
            vm.remove(peer, true)
        }
    }, enabled = !vm.saving) { Text("仅移除本机记录", color = Danger) }
}

@Composable
private fun TaskDetail(vm: Workspace, b: Board, task: Task) {
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(task) { while (true) { now = System.currentTimeMillis(); delay(1000) } }
    Panel {
        Column(Modifier.padding(17.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Chip(task.state, when (task.status) { "waiting" -> Amber; "failed" -> Danger; else -> Primary })
            Text(task.title, fontWeight = FontWeight.Bold, fontSize = 21.sp, lineHeight = 29.sp)
            Info(listOf(task.source, task.time.stamp()).filter(String::isNotBlank).joinToString(" · "))
            if (task.summary.isNotBlank()) Text(task.summary, lineHeight = 23.sp)
            if (task.detail.isNotBlank() && task.detail != task.summary) {
                HorizontalDivider()
                SelectionContainer { Text(task.detail, lineHeight = 23.sp) }
            }
            Info("编号 · " + task.id)
        }
    }
    if (b.peer.server && task.status == "waiting") Info("请在原工作台核对并处理审批", Amber)
    else if (task.status == "waiting" && task.approvals.isEmpty()) Info("当前没有可处理的审批。请刷新任务，或在电脑查看详情。", Amber)
    task.approvals.forEach { approval ->
        val valid = approval.valid(now) && now < vm.approvedUntil
        val enabled = valid && b.available && b.peer.write && !vm.saving && !vm.loading
        Panel {
            Column(Modifier.padding(17.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Chip("待确认", Amber)
                Text(approval.title, fontWeight = FontWeight.Bold, fontSize = 17.sp)
                SelectionContainer { Text(approval.detail.ifBlank { "没有补充说明" }) }
                if (approval.expires.isNotBlank()) Info("截止时间 · " + approval.expires.stamp(), Amber)
                if (!b.peer.server && !approval.canApprove) Info("当前无法安全确认，请先在电脑核对。", Amber)
                if (b.peer.server) Info("服务器直连仅展示审批内容")
                else if (!b.peer.write) Info("当前授权仅供查看")
                else if (!valid) TextButton({ vm.reload() }, enabled = !vm.saving && !vm.loading) { Text("请刷新审批状态") }
                else {
                    val request: (Boolean) -> Unit = { agree ->
                        val label = if (agree) "批准" else "拒绝"
                        vm.confirm = Confirm("确认" + label + "这一步？",
                            b.peer.name + " · " + task.title + "\n\n" + approval.title + "\n" +
                                approval.detail + "\n\n此决定将发送到电脑，可能影响真实业务。", label, true) { vm.decide(approval, agree) }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        OutlinedButton({ request(false) }, Modifier.weight(1f), enabled = enabled) { Text("拒绝", color = Danger) }
                        Button({ request(true) }, Modifier.weight(1f), enabled = enabled && approval.canApprove) { Text("批准") }
                    }
                }
            }
        }
    }
}
@Composable
private fun MessageDetail(vm: Workspace, b: Board, route: Route) {
    val m = b.data?.messages?.firstOrNull { it.id == route.id }
    if (m == null) { Info("消息已更新，请返回收件箱核对"); return }
    Panel {
        Column(Modifier.padding(18.dp)) {
            Text(m.title, fontWeight = FontWeight.Bold, fontSize = 21.sp)
            Info(m.time.stamp())
            Spacer(Modifier.height(8.dp))
            SelectionContainer { Text(m.text, lineHeight = 24.sp) }
        }
    }
    if (m.taskId.isNotBlank()) Action("查看相关任务", Icons.Outlined.TaskAlt, b.available) {
        vm.push(Route(Page.Task, b.peer.key, m.taskId))
    }
    if (m.sticky) Info("此消息需处理对应事项后更新")
    else if (!m.read && b.peer.canMark) OutlinedButton({ vm.mark(m) }, Modifier.fillMaxWidth(),
        enabled = b.available && !vm.saving) { Text("标为已读") }
}

@Composable
private fun Chat(vm: Workspace, b: Board) {
    val list = rememberLazyListState()
    LaunchedEffect(vm.lines.size) { if (vm.lines.isNotEmpty()) list.scrollToItem(vm.lines.lastIndex) }
    Column(Modifier.fillMaxSize().padding(horizontal = 16.dp, vertical = 10.dp)) {
        if (!b.available) Info(b.failure ?: "正在检查连接", Amber)
        if (!b.peer.write) Info("当前授权仅供查看")
        vm.problem?.let {
            Info(it, Danger)
            if (vm.route?.id.isNullOrBlank()) TextButton({ vm.clearSendWarning() }) { Text("已核对会话，继续编辑") }
        }
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = list, verticalArrangement = Arrangement.spacedBy(12.dp),
            contentPadding = PaddingValues(vertical = 12.dp)) {
            if (vm.lines.isEmpty() && !vm.loading) item {
                Panel { Column(Modifier.padding(18.dp)) {
                    Text("从一个问题开始", fontSize = 19.sp, fontWeight = FontWeight.Bold)
                    Info("让智能体梳理数据、分析变化，或规划接下来的工作。对话默认用于分析和规划。")
                } }
            }
            items(vm.lines) { line ->
                val me = line.role == "user"
                Column(Modifier.fillMaxWidth(), horizontalAlignment = if (me) Alignment.End else Alignment.Start) {
                    Info((if (me) "你" else if (line.role == "assistant") "智能体" else "系统") + "   " + line.time.stamp())
                    Surface(Modifier.fillMaxWidth(.93f), shape = RoundedCornerShape(17.dp), color = if (me) Mint else Color.White) {
                        SelectionContainer { Text(line.text, Modifier.padding(14.dp), lineHeight = 24.sp) }
                    }
                }
            }
        }
        if (vm.awaitingChat) Info("正在等待智能体回复，可返回处理其他工作。", Primary)
        else if (vm.sending != null) Info("另一个对话正在等待回复，暂时不能再次发送。")
        if (b.peer.write) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(vm.draft, vm::updateDraft, Modifier.weight(1f), enabled = !vm.loading && !vm.saving && !vm.awaitingChat,
                placeholder = { Text("输入消息…") }, maxLines = 5, shape = RoundedCornerShape(17.dp))
            FilledIconButton({ vm.send() }, Modifier.size(48.dp), enabled = vm.draft.isNotBlank() && b.available &&
                vm.sending == null && !vm.saving && !vm.loading && vm.problem == null) { Icon(Icons.Outlined.Send, "发送") }
        }
    }
}

@Composable
private fun Dispatch(vm: Workspace, b: Board, route: Route) {
    val n = b.data?.nodes?.firstOrNull { it.id == route.id }
    if (n == null) { Info("电脑已经移除"); return }
    if (b.peer.server) { Info("请在原工作台派单"); return }
    var selected by remember(n.id) { mutableStateOf(n.apps.firstOrNull().orEmpty()) }
    var goal by remember(n.id) { mutableStateOf("") }
    var live by remember(n.id) { mutableStateOf(false) }
    val enabled = b.available && b.peer.write && !vm.saving && vm.problem == null
    fun submit(type: String, action: String) {
        val context = listOf(b.peer.name, n.name, n.id, if (type == "desk.ping") "" else appNames[selected].orEmpty())
            .filter(String::isNotBlank).joinToString(" · ")
        vm.confirm = Confirm("确认" + action + "？", context + if (type == "desk.goal") "\n\n" + goal +
            if (live) "\n\n允许电脑在后台执行实际操作，可能影响真实业务。" else "\n\n仅演练，检查可行性。" else "",
            action, type == "desk.goal" && live) { vm.dispatch(n, type, selected, goal, live) }
    }
    Text(n.name, fontWeight = FontWeight.Bold, fontSize = 22.sp)
    Info(n.detail.ifBlank { n.id })
    if (!n.online) Info("电脑离线，请检查节点状态", Amber)
    else if (n.locked) Info("电脑已锁屏，只允许测试连接", Amber)
    if (!b.peer.write) Info("当前授权仅供查看")
    if ("desk.ping" in n.types) OutlinedButton({ submit("desk.ping", "测试连接") }, Modifier.fillMaxWidth(),
        enabled = enabled && n.supports("desk.ping")) { Text("测试连接") }
    if (n.apps.isEmpty()) { Info("当前节点没有可操作的应用"); return }
    Section("目标应用")
    n.apps.forEach { app ->
        Row(Modifier.fillMaxWidth().clickable { selected = app }, verticalAlignment = Alignment.CenterVertically) {
            RadioButton(selected == app, { selected = app })
            Text(appNames[app] ?: app)
        }
    }
    if ("desk.inspect" in n.types) OutlinedButton({ submit("desk.inspect", "查看窗口") }, Modifier.fillMaxWidth(),
        enabled = enabled && n.supports("desk.inspect") && selected in n.apps) { Text("查看窗口") }
    if ("desk.goal" in n.types) {
        OutlinedTextField(goal, { goal = it.take(1500) }, Modifier.fillMaxWidth(), label = { Text("工作目标") },
            minLines = 3, maxLines = 7)
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("实际执行", fontWeight = FontWeight.SemiBold)
                Info(if (live) "电脑可能更改实际业务数据" else "当前只做演练", if (live) Danger else Muted)
            }
            Switch(live, { live = it }, enabled = enabled && n.supports("desk.goal"))
        }
        val action = if (live) "提交执行" else "提交演练"
        Action(action, Icons.Outlined.Send, enabled && n.supports("desk.goal") && selected in n.apps && goal.isNotBlank()) {
            submit("desk.goal", action)
        }
    }
}
