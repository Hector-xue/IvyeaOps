package com.ivyea.ops.mobile;

import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.format.DateUtils;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.HashSet;
import java.util.Set;
import static com.ivyea.ops.mobile.MainActivity.*;
import com.ivyea.ops.mobile.Computers.Device;
import com.ivyea.ops.mobile.ReminderEngine.Action;
import com.ivyea.ops.mobile.ReminderEngine.ViewData;

/** Presentation and user-initiated operations. Secrets never enter view state or intents. */
final class ReminderUi {
    private static final String POST = "android.permission.POST_NOTIFICATIONS";
    private final MainActivity ui;
    private final MessageCenter center;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Set<String> busy = new HashSet<>();
    private final LinearLayout tabs;
    private boolean active;
    private boolean syncing;
    private int navigation;
    boolean messages;

    ReminderUi(MainActivity ui, LinearLayout content) {
        this.ui = ui;
        Alerts.setup(ui);
        center = new MessageCenter(ui, this);
        tabs = ui.row();
        tabs.setBackground(ui.rounded(0xffeeece8, 17));
        int p = ui.dp(3);
        tabs.setPadding(p, p, p, p);
        ui.append(content, tabs, 21);
    }

    void drawTabs() {
        int unread = 0;
        for (Device d : ui.computers.items) {
            ViewData state = ReminderEngine.state(d);
            if (state != null) unread += state.unread.size();
        }
        tabs.removeAllViews();
        ui.expand(tabs, ui.control("电脑", messages ? 0 : WHITE, messages ? MUTED : INK, v -> page(false)));
        String label = unread == 0 ? "消息中心" : "消息中心  " + (unread > 99 ? "99+" : unread);
        ui.expand(tabs, ui.control(label, messages ? WHITE : 0, messages ? ACCENT : MUTED, v -> page(true)));
    }

    boolean isSyncing() { return syncing; }

    void cancelNavigation() { navigation++; }

    void page(boolean inbox) {
        navigation++;
        messages = inbox;
        ui.render();
        ui.scroll.scrollTo(0, 0);
    }

    void draw(LinearLayout cards, TextView summary) {
        center.render(cards, summary);
    }

    void resume() {
        active = true;
        ui.render();
        refresh();
    }

    void pause() {
        active = false;
        navigation++;
        main.removeCallbacksAndMessages(null);
    }

    void refresh() {
        if (!active || syncing) return;
        main.removeCallbacks(tick);
        if (!Alerts.schedule(ui) && ReminderEngine.any(ui)) ui.toast("后台检查未启用，请打开应用查看消息。");
        if (ReminderEngine.any(ui)) {
            syncing = true;
            new ReminderEngine.Batch(ui, () -> {
                syncing = false;
                if (!active) return;
                ui.render();
                main.postDelayed(tick, 30000L);
            });
        }
    }

    private final Runnable tick = this::refresh;

    void badge(LinearLayout panel, Device d) {
        ViewData state = ReminderEngine.state(d);
        String text;
        int fg = ACCENT, bg = 0xfffdf0eb;
        if (busy.contains(d.id)) text = "正在同步…";
        else if (state != null) {
            if (!state.problem.isEmpty()) text = "未能同步  ·  查看详情";
            else if (state.expiresAt - ReminderEngine.now() < 3600)
                text = "授权将在 1 小时内到期  ·  查看";
            else {
                text = state.muted ? "已静音" : "提醒已连接";
                text += state.unread.isEmpty() ? "  ·  设置" : "  ·  " + state.unread.size() + " 条未读";
                fg = state.muted ? MUTED : 0xff196446;
                bg = state.muted ? CREAM : 0xffedf6f0;
            }
        } else if (ReminderEngine.connected(ui, d)) {
            text = syncing ? "正在同步…" : "检查提醒授权";
        } else {
            text = new AlertVault(ui, d).needsPairing() ? "授权已失效  ·  重新连接" : "连接任务提醒";
        }
        TextView button = ui.control(text, bg, fg, v -> configure(d));
        button.setTextSize(13);
        ui.append(panel, button, 10);
    }

    boolean canRemove(Device d) {
        if (busy.contains(d.id)) { ui.toast("正在同步，请稍后重试。"); return false; }
        if (!ReminderEngine.connected(ui, d)) return true;
        ui.present(new AlertDialog.Builder(ui).setTitle("请先断开任务提醒")
                .setMessage("先解除「" + d.name + "」的提醒授权，再修改地址或移除电脑。")
                .setPositiveButton("管理提醒", (dlg, i) -> configure(d))
                .setNegativeButton("取消", null).create());
        return false;
    }

    void configure(Device d) {
        if (busy.contains(d.id)) { ui.toast("正在同步，请稍后重试。"); return; }
        if (!ReminderEngine.connected(ui, d)) { pair(d); return; }
        ViewData state = ReminderEngine.state(d);
        String source = d.name;
        LinearLayout box = ui.column();
        int p = ui.dp(20);
        box.setPadding(p, p, p, 0);
        String status = "暂时无法读取授权，请刷新检查。";
        if (state != null) {
            String updated = state.updated > 0 ? "最近同步 " + DateUtils.getRelativeTimeSpanString(
                    state.updated * 1000, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS) : "尚未同步";
            String expiry = DateUtils.formatDateTime(ui, state.expiresAt * 1000,
                    DateUtils.FORMAT_SHOW_DATE | DateUtils.FORMAT_SHOW_TIME);
            status = updated + "\n授权至 " + expiry;
            if (!state.problem.isEmpty()) status += "\n" + state.problem;
        }
        ui.append(box, ui.label(d.endpoint.origin, 13, INK, true), 0);
        ui.append(box, ui.label(status, 14, MUTED, false), 10);
        if (!Alerts.enabled(ui)) ui.append(box, ui.control("开启系统通知", CREAM, ACCENT,
                v -> { ui.dismissPanel(); permission(); }), 8);
        ui.append(box, ui.control("查看这台电脑的消息", INK, WHITE, v -> {
            ui.dismissPanel();
            center.only(d);
            page(true);
        }), 16);
        if (state != null) {
            ui.append(box, ui.control(state.muted ? "恢复提醒" : "静音这台电脑", CREAM, INK,
                    v -> { ui.dismissPanel(); act(d, Action.MUTE, "", state.remoteId); }), 8);
        }
        ui.append(box, ui.control("断开提醒", 0xfffdf0eb, ACCENT, v -> disconnect(d, false)), 8);
        ui.append(box, ui.control("仅清除此手机的授权", WHITE, MUTED, v -> disconnect(d, true)), 4);
        ui.present(new AlertDialog.Builder(ui).setTitle(source).setView(scroll(box))
                .setNegativeButton("关闭", null).create());
    }

    private ScrollView scroll(LinearLayout box) {
        ScrollView scroll = new ScrollView(ui);
        scroll.addView(box);
        return scroll;
    }

    private void disconnect(Device d, boolean local) {
        ui.present(new AlertDialog.Builder(ui).setTitle(local ? "仅清除本机？" : "断开「" + d.name + "」的提醒？")
                .setMessage(local ? "仅在电脑不可用时选择。此操作不会向电脑发送解绑请求，请稍后在电脑的设备中心撤销授权。"
                        : "将撤销这台手机的只读提醒授权，移除该电脑的本机消息。不会删除电脑或中断电脑上的任务。")
                .setPositiveButton(local ? "仅清除本机" : "确认断开",
                        (dlg, n) -> act(d, local ? Action.FORGET : Action.DISCONNECT, "", ""))
                .setNegativeButton("取消", null).create());
    }

    private void pair(Device d) {
        LinearLayout box = ui.column();
        int p = ui.dp(20);
        box.setPadding(p, p, p, 0);
        ui.append(box, ui.label(d.name, 17, INK, true), 0);
        ui.append(box, ui.label(d.endpoint.origin, 14, MUTED, false), 0);
        ui.append(box, ui.label("请先核对域名。管理员在设备中心选择「连接 Android 提醒」并生成配对码，5 分钟内可用一次。", 14, MUTED, false), 14);
        EditText code = ui.entry("12 位配对码", false);
        code.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD
                | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        code.setLetterSpacing(.08f);
        code.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_NEXT);
        EditText name = ui.entry("手机名称", false);
        name.setText("我的手机");
        name.setSelectAllOnFocus(true);
        ui.append(box, code, 12);
        ui.append(box, ui.label("电脑上显示的手机名称", 13, MUTED, false), 12);
        ui.append(box, name, 0);
        ui.append(box, ui.label("仅读取任务状态。首次同步不会弹出过往提醒，手机通知可单独关闭。", 13, MUTED, false), 12);
        AlertDialog dialog = new AlertDialog.Builder(ui).setTitle("连接任务提醒").setView(scroll(box))
                .setNegativeButton("取消", null).setPositiveButton("连接", null).create();
        if (dialog.getWindow() != null)
            dialog.getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
        ui.present(dialog);
        code.requestFocus();
        dialog.getButton(DialogInterface.BUTTON_POSITIVE).setOnClickListener(v -> {
            String normalized, nickname;
            try { normalized = FeedPolicy.code(code.getText().toString()); }
            catch (IllegalArgumentException invalid) { code.setError("请输入 12 位英文字母或数字"); return; }
            try { nickname = Endpoint.nickname(name.getText().toString()); }
            catch (IllegalArgumentException invalid) { name.setError("请用 1 至 24 个字符给手机命名。"); return; }
            code.setText("");
            dialog.dismiss();
            act(d, Action.PAIR, normalized, nickname);
        });
    }

    void incoming(Intent intent) {
        if (WatchService.SHOW.equals(intent.getAction())) {
            center.only(null);
            page(true);
            return;
        }
        if (!Alerts.TAP.equals(intent.getAction())) return;
        page(true);
        try {
            Device d = ui.computers.lookup(intent.getStringExtra("id"));
            Uri data = intent.getData();
            if (d != null && data != null && "ivyea-alert".equals(data.getScheme())
                    && "local".equals(data.getHost()) && data.getLastPathSegment() != null
                    && data.getLastPathSegment().matches("[a-f0-9-]{36}")) {
                center.only(d);
                act(d, Action.TICKET, data.getLastPathSegment(), "");
                return;
            }
        } catch (RuntimeException invalid) { /* Ignore malformed external extras. */ }
        ui.toast("这条提醒已失效。");
    }

    void act(Device d, Action action, String value, String arg) {
        act(d, action, value, arg, null);
    }

    void act(Device d, Action action, String value, String arg, FeedPolicy.Event clicked) {
        if (!busy.add(d.id)) { ui.toast("正在同步，请稍后重试。"); return; }
        boolean jumping = action == Action.OPEN || action == Action.TICKET;
        int start = jumping ? ++navigation : navigation;
        if (jumping) ui.toast("正在核对「" + d.name + "」的任务…");
        ui.render();
        ReminderEngine.act(ui, d, action, value, arg, clicked, result -> {
            busy.remove(d.id);
            if (ui.isDestroyed() || ui.isFinishing()) return;
            Alerts.schedule(ui);
            if (!active) return;
            ui.render();
            if (!result.message.isEmpty()) ui.toast(result.message);
            if (result.route != null && navigation == start && ui.computers.lookup(d.id) == d) {
                ui.launch(d, result.route);
            }
            if (action == Action.PAIR && navigation == start && !ReminderEngine.connected(ui, d)) {
                ui.present(new AlertDialog.Builder(ui).setTitle("未能连接「" + d.name + "」")
                        .setMessage(result.message).setPositiveButton("重新配对", (dlg, i) -> configure(d))
                        .setNegativeButton("取消", null).create());
            }
            if (action == Action.PAIR && ReminderEngine.connected(ui, d)) {
                main.removeCallbacks(tick);
                main.postDelayed(tick, 30000L);
                if (navigation == start && !Alerts.enabled(ui)) offerPermission();
            }
        });
    }

    private void offerPermission() {
        ui.present(new AlertDialog.Builder(ui).setTitle("允许手机通知？")
                .setMessage("新消息将显示在本机通知栏，不展示电脑名称或任务内容。也可以只在应用内查看。")
                .setPositiveButton("设置通知", (dlg, button) -> permission())
                .setNegativeButton("仅在应用内", null).create());
    }

    void permission() {
        if (Build.VERSION.SDK_INT >= 33 && ui.checkSelfPermission(POST) != PackageManager.PERMISSION_GRANTED &&
                (!ui.getPreferences(Context.MODE_PRIVATE).getBoolean("asked", false)
                        || ui.shouldShowRequestPermissionRationale(POST))) {
            ui.getPreferences(Context.MODE_PRIVATE).edit().putBoolean("asked", true).apply();
            ui.requestPermissions(new String[]{POST}, 91);
        } else {
            try {
                ui.startActivity(Alerts.settings(ui));
            } catch (RuntimeException missing) {
                ui.toast("请在系统设置中允许 IvyeaOps 发送通知。");
            }
        }
    }

    void watch() {
        if (WatchService.active()) {
            WatchService.toggle(ui);
            main.postDelayed(ui::render, 300);
        } else if (!Alerts.enabled(ui)) permission();
        else ui.present(new AlertDialog.Builder(ui).setTitle("跟进 15 分钟？")
                .setMessage("每轮结束后约 20 秒再检查一次已连接的电脑，可能增加耗电与流量。可随时从系统通知停止，结束后恢复普通后台检查。")
                .setPositiveButton("开始跟进", (dialog, button) -> {
                    try {
                        WatchService.toggle(ui);
                        main.postDelayed(ui::render, 300);
                    } catch (RuntimeException denied) {
                        ui.toast("系统未允许限时跟进，请稍后重试。");
                    }
                }).setNegativeButton("取消", null).create());
    }
}
