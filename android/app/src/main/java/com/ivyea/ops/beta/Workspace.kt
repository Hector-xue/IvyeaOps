package com.ivyea.ops.beta

import android.app.Application
import android.os.Build
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.*
import org.json.JSONObject

internal enum class Tab(val title: String) { Home("首页"), Chat("对话"), Tasks("任务"), Inbox("消息"), Profile("我的") }
internal enum class Page { Task, Chat, Message, Device, Pair, Server, Dispatch }
internal data class Route(val page: Page, val key: String = "", val id: String = "", val title: String = "")
internal data class Confirm(val title: String, val body: String, val action: String,
                            val risk: Boolean = false, val accept: () -> Unit)

internal class Workspace(application: Application) : AndroidViewModel(application) {
    private val app = application
    private val store = Safe(app)
    val updates = AndroidUpdates(application, viewModelScope)
    var boards by mutableStateOf<List<Board>>(emptyList())
        private set
    var scope by mutableStateOf<String?>(null)
    val visible get() = boards.filter { scope == null || scope == it.peer.key }
    var booting by mutableStateOf(true)
        private set
    private val polls = PeerPolls(mutableStateMapOf())
    private var removing: String? = null
    var scanning by mutableStateOf(false)
    val refreshing get() = polls.any()
    val waitingForAll get() = visible.let { shown -> shown.isNotEmpty() && shown.all { polls.busy(it.peer.key) } }
    fun refreshing(key: String) = polls.busy(key)
    var saving by mutableStateOf(false)
        private set
    var loading by mutableStateOf(false)
        private set
    var sending by mutableStateOf<Route?>(null)
        private set
    val awaitingChat get() = sending != null && route?.page == Page.Chat &&
        route?.key == sending?.key && route?.id == sending?.id
    var filter by mutableStateOf(0)
    var query by mutableStateOf("")
    var notices by mutableStateOf(store.notices())
        private set
    var tab by mutableStateOf(Tab.Home)
        private set
    var route by mutableStateOf<Route?>(null)
        private set
    var notice by mutableStateOf<String?>(null)
    var confirm by mutableStateOf<Confirm?>(null)
    var preview by mutableStateOf<PairCode?>(null)
    var task by mutableStateOf<Task?>(null)
        private set
    var lines by mutableStateOf<List<Line>>(emptyList())
        private set
    var draft by mutableStateOf("")
        private set
    var problem by mutableStateOf<String?>(null)
        private set
    var approvedUntil by mutableStateOf(0L)
        private set
    private var detailJob: Job? = null
    private val drafts = mutableMapOf<Pair<String, String>, Job>()
    private var pendingAlert: String? = null
    private var navigation = emptyList<Route>()
    val board get() = boards.firstOrNull { it.peer.key == route?.key }

    init {
        viewModelScope.launch {
            try {
                boards = withContext(Dispatchers.IO) { store.load().map { store.cached(it) } }
                Sync.schedule(app, notices && boards.isNotEmpty())
            } catch (ex: Exception) { notice = "读取已连接工作台失败，请先解锁手机后重新打开应用。" }
            booting = false
            openPendingAlert()
            refresh()
        }
    }

    fun openAlert(tag: String?) {
        pendingAlert = tag.orEmpty()
        openPendingAlert()
    }
    private fun openPendingAlert() {
        val tag = pendingAlert ?: return
        if (booting || saving) return
        pendingAlert = null
        scope = notificationScope(tag, boards)
        go(Tab.Home)
        if (tag.isNotEmpty() && scope == null) notice = "提醒对应的授权已失效，已显示全部工作台"
        refresh()
    }

    private fun updateBoard(next: Board) {
        val old = boards.firstOrNull { it.peer === next.peer } ?: return
        boards = boards.map { if (it.peer === next.peer) next else it }
        if (next.revoked && scope == next.peer.key) scope = null
        if (route?.key != next.peer.key) return
        if (next.available && route?.page == Page.Task && task?.approvals?.isNotEmpty() == true) {
            val previous = old.data?.tasks?.firstOrNull { it.id == task?.id }
            val latest = next.data?.tasks?.firstOrNull { it.id == task?.id }
            if (previous != null && (latest == null || previous.time != latest.time ||
                previous.status != latest.status || previous.summary != latest.summary)) {
                approvedUntil = 0L
                confirm = null
                task = null
                problem = "工作台的任务状态有变化，请重新读取后再确认"
            }
        }
        if (!next.available) {
            // Never reuse an approval obtained before an outage or an authorization change.
            approvedUntil = 0L
            if (route?.page == Page.Task || route?.page == Page.Dispatch) confirm = null
            if (route?.page == Page.Task || next.revoked) {
                detailJob?.cancel()
                loading = false
                task = null
                problem = "请在连接恢复后刷新详情"
            }
            if (next.revoked) {
                lines = emptyList()
                draft = ""
                problem = null
            }
        }
    }

    fun refresh() {
        if (booting) return
        for (previous in boards) {
            if (previous.peer.key == removing) continue
            polls.start(viewModelScope, previous.peer.key) {
                val next = Sync.update(app, previous)
                updateBoard(next)
            }
        }
    }

    // A write may complete while an older overview is still on the wire. Discard
    // just that outdated read and promptly fetch the authoritative state again.
    private fun refreshAfterWrite(peer: Peer) {
        polls.cancel(peer.key)
        refresh()
    }

    fun notify(value: Boolean) {
        if (value && !Sync.allowed(app)) { notice = "请在系统设置中允许 IvyeaOps 发送通知"; return }
        store.notices(value)
        notices = value
        Sync.schedule(app, value && boards.isNotEmpty())
    }

    fun go(target: Tab, selectedFilter: Int = 0) {
        if (saving) { notice = "正在等待工作台返回结果"; return }
        filter = selectedFilter
        query = ""
        tab = target
        navigation = emptyList()
        show(null)
    }
    fun push(target: Route) {
        if (saving) return
        route?.let { navigation = navigation + it }
        show(target)
    }
    fun back() {
        if (saving) { notice = "操作已发出，请等待工作台确认"; return }
        if (preview != null) { preview = null; return }
        val last = navigation.lastOrNull()
        navigation = navigation.dropLast(1)
        show(last)
    }
    private fun show(target: Route?) {
        detailJob?.cancel()
        scanning = false
        route = target
        preview = null
        problem = null
        task = null
        approvedUntil = 0L
        lines = emptyList()
        draft = ""
        loading = false
        confirm = null
        if (target != null) reload(true)
    }
    fun reload(withDraft: Boolean = false) {
        val target = route ?: return
        val b = board ?: return
        if (target.page !in setOf(Page.Task, Page.Chat) || saving || awaitingChat && !withDraft) return
        detailJob?.cancel()
        loading = true
        problem = null
        approvedUntil = 0L
        if (target.page == Page.Task) {
            task = null
            confirm = null
        }
        detailJob = viewModelScope.launch {
            try {
                if (target.page == Page.Chat && withDraft) {
                    drafts[target.key to target.id]?.join()
                    val saved = withContext(Dispatchers.IO) { store.draft(target.key, target.id) }
                    ensureActive()
                    draft = saved
                }
                if (target.id.isNotEmpty()) {
                    val started = System.currentTimeMillis()
                    val response = Sync.read(app, b.peer, if (target.page == Page.Task) "task" else "thread", json("id" to target.id))
                    ensureActive()
                    require(response.requireText("id") == target.id)
                    if (!b.available) refresh()
                    if (target.page == Page.Task) {
                        task = Task(response)
                        approvedUntil = started + 300_000L
                    } else lines = response.list("items", ::Line)
                }
            } catch (ex: CancellationException) { throw ex }
            catch (ex: Exception) {
                if (ex is ApiError && ex.status == 401) {
                    withContext(Dispatchers.IO) { Sync.invalidate(app, b.peer) }
                    polls.cancel(b.peer.key)
                    updateBoard(Board(b.peer, failure = ex.reason(), revoked = true))
                } else {
                    if (ex is java.io.IOException) refresh()
                    problem = ex.reason()
                }
            } finally { if (isActive) loading = false }
        }
    }

    fun updateDraft(text: String) {
        val target = route ?: return
        if (text.length > 12000 || saving || awaitingChat) return
        draft = text
        val key = target.key to target.id
        val previous = drafts[key]
        drafts[key] = viewModelScope.launch {
            try {
                previous?.cancelAndJoin()
                delay(250)
                withContext(Dispatchers.IO) { store.draft(target.key, target.id, text) }
            } catch (ex: Exception) {
                if (isActive) notice = "草稿保存失败"
            } finally {
                if (drafts[key] == coroutineContext[Job]) drafts.remove(key)
            }
        }
    }

    private fun mutate(uncertain: Boolean = false, action: suspend () -> Unit) {
        if (saving) return
        saving = true
        viewModelScope.launch {
            try { action() }
            catch (ex: CancellationException) { throw ex }
            catch (ex: Exception) {
                val msg = ex.reason() + if (uncertain) "。请先核对实际结果，避免重复提交。" else ""
                notice = msg
                if (uncertain) { approvedUntil = 0L; problem = msg }
            } finally {
                saving = false
                openPendingAlert()
            }
        }
    }

    fun parse(raw: String) {
        if (route?.page != Page.Pair || saving) return
        val value = raw.trim()
        if (value.startsWith("https://",true)) {
            val origin = runCatching { serverOrigin(value, true) }.getOrNull()
            if (origin == null) notice = "请使用工作台「设备中心」的扫码地址，不能包含登录信息或其他页面路径"
            else push(Route(Page.Server, id = origin))
            return
        }
        preview = runCatching { PairCode.parse(value) }.getOrNull()
        if (preview == null) notice = when {
            value.startsWith("http:",true) -> "服务器需要可信 HTTPS 地址，局域网电脑请使用桌面端配对"
            Regex("[A-Z2-9]{12}").matches(value.replace(" ","")) -> "这是提醒配对码。请选择「扫码访问」或登录服务器"
            else -> "无法识别连接信息，请使用网页工作台地址码或桌面配对码"
        }
    }
    fun login(origin: String, account: String, password: String) = mutate {
        val old = boards.firstOrNull { it.peer.server && it.peer.url == origin && it.peer.serverUser == account }
        if (old != null && !old.revoked) throw ApiError("此账号已连接，请在「我的」中查看")
        if (old == null && boards.size >= 12) throw ApiError("最多保存 12 个工作台")
        val newPeer = withContext(Dispatchers.IO) { Server.login(origin,account,password,old?.peer?.name.orEmpty()) }
        try {
            val existing = boards.filter { it.peer.server && it.peer.url == origin && it.peer.serverUser == newPeer.serverUser }
            if (existing.any { !it.revoked }) throw ApiError("此账号已连接，请在「我的」中查看")
            // An expired permission snapshot does not imply that the old cookie is dead.
            for (previous in existing) {
                if (previous.peer.token != newPeer.token) disconnect(previous.peer)
            }
            save(boards - existing.toSet() + Board(newPeer))
        } catch (e: Exception) {
            withContext(NonCancellable + Dispatchers.IO) { runCatching { Server.call(newPeer, "disconnect", JSONObject()) } }
            throw e
        }
        scope = if (boards.size > 1) newPeer.key else null
        tab = Tab.Home
        navigation = emptyList()
        query = ""
        filter = 0
        show(null)
    }
    private suspend fun save(value: List<Board>) {
        withContext(Dispatchers.IO) { store.save(value.map { it.peer }) }
        val current = boards.associateBy { it.peer.key }
        for (old in current.values) {
            val replacement = value.find { it.peer.key == old.peer.key }
            if (replacement?.peer !== old.peer) polls.cancel(old.peer.key)
            if (replacement == null) {
                Sync.reset(old.peer)
                Sync.clearNotice(app, old.peer)
            }
        }
        boards = value.map { desired ->
            current[desired.peer.key]?.copy(peer = desired.peer) ?: desired
        }
        if (boards.none { it.peer.key == scope }) scope = null
        Sync.schedule(app, notices && value.isNotEmpty())
        refresh()
    }
    fun pair(code: PairCode, name: String) = mutate {
        if (boards.size >= 12) throw ApiError("最多保存 12 个工作台，请先移除不用的连接")
        val peer = withContext(Dispatchers.IO) { Wire.pair(code, name.ifBlank { Build.MODEL }) }
        preview = null
        val retained = boards.filterNot { it.peer.key == peer.key }
        val superseded = retained.filter { it.peer.pin == peer.pin && it.peer.site == peer.site }
        try {
            save((retained - superseded.toSet()) + Board(peer))
        } catch (ex: Exception) {
            runCatching { Sync.request(peer, "disconnect") }
            throw ex
        }
        superseded.forEach { old ->
            if (runCatching { Sync.request(old.peer, "disconnect") }.isFailure)
                notice = "请在电脑端检查并撤销旧的手机授权"
        }
        scope = null
        filter = 0
        query = ""
        navigation = emptyList()
        tab = Tab.Home
        show(null)
    }

    fun edit(peer: Peer, name: String, url: String) = mutate {
        val next = runCatching { peer.edit(name, url) }.getOrElse { throw ApiError("请填写有效的 HTTPS 地址和端口") }
        if (next.url != peer.url) {
            require(!peer.server)
            withContext(Dispatchers.IO) { Wire.invoke(next, "state") }
            Sync.reset(peer)
        }
        save(boards.map { if (it.peer.key == peer.key) it.copy(peer = next) else it })
        show(null)
        notice = "已保存工作台设置"
    }
    private suspend fun disconnect(peer: Peer) {
        val succeeded = try { Sync.request(peer, "disconnect").optBoolean("ok") }
            catch (e: ApiError) { if (e.status == 401 || !peer.server && e.status == 410) true else throw e }
        if (!succeeded) throw ApiError(if (peer.server) "未收到退出确认，请重新检查连接" else "未收到撤销确认，请在电脑上检查")
    }

    fun remove(peer: Peer, local: Boolean) = mutate {
        removing = peer.key
        polls.cancel(peer.key)
        try {
            if (!local) disconnect(peer)
            Sync.reset(peer)
            save(boards.filterNot { it.peer.key == peer.key })
        } finally { removing = null }
        navigation = emptyList()
        show(null)
        notice = if (peer.server) {
            if (local) "已清除本机记录" else "已退出服务器"
        } else if (local) "已在手机移除，请在电脑端撤销授权" else "已断开连接"
    }

    fun send() {
        val target = route ?: return
        val peer = board?.takeIf { it.available && it.peer.write }?.peer ?: return
        val input = draft.trim()
        if (input.isBlank() || loading || saving || sending != null || target.page != Page.Chat || problem != null) return
        sending = target
        viewModelScope.launch {
            try {
                drafts[target.key to target.id]?.cancelAndJoin()
                withContext(Dispatchers.IO) { store.draft(target.key, target.id, input) }
                val result = Sync.request(peer, "send", json("id" to target.id.takeIf { it.isNotEmpty() }, "text" to input))
                val id = result.requireText("id")
                if (target.id.isNotEmpty()) require(id == target.id)
                withContext(Dispatchers.IO) { store.draft(target.key, target.id, "") }
                if (awaitingChat) {
                    detailJob?.cancel()
                    loading = false
                    draft = ""
                    problem = null
                    route = target.copy(id = id, title = if (target.id.isEmpty()) input.take(28) else target.title)
                    if (route?.id == target.id && lines.isEmpty()) {
                        sending = null
                        reload()
                    } else {
                        lines = lines + Line(json("role" to "user", "text" to input)) +
                            Line(json("role" to "assistant", "text" to result.string("text").ifBlank { "请刷新会话查看最新回复" }))
                    }
                } else notice = "智能体已回复，请在对话列表中查看"
                refreshAfterWrite(peer)
            } catch (ex: CancellationException) { throw ex }
            catch (ex: Exception) {
                val msg = ex.reason() + "。请先核对会话，避免重复发送。"
                if (awaitingChat) problem = msg else notice = msg
            } finally { sending = null }
        }
    }
    fun clearSendWarning() {
        if (route?.page == Page.Chat && route?.id.isNullOrEmpty() && sending == null) problem = null
    }
    fun decide(approval: Approval, agree: Boolean) {
        val peer = board?.takeIf { it.available && it.peer.write }?.peer ?: return
        if (peer.server) return
        val current = task ?: return
        val now = System.currentTimeMillis()
        if ((agree && !approval.canApprove) || approvedUntil <= now || !approval.valid(now) || approval !in current.approvals) {
            notice = "确认已失效，请刷新任务"; return
        }
        approvedUntil = 0L
        mutate(true) {
            val result = Sync.request(peer, "decide", json("id" to current.id, "approvalId" to approval.id,
                "decision" to if (agree) "approve" else "reject"))
            val feedback = receipt(result, agree)
            task = null
            navigation = emptyList()
            show(null)
            notice = feedback
            refreshAfterWrite(peer)
        }
    }
    fun mark(message: Message) {
        val peer = board?.takeIf { it.available && it.peer.canMark }?.peer ?: return
        if (message.sticky || message.read) return
        mutate {
            require(Sync.request(peer, "read", json("id" to message.id)).optBoolean("ok"))
            show(null)
            notice = "已标为已读"
            refreshAfterWrite(peer)
        }
    }
    fun dispatch(node: Node, type: String, appName: String, goal: String, live: Boolean) {
        val b = board?.takeIf { it.available && it.peer.write } ?: return
        if (b.peer.server) return
        val actual = b.data?.nodes?.firstOrNull { it.id == node.id } ?: return
        if (!actual.supports(type) || (type != "desk.ping" && appName !in actual.apps)) {
            notice = "电脑状态已变，请重新检查"; return
        }
        mutate(true) {
            val body = json("nodeId" to node.id, "type" to type).apply {
                if (type != "desk.ping") put("app", appName)
                if (type == "desk.goal") put("goal", goal.trim()).put("mode", if (live) "background" else "dry")
            }
            val result = Task(Sync.request(b.peer, "dispatch", body))
            saving = false
            navigation = emptyList()
            show(Route(Page.Task, b.peer.key, result.id, result.title))
            refreshAfterWrite(b.peer)
        }
    }
}
