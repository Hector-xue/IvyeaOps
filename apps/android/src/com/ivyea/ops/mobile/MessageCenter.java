package com.ivyea.ops.mobile;

import android.app.AlertDialog;
import android.text.format.DateUtils;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.Comparator;
import static com.ivyea.ops.mobile.MainActivity.*;
import com.ivyea.ops.mobile.Computers.Device;
import com.ivyea.ops.mobile.ReminderEngine.Action;
import com.ivyea.ops.mobile.ReminderEngine.ViewData;
import com.ivyea.ops.mobile.FeedPolicy.Event;

final class MessageCenter {
    private static final int PAGE = 24;
    private static final String[] FILTERS = {"全部动态", "未读", "待处理", "结果", "进度"};
    private final MainActivity ui;
    private final ReminderUi reminders;
    private String selected;
    private int filter;
    private int limit = PAGE;

    MessageCenter(MainActivity ui, ReminderUi reminders) {
        this.ui = ui;
        this.reminders = reminders;
    }

    void only(Device d) {
        selected = d == null ? null : d.id;
        filter = 0;
        limit = PAGE;
    }

    private static final class Item {
        final Device d;
        final ViewData state;
        final Event event;
        final boolean unread;

        Item(Device d, ViewData state, Event event) {
            this.d = d;
            this.state = state;
            this.event = event;
            unread = state.unread.contains(event.id);
        }
    }

    void render(LinearLayout cards, TextView summary) {
        Device chosen = ui.computers.lookup(selected);
        if (chosen == null || !ReminderEngine.connected(ui, chosen)) {
            chosen = null;
            selected = null;
        }
        ArrayList<Device> connected = new ArrayList<>();
        ArrayList<Device> inactive = new ArrayList<>();
        ArrayList<Item> timeline = new ArrayList<>();
        ArrayList<Device> issues = new ArrayList<>();
        int unread = 0;
        for (Device d : ui.computers.items) {
            if (!ReminderEngine.connected(ui, d)) {
                if (new AlertVault(ui, d).needsPairing()) inactive.add(d);
                continue;
            }
            connected.add(d);
            if (chosen != null && d != chosen) continue;
            ViewData state = ReminderEngine.state(d);
            if (state == null || !state.problem.isEmpty()) issues.add(d);
            if (state == null) continue;
            unread += state.unread.size();
            for (Event e : state.events) {
                Item row = new Item(d, state, e);
                if (filter == 0 || (filter == 1 && row.unread) || FILTERS[filter].equals(e.category()))
                    timeline.add(row);
            }
        }
        for (Device d : inactive) {
            ui.append(cards, ui.control(d.name + "  ·  重新连接提醒", 0xfffce9df, ACCENT, v -> reminders.configure(d)), 8);
        }
        if (connected.isEmpty()) {
            summary.setText("把分散在不同电脑上的任务放在一起看。");
            LinearLayout empty = ui.surface();
            ui.append(empty, new DevicesArt(ui, true), 0);
            ui.append(empty, ui.label("不错过需要你的时刻", 20, INK, true), 12);
            ui.append(empty, ui.label("在电脑的设备中心生成一次性配对码，回到这里连接。手机将收到待处理事项、进度和结果。", 14, MUTED, false), 8);
            ui.append(empty, ui.control(ui.computers.items.isEmpty() ? "添加第一台电脑" : "选择电脑连接",
                    ACCENT, WHITE, v -> connect()), 20);
            ui.append(cards, empty, 12);
            return;
        }
        summary.setText((chosen == null ? connected.size() + " 台电脑" : chosen.name)
                + "   ·   " + unread + " 条未读" + (reminders.isSyncing() ? "   ·   同步中" : ""));
        LinearLayout controls = ui.surface();
        LinearLayout filters = ui.row();
        ui.expand(filters, ui.control((chosen == null ? "全部电脑" : chosen.name) + "  ▾",
                CREAM, INK, v -> pick(connected, false)));
        ui.space(filters, 8);
        ui.expand(filters, ui.control(FILTERS[filter] + "  ▾", CREAM, INK, v -> filter()));
        ui.append(controls, filters, 0);
        if (chosen == null && unread > 0) {
            ui.append(controls, ui.control("标记所有电脑为已读", WHITE, ACCENT, v ->
                    ui.present(new AlertDialog.Builder(ui).setTitle("标记全部已读？")
                        .setMessage("只更新此手机的阅读记录，不会处理或批准任务。")
                        .setPositiveButton("标记已读", (dlg, i) -> {
                            for (Device d : connected) {
                                ViewData data = ReminderEngine.state(d);
                                if (data != null && !data.unread.isEmpty()) reminders.act(d, Action.READ, "", data.remoteId);
                            }
                        }).setNegativeButton("取消", null).create())), 4);
        }
        if (chosen != null) {
            Device target = chosen;
            ViewData state = ReminderEngine.state(chosen);
            LinearLayout settings = ui.row();
            ui.expand(settings, ui.control(state != null && state.muted ? "已静音 · 设置" : "提醒设置",
                    WHITE, MUTED, v -> reminders.configure(target)));
            if (state != null && unread > 0) ui.expand(settings, ui.control("本机全部已读", WHITE, ACCENT,
                    v -> reminders.act(target, Action.READ, "", state.remoteId)));
            ui.append(controls, settings, 4);
        }
        boolean enabled = Alerts.enabled(ui);
        boolean watching = WatchService.active();
        String hint = watching ? "限时跟进已开启，每轮结束约 20 秒后继续检查所有已连接的电脑。"
                : "后台约每 15 分钟检查一次，系统可能延迟。等待审批时建议开启限时跟进。";
        if (!enabled) hint = "系统通知已关闭，你仍可在此查看消息。";
        ui.append(controls, ui.label(hint, 13, MUTED, false), 12);
        if (!enabled) {
            ui.append(controls, ui.control("开启通知", INK, WHITE, v -> reminders.permission()), 12);
        }
        if (enabled || watching) {
            ui.append(controls, ui.control(watching ? "停止跟进" : "跟进 15 分钟", watching ? 0xfffdf0eb : INK,
                    watching ? ACCENT : WHITE, v -> reminders.watch()), 12);
        }
        ui.append(cards, controls, 12);
        for (Device d : issues) {
            ViewData state = ReminderEngine.state(d);
            if (state == null && reminders.isSyncing()) continue;
            String msg = state == null ? "检查提醒授权" : "同步失败，当前为缓存";
            ui.append(cards, ui.control(d.name + "  ·  " + msg, 0xfffce9df, ACCENT, v -> reminders.configure(d)), 8);
        }
        timeline.sort(Comparator.comparingLong((Item i) -> i.event.at).reversed());
        if (timeline.isEmpty()) {
            TextView quiet = ui.label(reminders.isSyncing() ? "正在检查消息…" : filter == 0
                    ? "暂时没有任务动态" : "当前筛选下没有消息", 15, MUTED, false);
            quiet.setGravity(Gravity.CENTER);
            ui.append(cards, quiet, 36);
        }
        for (int i = 0; i < Math.min(timeline.size(), limit); i++)
            ui.append(cards, card(timeline.get(i)), 10);
        if (timeline.size() > limit) {
            ui.append(cards, ui.control("更多动态  ↓", WHITE, INK, v -> {
                limit += PAGE;
                ui.render();
            }), 12);
        }
    }

    private LinearLayout card(Item item) {
        Event event = item.event;
        boolean attention = "attention".equals(event.kind);
        boolean result = "result".equals(event.kind);
        int tint = attention ? ACCENT : result ? 0xff196446 : 0xff42588c;
        LinearLayout card = ui.surface();
        LinearLayout top = ui.row();
        TextView kind = ui.label(event.category(), 12, tint, true);
        kind.setBackground(ui.rounded(attention ? 0xfffdf0eb : result ? 0xffedf6f0 : 0xffeef1fc, 8));
        kind.setPadding(ui.dp(9), ui.dp(4), ui.dp(9), ui.dp(4));
        top.addView(kind);
        ui.space(top, 8);
        String time = DateUtils.getRelativeTimeSpanString(event.at * 1000, System.currentTimeMillis(),
                DateUtils.MINUTE_IN_MILLIS).toString();
        TextView date = ui.label(item.unread ? "●  未读   " + time : time, 12, item.unread ? ACCENT : MUTED, false);
        date.setGravity(Gravity.END);
        ui.expand(top, date);
        ui.append(card, top, 0);
        ui.append(card, ui.label(event.label, 17, INK, true), 10);
        ui.append(card, ui.label(item.d.name + (item.state.muted ? "  ·  已静音" : ""), 13, INK, false), 8);
        ui.append(card, ui.label(item.d.address(), 12, MUTED, false), 0);
        card.setForeground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x18888888), null, ui.rounded(WHITE, 22)));
        card.setFocusable(true);
        card.setOnClickListener(v -> reminders.act(item.d, Action.OPEN, "", item.state.remoteId, event));
        return card;
    }

    private void connect() {
        if (ui.computers.items.isEmpty()) ui.edit(null, "");
        else pick(new ArrayList<>(ui.computers.items), true);
    }

    private void pick(ArrayList<Device> devices, boolean pairing) {
        ArrayList<String> names = new ArrayList<>();
        if (!pairing) names.add("全部电脑");
        for (Device d : devices) names.add(d.name + "\n" + d.address());
        ui.present(new AlertDialog.Builder(ui).setTitle("选择电脑")
                .setItems(names.toArray(new String[0]), (dialog, index) -> {
                    if (pairing) reminders.configure(devices.get(index));
                    else {
                        only(index == 0 ? null : devices.get(index - 1));
                        reminders.page(true);
                    }
                }).setNegativeButton("取消", null).create());
    }

    private void filter() {
        ui.present(new AlertDialog.Builder(ui).setTitle("筛选动态")
                .setSingleChoiceItems(FILTERS, filter, (dialog, index) -> {
                    dialog.dismiss();
                    filter = index;
                    limit = PAGE;
                    reminders.page(true);
                }).setNegativeButton("取消", null).create());
    }
}
