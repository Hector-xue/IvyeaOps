package com.ivyea.ops.mobile;

import static com.ivyea.ops.mobile.Computers.Device;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.Icon;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.text.InputType;
import android.text.format.DateUtils;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

public final class MainActivity extends Activity {
    static final int INK = 0xff191a1e, MUTED = 0xff64656b, LINE = 0xffe6e4df;
    static final int ACCENT = 0xffbf3923, CREAM = 0xfff8f7f4, WHITE = Color.WHITE;
    private static final String PICK = "com.ivyea.ops.mobile.PICK";
    private static final int MATCH = LinearLayout.LayoutParams.MATCH_PARENT;
    private static final int WRAP = LinearLayout.LayoutParams.WRAP_CONTENT;
    private final HashMap<String, Status> status = new HashMap<>();
    private final HashMap<String, TextView> indicators = new HashMap<>();
    private final HashMap<String, Future<?>> pending = new HashMap<>();
    private final ExecutorService checks = Executors.newFixedThreadPool(3);
    Computers computers;
    private LinearLayout cards;
    ScrollView scroll;
    private TextView summary, titleLabel;
    private ReminderUi reminders;
    private long checked;
    private AlertDialog dialog;
    private boolean returning;
    private String pausedList;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        try {
            computers = new Computers(getSharedPreferences("computers", MODE_PRIVATE));
        } catch (IllegalStateException e) {
            TextView error = label(e.getMessage(), 16, INK, false);
            error.setGravity(Gravity.CENTER);
            setContentView(error);
            return;
        }
        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(CREAM);
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            scroll.setOnApplyWindowInsetsListener((v, w) -> {
                Insets i = w.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(i.left, i.top, i.right, i.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(scroll);
        LinearLayout content = column();
        int margin = Math.max(16, (getResources().getConfiguration().screenWidthDp - 590) / 2);
        content.setPadding(dp(margin), dp(12), dp(margin), dp(32));
        scroll.addView(content);
        LinearLayout top = row();
        ImageView mark = new ImageView(this);
        mark.setImageResource(R.drawable.brand);
        mark.setColorFilter(0xff7b5634);
        top.addView(mark, dp(26), dp(26));
        space(top, 6);
        expand(top, label("IvyeaOps", 20, INK, true));
        TextView add = control("＋ 添加", INK, WHITE, v -> edit(null, ""));
        add.setPadding(dp(14), 0, dp(14), 0);
        top.addView(add);
        append(content, top, 0);
        reminders = new ReminderUi(this, content);
        LinearLayout title = row();
        titleLabel = label("我的电脑", 26, INK, true);
        expand(title, titleLabel);
        TextView refresh = control("刷新", CREAM, MUTED, v -> {
            refresh(true);
            reminders.refresh();
            if (reminders.messages) render();
        });
        refresh.setContentDescription("刷新电脑在线状态和任务消息");
        title.addView(refresh);
        append(content, title, 16);
        summary = label("", 13, MUTED, false);
        append(content, summary, 0);
        cards = column();
        append(content, cards, 10);
        TextView help = control("如何连接和接收提醒？", CREAM, MUTED, v -> help());
        append(content, help, 16);
        render();
        if (saved == null) incoming(getIntent());
        else if (saved.getBoolean("messages")) reminders.page(true);
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (reminders != null) out.putBoolean("messages", reminders.messages);
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (computers != null) {
            reloadAfterSwitch();
            incoming(intent);
        }
    }

    private void incoming(Intent intent) {
        // Never persist or navigate directly to addresses supplied by other applications.
        setIntent(new Intent(Intent.ACTION_MAIN));
        if (Intent.ACTION_SEND.equals(intent.getAction()) && "text/plain".equals(intent.getType())) {
            try {
                CharSequence value = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
                String text = value == null ? null : value.toString();
                if (text == null || !text.trim().regionMatches(true, 0, "https://", 0, 8))
                    throw new IllegalArgumentException();
                edit(null, Endpoint.parse(text).origin);
            } catch (RuntimeException e) {
                toast("只接受纯 HTTPS 地址。请复制工作台的地址后手动添加。");
            }
        } else if (PICK.equals(intent.getAction())) {
            Device device = computers.lookup(intent.getStringExtra("id"));
            if (device != null) options(device);
            else toast("该电脑已从清单移除。");
        } else reminders.incoming(intent);
    }

    @Override protected void onResume() {
        super.onResume();
        if (computers == null) return;
        reloadAfterSwitch();
        if (returning) {
            render();
            scroll.scrollTo(0, 0);
            returning = false;
        }
        refresh(false);
        reminders.resume();
    }

    // A share sheet or notification can move this activity back above a live workspace.
    private void reloadAfterSwitch() {
        if (pausedList == null) return;
        String old = pausedList;
        pausedList = null;
        if (old.equals(getSharedPreferences("computers", MODE_PRIVATE).getString("hosts", "[]"))) return;
        dismissPanel();
        for (Future<?> check : pending.values()) check.cancel(true);
        pending.clear();
        status.clear();
        checked = 0;
        computers = ReminderEngine.computers(this);
        render();
    }

    @Override protected void onPause() {
        pausedList = getSharedPreferences("computers", MODE_PRIVATE).getString("hosts", "[]");
        if (reminders != null) reminders.pause();
        super.onPause();
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == 91 && reminders != null) {
            render();
            toast(Alerts.enabled(this) ? "任务通知已开启。" : "系统通知未开启，可在消息中心查看或稍后设置。");
        }
    }

    @Override protected void onDestroy() {
        checks.shutdownNow();
        if (dialog != null) dialog.dismiss();
        super.onDestroy();
    }

    void render() {
        cards.removeAllViews();
        indicators.clear();
        reminders.drawTabs();
        titleLabel.setText(reminders.messages ? "任务动态" : "我的电脑");
        if (reminders.messages) {
            reminders.draw(cards, summary);
            return;
        }
        if (computers.items.isEmpty()) {
            summary.setText("添加电脑后，就能在手机上接着做。");
            LinearLayout welcome = surface();
            append(welcome, new DevicesArt(this, true), 0);
            TextView heading = label("连接第一台电脑", 21, INK, true);
            heading.setGravity(Gravity.CENTER);
            append(welcome, heading, 14);
            TextView detail = label("在电脑的设备中心复制 HTTPS 地址，或在手机上将工作台链接分享给 IvyeaOps。", 14, MUTED, false);
            detail.setGravity(Gravity.CENTER);
            append(welcome, detail, 10);
            append(welcome, control("添加电脑  →", ACCENT, WHITE, v -> edit(null, "")), 24);
            append(cards, welcome, 10);
            return;
        }
        for (Device device : computers.items) append(cards, card(device), 12);
        updateSummary();
    }

    private LinearLayout card(Device device) {
        LinearLayout panel = surface();
        LinearLayout head = row();
        head.addView(new DevicesArt(this, false), dp(39), dp(39));
        space(head, 12);
        LinearLayout info = column();
        append(info, label(device.name, 17, INK, true), 0);
        TextView address = label(device.address(), 12, MUTED, false);
        address.setTextDirection(View.TEXT_DIRECTION_LTR);
        address.setTextIsSelectable(true);
        append(info, address, 0);
        expand(head, info);
        TextView more = control("•••", WHITE, MUTED, v -> options(device));
        more.setContentDescription("管理 " + device.name);
        head.addView(more);
        append(panel, head, 0);
        LinearLayout line = row();
        TextView indicator = label("", 13, MUTED, true);
        indicator.setGravity(Gravity.CENTER_VERTICAL);
        line.addView(indicator);
        indicators.put(device.id, indicator);
        showStatus(device);
        space(line, 10);
        if (device.lastOpened > 0) {
            CharSequence time = DateUtils.getRelativeTimeSpanString(device.lastOpened, System.currentTimeMillis(),
                    DateUtils.MINUTE_IN_MILLIS);
            TextView last = label(time + " 打开", 12, MUTED, false);
            last.setGravity(Gravity.END);
            expand(line, last);
        }
        append(panel, line, 12);
        LinearLayout actions = row();
        expand(actions, control("任务台", INK, WHITE, v -> open(device, "/console")));
        space(actions, 7);
        expand(actions, control("Bot", CREAM, INK, v -> open(device, "/bots")));
        space(actions, 7);
        expand(actions, control("收件箱", CREAM, INK, v -> open(device, "/inbox")));
        append(panel, actions, 14);
        reminders.badge(panel, device);
        return panel;
    }

    private void showStatus(Device d) {
        TextView indicator = indicators.get(d.id);
        if (indicator == null) return;
        Status s = status.getOrDefault(d.id, Status.WAIT);
        boolean retry = s == Status.TLS || s == Status.DOWN || s == Status.UNKNOWN;
        indicator.setText("●  " + s.label + (retry ? " · 重试" : ""));
        indicator.setMinHeight(dp(retry ? 48 : 24));
        indicator.setOnClickListener(retry ? v -> refresh(true) : null);
        indicator.setClickable(retry);
        indicator.setFocusable(retry);
        indicator.setTextColor(s == Status.READY ? 0xff16734e : s == Status.WAIT ? MUTED : ACCENT);
    }

    private void updateSummary() {
        if (reminders.messages || computers.items.isEmpty()) return;
        int online = 0, waiting = 0;
        for (Device d : computers.items) {
            Status state = status.getOrDefault(d.id, Status.WAIT);
            if (state == Status.READY) online++;
            if (state == Status.WAIT) waiting++;
        }
        summary.setText(computers.items.size() + " 台电脑   ·   " + online + " 台在线" +
                (waiting == 0 ? "" : "   ·   " + waiting + " 台检查中"));
    }

    private void refresh(boolean manual) {
        long now = SystemClock.elapsedRealtime();
        if (checked != 0 && now - checked < (manual ? 1200 : 15000)) return;
        checked = now;
        for (Device d : computers.items) {
            if (pending.containsKey(d.id)) continue;
            status.put(d.id, Status.WAIT);
            showStatus(d);
            pending.put(d.id, checks.submit(() -> {
                Status result = Status.query(d.endpoint);
                runOnUiThread(() -> {
                    if (isDestroyed() || computers.lookup(d.id) != d) return;
                    pending.remove(d.id);
                    status.put(d.id, result);
                    showStatus(d);
                    updateSummary();
                });
            }));
        }
        updateSummary();
    }

    void edit(Device existing, String imported) {
        boolean create = existing == null;
        LinearLayout fields = column();
        fields.setPadding(dp(22), dp(14), dp(22), 0);
        EditText name = entry("例如，办公室电脑", false);
        EditText url = entry("https://ops.example.com", true);
        if (create) {
            url.setText(imported);
            url.setTextDirection(View.TEXT_DIRECTION_LTR);
            url.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_NEXT);
            append(fields, label("工作台地址", 13, MUTED, true), 0);
            append(fields, url, 2);
        } else {
            name.setText(existing.name);
            append(fields, label(existing.address(), 14, MUTED, false), 0);
        }
        append(fields, label(create ? "电脑名称（选填）" : "电脑名称", 13, MUTED, true), 12);
        append(fields, name, 2);
        if (create) append(fields, label("请核对域名。保存后会检查连接，首次打开工作台需在应用内登录。", 13, MUTED, false), 12);
        ScrollView form = new ScrollView(this);
        form.addView(fields);
        AlertDialog editor = new AlertDialog.Builder(this)
                .setTitle(create ? imported.isEmpty() ? "添加电脑" : "确认分享的电脑" : "重命名")
                .setView(form).setNegativeButton("取消", null)
                .setPositiveButton(create ? "保存电脑" : "保存", null).create();
        present(editor);
        editor.getButton(DialogInterface.BUTTON_POSITIVE).setOnClickListener(v -> {
            Endpoint endpoint = null;
            if (create) {
                try { endpoint = Endpoint.parse(url.getText().toString()); }
                catch (IllegalArgumentException e) {
                    url.setError(e.getMessage());
                    url.requestFocus();
                    return;
                }
            }
            try {
                if (create) for (Device saved : computers.items) {
                    if (saved.endpoint.origin.equals(endpoint.origin)) {
                        editor.dismiss();
                        toast("已添加为「" + saved.name + "」。");
                        options(saved);
                        return;
                    }
                    if (saved.endpoint.host.equals(endpoint.host)) {
                        url.setError("此主机已登记。请为不同电脑使用独立域名。");
                        url.requestFocus();
                        return;
                    }
                }
                String raw = name.getText().toString().trim();
                if (create && raw.isEmpty()) {
                    raw = endpoint.host.length() <= 24 ? endpoint.host : "电脑 " + (computers.items.size() + 1);
                }
                String nickname = Endpoint.nickname(raw);
                if (create) {
                    computers.add(endpoint, nickname);
                } else {
                    computers.checkName(nickname, existing);
                    existing.name = nickname;
                    computers.save();
                    if (existing.shortcut) syncShortcuts();
                }
            } catch (IllegalArgumentException e) {
                name.setError(e.getMessage());
                name.requestFocus();
                return;
            }
            editor.dismiss();
            if (!create) render();
            else {
                reminders.page(false);
                checked = 0;
                refresh(true);
            }
        });
        name.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_DONE);
        name.setOnEditorActionListener((view, action, event) -> {
            if (action != android.view.inputmethod.EditorInfo.IME_ACTION_DONE) return false;
            editor.getButton(DialogInterface.BUTTON_POSITIVE).performClick();
            return true;
        });
        if (!imported.isEmpty() || !create) name.requestFocus();
        else url.requestFocus();
    }

    private void options(Device device) {
        String[] items = { "打开任务台", "设备中心", "打开终端", "重命名",
                device.shortcut ? "移除快捷入口" : "加入图标长按菜单",
                ReminderEngine.connected(this, device) ? "管理任务提醒" : "连接任务提醒", "移除这台电脑" };
        present(new AlertDialog.Builder(this).setTitle(device.name + "\n" + device.address())
                .setItems(items, (dlg, i) -> {
                    switch (i) {
                        case 0: open(device, "/console"); break;
                        case 1: open(device, "/devices"); break;
                        case 2: open(device, "/terminal"); break;
                        case 3: edit(device, ""); break;
                        case 4: shortcut(device); break;
                        case 5: reminders.configure(device); break;
                        case 6: remove(device); break;
                        default: throw new AssertionError(i);
                    }
                }).setNegativeButton("关闭", null).create());
    }

    private void remove(Device d) {
        if (!reminders.canRemove(d)) return;
        present(new AlertDialog.Builder(this).setTitle("移除「" + d.name + "」？")
                .setMessage("移除入口不会退出工作台账号。若需退出，请先到工作台的账号菜单退出登录。")
                .setPositiveButton("移除", (dialog, button) -> {
                    Future<?> job = pending.remove(d.id);
                    if (job != null) job.cancel(true);
                    status.remove(d.id);
                    computers.items.remove(d);
                    computers.save();
                    if (d.shortcut) disableShortcut(d);
                    render();
                }).setNegativeButton("取消", null).create());
    }

    private void shortcut(Device d) {
        if (d.shortcut) {
            d.shortcut = false;
            computers.save();
            disableShortcut(d);
            return;
        }
        present(new AlertDialog.Builder(this).setTitle("加入快捷入口？")
                .setMessage("长按 IvyeaOps 图标即可选中「" + d.name + "」。手机桌面会看到这个名称。")
                .setPositiveButton("加入", (dialog, button) -> {
                    d.shortcut = true;
                    if (!syncShortcuts()) d.shortcut = false;
                    computers.save();
                }).setNegativeButton("取消", null).create());
    }

    private boolean syncShortcuts() {
        try {
            ShortcutManager manager = getSystemService(ShortcutManager.class);
            if (manager == null) throw new IllegalStateException();
            ArrayList<ShortcutInfo> list = new ArrayList<>();
            for (Device d : computers.items) {
                if (!d.shortcut) continue;
                Intent next = new Intent(this, MainActivity.class).setAction(PICK).putExtra("id", d.id);
                list.add(new ShortcutInfo.Builder(this, d.id).setShortLabel(d.name)
                        .setIcon(Icon.createWithResource(this, R.mipmap.ivyea)).setIntent(next).build());
            }
            if (list.size() > manager.getMaxShortcutCountPerActivity()) {
                toast("快捷入口已满，请先移除一个。");
                return false;
            }
            if (manager.setDynamicShortcuts(list)) return true;
        } catch (RuntimeException ignored) {
            // A locked profile or a launcher policy may prevent updates.
        }
        toast("快捷入口暂时无法更新，请稍后再试。");
        return false;
    }

    private void disableShortcut(Device d) {
        try {
            ShortcutManager manager = getSystemService(ShortcutManager.class);
            if (manager == null) throw new IllegalStateException();
            manager.disableShortcuts(Collections.singletonList(d.id), "快捷入口已移除");
        } catch (RuntimeException e) {
            toast("请在系统桌面手动移除快捷入口。");
        }
    }

    private void help() {
        present(new AlertDialog.Builder(this).setTitle("连接与提醒")
                .setMessage("在电脑的 IvyeaOps 中打开设备中心。手机须能通过受信任的 HTTPS 地址访问它。外出时先连到相应的私有网络。\n\n用手机相机扫电脑上的二维码，在浏览器里分享网址给 IvyeaOps，或手动添加地址。每台电脑使用不同的域名。\n\n管理员在电脑的设备中心选择「连接 Android 提醒」，生成一次性配对码。点击手机上对应电脑的「连接任务提醒」，输入配对码。\n\n电脑与消息中心可独立使用。应用打开时会定期检查，普通后台约每 15 分钟检查一次，系统可能延迟。如需及时审批，请在消息中心手动开启 15 分钟跟进。")
                .setPositiveButton("知道了", null).create());
    }

    void open(Device d, String route) {
        Status s = status.getOrDefault(d.id, Status.WAIT);
        if (s == Status.TLS) {
            toast("HTTPS 验证失败，请先检查电脑的证书和域名。");
            return;
        }
        if (s == Status.READY || s == Status.LOCKED) launch(d, route);
        else present(new AlertDialog.Builder(this).setTitle("检查工作台地址")
                .setMessage("暂未确认服务状态。是否在应用内打开「" + d.name + "」？\n\n" + d.endpoint.origin)
                .setPositiveButton("打开", (dialog, button) -> launch(d, route))
                .setNegativeButton("取消", null).create());
    }

    void launch(Device d, String route) {
        if (computers.lookup(d.id) != d) return;
        if (status.get(d.id) == Status.TLS) {
            toast("HTTPS 验证失败，请先检查电脑的证书和域名。");
            return;
        }
        Intent tab = new Intent(this, WorkspaceActivity.class)
                .putExtra("device_id", d.id).putExtra("route", route);
        try {
            startActivity(tab);
        } catch (ActivityNotFoundException | SecurityException e) {
            toast("暂时无法打开工作区，请重试。");
            return;
        }
        d.lastOpened = System.currentTimeMillis();
        computers.items.remove(d);
        computers.items.add(0, d);
        computers.save();
        returning = true;
    }

    void dismissPanel() {
        if (dialog != null) dialog.dismiss();
    }

    void present(AlertDialog next) {
        if (dialog != null) dialog.dismiss();
        if (reminders != null) reminders.cancelNavigation();
        dialog = next;
        next.show();
        if (next.getWindow() != null) next.getWindow().setSoftInputMode(
                android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
    }

    void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show();
    }

    int dp(int n) {
        return Math.round(getResources().getDisplayMetrics().density * n);
    }

    LinearLayout column() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }

    LinearLayout row() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.HORIZONTAL);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    LinearLayout surface() {
        LinearLayout panel = column();
        panel.setPadding(dp(16), dp(16), dp(16), dp(16));
        GradientDrawable shape = rounded(WHITE, 22);
        shape.setStroke(1, LINE);
        panel.setBackground(shape);
        panel.setElevation(dp(1));
        return panel;
    }

    void append(LinearLayout parent, View child, int spacing) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(MATCH, WRAP);
        lp.topMargin = dp(spacing);
        parent.addView(child, lp);
    }

    void expand(LinearLayout parent, View child) {
        parent.addView(child, new LinearLayout.LayoutParams(0, WRAP, 1f));
    }

    void space(LinearLayout parent, int width) {
        parent.addView(new View(this), dp(width), 1);
    }

    TextView label(String text, int size, int color, boolean bold) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(size);
        v.setTextColor(color);
        v.setLineSpacing(0, 1.13f);
        if (bold) v.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return v;
    }

    GradientDrawable rounded(int color, int radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setCornerRadius(dp(radius));
        shape.setColor(color);
        return shape;
    }

    TextView control(String text, int bg, int fg, View.OnClickListener click) {
        android.widget.Button v = new android.widget.Button(this, null, 0);
        v.setAllCaps(false);
        v.setText(text);
        v.setTextSize(14);
        v.setTextColor(fg);
        v.setGravity(Gravity.CENTER);
        v.setStateListAnimator(null);
        v.setMinHeight(dp(48));
        v.setMinWidth(dp(48));
        v.setPadding(dp(3), dp(6), dp(3), dp(6));
        v.setBackground(new RippleDrawable(android.content.res.ColorStateList.valueOf(0x29888888),
                rounded(bg, 14), null));
        v.setOnClickListener(click);
        return v;
    }

    EditText entry(String placeholder, boolean url) {
        EditText v = new EditText(this);
        v.setSingleLine();
        v.setMinHeight(dp(48));
        v.setSaveEnabled(false);
        v.setHint(placeholder);
        v.setTextSize(16);
        v.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        v.setInputType(InputType.TYPE_CLASS_TEXT | (url ? InputType.TYPE_TEXT_VARIATION_URI : 0)
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        return v;
    }
}
