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

import android.content.Intent
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.ui.platform.LocalConfiguration
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive

class MainActivity : ComponentActivity() {
    private val workspace by viewModels<Workspace>()
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!BuildConfig.DEBUG) window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        enableEdgeToEdge(androidx.activity.SystemBarStyle.light(0, 0))
        if (savedInstanceState == null) handleAlert(intent)
        setContent {
            val scanner = workspace.scanning
            DisposableEffect(scanner) {
                val bars = androidx.core.view.WindowCompat.getInsetsController(window, window.decorView)
                bars.isAppearanceLightStatusBars = !scanner
                bars.isAppearanceLightNavigationBars = !scanner
                onDispose { }
            }
            App(workspace)
        }
    }
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleAlert(intent)
    }
    private fun handleAlert(intent: Intent) {
        if (intent.action != Sync.ACTION_UPDATES) return
        val target = intent.data?.takeIf { it.scheme == "ivyea-update" }?.schemeSpecificPart
        workspace.openAlert(target)
    }
}

internal val Ink = Color(0xff1b2b29)
internal val Muted = Color(0xff61716d)
internal val Rule = Color(0xffe2e8e6)
internal val Primary = Color(0xff076a55)
internal val Mint = Color(0xffe0f4eb)
internal val CanvasBg = Color(0xfff6f8f7)
internal val Amber = Color(0xff9a5400)
internal val Danger = Color(0xffad3841)

@Composable
private fun App(vm: Workspace) {
    MaterialTheme(colorScheme = lightColorScheme(primary = Primary, onPrimary = Color.White,
        secondary = Primary, surface = Color.White, surfaceContainer = Color.White,
        surfaceContainerLow = Color.White, surfaceVariant = CanvasBg, onSurfaceVariant = Muted,
        surfaceTint = Color.Transparent, background = CanvasBg, onBackground = Ink,
        onSurface = Ink, secondaryContainer = Mint, onSecondaryContainer = Primary,
        outline = Color(0xffa6b4af), outlineVariant = Rule, error = Danger)) {
        val owner = LocalLifecycleOwner.current
        val snack = remember { SnackbarHostState() }
        LaunchedEffect(owner) {
            owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
                vm.refresh()
                vm.updates.check()
                if (vm.route?.page == Page.Task) vm.reload()
                while (isActive) {
                    delay(30_000)
                    vm.refresh()
                    vm.updates.check()
                }
            }
        }
        LaunchedEffect(vm.notice) {
            vm.notice?.let {
                snack.showSnackbar(it)
                vm.notice = null
            }
        }
        BackHandler(enabled = vm.route != null) { vm.back() }
        val wide = LocalConfiguration.current.screenWidthDp >= 640
        val root = vm.route == null && !vm.booting
        Scaffold(
            containerColor = if (vm.scanning) Night else CanvasBg,
            snackbarHost = { SnackbarHost(snack) },
            contentWindowInsets = WindowInsets.safeDrawing,
            bottomBar = { if (root && !wide) Navigation(vm, false) }
        ) { padding ->
            Row(Modifier.padding(padding).fillMaxSize()) {
                if (root && wide) Navigation(vm, true)
                Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.TopCenter) {
                    Column(Modifier.widthIn(max = 760.dp).fillMaxSize().imePadding()) {
                        if (!vm.scanning) {
                            Header(vm)
                            if (root && vm.tab == Tab.Home) UpdateBanner(vm.updates)
                            Box(Modifier.fillMaxWidth().height(2.dp)) {
                                if (vm.saving || vm.loading || vm.refreshing)
                                    LinearProgressIndicator(Modifier.fillMaxWidth())
                            }
                        }
                        val route = vm.route
                        when {
                            vm.booting -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
                            route != null -> key(route.page, route.key) { Details(vm, route) }
                            vm.boards.isEmpty() && vm.tab != Tab.Profile -> Welcome(vm)
                            else -> key(vm.tab, vm.scope) { OverviewPage(vm) }
                        }
                    }
                }
            }
        }
        if (root && vm.confirm == null) UpdateDialog(vm.updates)
        vm.confirm?.let { c ->
            AlertDialog(onDismissRequest = { vm.confirm = null }, title = { Text(c.title) },
                text = { Text(c.body, Modifier.verticalScroll(rememberScrollState()), color = Ink) },
                confirmButton = { TextButton(onClick = { vm.confirm = null; c.accept() }) {
                    Text(c.action, color = if (c.risk) Danger else Primary)
                } },
                dismissButton = { TextButton(onClick = { vm.confirm = null }) { Text("返回", color = Muted) } })
        }
    }
}

@Composable
private fun Navigation(vm: Workspace, wide: Boolean) {
    val icons = listOf(Icons.Outlined.Home, Icons.Outlined.Forum, Icons.Outlined.TaskAlt,
        Icons.Outlined.Inbox, Icons.Outlined.PersonOutline)
    val item: @Composable (Tab) -> Unit = { tab ->
        val badge = when (tab) {
            Tab.Tasks -> vm.visible.sumOf { it.data?.tasks?.count { t -> t.status == "waiting" } ?: 0 }
            Tab.Inbox -> vm.visible.sumOf { it.data?.messages?.count { m -> !m.read } ?: 0 }
            else -> 0
        }
        val icon: @Composable () -> Unit = {
            BadgedBox(badge = { if (badge > 0) Badge { Text(if (badge > 99) "99+" else "$badge") } }) {
                Icon(icons[tab.ordinal], null, Modifier.size(23.dp))
            }
        }
        val label: @Composable () -> Unit = { Text(tab.title, maxLines = 1, fontSize = 12.sp) }
        if (wide) NavigationRailItem(vm.tab == tab, { vm.go(tab) }, icon = icon, label = label,
            modifier = Modifier.heightIn(min = 54.dp))
        else Box(Modifier) {
            Column(Modifier.clip(RoundedCornerShape(12.dp)).clickable { vm.go(tab) }
                .padding(horizontal = 14.dp, vertical = 6.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                CompositionLocalProvider(LocalContentColor provides if (vm.tab == tab) Primary else Muted) {
                    icon(); Spacer(Modifier.height(3.dp)); label()
                }
            }
        }
    }
    if (wide) NavigationRail(windowInsets = WindowInsets(0)) {
        Column(Modifier.verticalScroll(rememberScrollState())) { Tab.entries.forEach { item(it) } }
    } else Surface {
        Column(Modifier.navigationBarsPadding()) {
            HorizontalDivider()
            Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                Tab.entries.forEach { item(it) }
            }
        }
    }
}

@Composable
private fun Header(vm: Workspace) {
    val r = vm.route
    val title = when (r?.page) {
        Page.Pair -> "连接工作台"
        Page.Server -> if (vm.board?.peer?.server == true) "重新登录" else "登录服务器"
        Page.Chat -> r.title.ifBlank { "新对话" }
        Page.Task -> "任务详情"
        Page.Message -> "消息详情"
        Page.Device -> if (vm.board?.peer?.server == true) "服务器设置" else "电脑设置"
        Page.Dispatch -> "操作电脑"
        null -> if (vm.tab == Tab.Home) "IvyeaOps" else vm.tab.title
    }
    Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).padding(start = if (r != null) 4.dp else 18.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        if (r != null) IconButton(onClick = { vm.back() }) { Icon(Icons.Outlined.ChevronLeft, "返回", Modifier.size(28.dp)) }
        else if (vm.tab == Tab.Home) {
            Image(painterResource(R.drawable.ivy_brand), null, Modifier.size(30.dp))
            Spacer(Modifier.width(9.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(title, fontWeight = FontWeight.Bold, fontSize = if (r == null) 22.sp else 18.sp,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (r != null) vm.board?.let { Text(it.peer.name, fontSize = 12.sp, color = Muted,
                maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
        if (r == null) {
            if (vm.boards.isNotEmpty()) IconButton({ vm.refresh() }, enabled = !vm.waitingForAll) {
                Icon(Icons.Outlined.Refresh, "刷新", tint = Muted)
            }
            if (vm.tab == Tab.Home || vm.tab == Tab.Profile) IconButton({ vm.push(Route(Page.Pair)) }) {
                Icon(Icons.Outlined.QrCodeScanner, "连接工作台", tint = Primary)
            }
        } else if (r.page in listOf(Page.Task, Page.Chat) && r.id.isNotBlank())
            IconButton({ vm.reload() }, enabled = !vm.loading && !vm.saving && !vm.awaitingChat) { Icon(Icons.Outlined.Refresh, "刷新详情") }
    }
}

@Composable
internal fun Panel(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(modifier.fillMaxWidth(), shape = RoundedCornerShape(19.dp), color = Color.White,
        border = BorderStroke(1.dp, Rule)) { Column(content = content) }
}

@Composable
internal fun Section(title: String, action: String? = null, onClick: () -> Unit = {}) {
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp).padding(start = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
        if (action != null) TextButton(onClick = onClick) { Text(action) }
    }
}
@Composable
internal fun Info(text: String, tone: Color = Muted) {
    Text(text, fontSize = 13.sp, lineHeight = 20.sp, color = tone, modifier = Modifier.padding(vertical = 4.dp))
}
@Composable
internal fun Chip(text: String, tone: Color = Primary) {
    Text(text, color = tone, fontSize = 11.sp, lineHeight = 16.sp, fontWeight = FontWeight.Medium,
        modifier = Modifier.background(tone.copy(alpha = 0.08f), RoundedCornerShape(7.dp)).padding(horizontal = 8.dp, vertical = 3.dp))
}
@Composable
internal fun Action(label: String, icon: ImageVector, enabled: Boolean = true, onClick: () -> Unit) {
    Button(onClick, Modifier.fillMaxWidth().heightIn(min = 50.dp), enabled = enabled, shape = RoundedCornerShape(14.dp)) {
        Icon(icon, null, Modifier.size(19.dp)); Spacer(Modifier.width(8.dp)); Text(label, fontSize = 15.sp)
    }
}
@Composable
internal fun Entry(icon: ImageVector, title: String, summary: String = "", meta: String = "",
                   badge: String = "", tone: Color = Primary, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(15.dp),
        verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Box(Modifier.size(38.dp).background(tone.copy(alpha = 0.085f), RoundedCornerShape(12.dp)),
            contentAlignment = Alignment.Center) { Icon(icon, null, Modifier.size(20.dp), tint = tone) }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(title, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (summary.isNotBlank()) Text(summary, fontSize = 13.sp, lineHeight = 19.sp, color = Muted,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (meta.isNotBlank()) Text(meta, fontSize = 12.sp, color = Muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (badge.isNotEmpty()) Chip(badge, tone)
        else Icon(Icons.Outlined.ChevronRight, null, Modifier.size(18.dp), tint = Muted)
    }
}
