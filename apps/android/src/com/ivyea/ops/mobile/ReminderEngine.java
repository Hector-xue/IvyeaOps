package com.ivyea.ops.mobile;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import java.io.IOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.function.Consumer;
import javax.net.ssl.SSLException;
import org.json.JSONException;
import org.json.JSONObject;
import com.ivyea.ops.mobile.Computers.Device;
import com.ivyea.ops.mobile.FeedPolicy.Event;
import com.ivyea.ops.mobile.AlertVault.Binding;
import static com.ivyea.ops.mobile.AlertApi.Call.*;

/** Activity, periodic job, and live service all commit through the same per-computer lock. */
final class ReminderEngine {
    enum Action { POLL, PAIR, MUTE, READ, OPEN, TICKET, DISCONNECT, FORGET }
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final ExecutorService WORK = Executors.newFixedThreadPool(4);
    private static final ConcurrentHashMap<String, ViewData> CACHE = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<String, Object> LOCKS = new ConcurrentHashMap<>();

    static final class ViewData {
        final String origin, remoteId, problem;
        final ArrayList<Event> events;
        final HashSet<String> unread;
        final boolean muted;
        final long expiresAt, updated;

        ViewData(Device d, Binding b, String problem) {
            origin = d.endpoint.origin;
            remoteId = b.remoteId;
            this.problem = problem;
            events = new ArrayList<>(b.events);
            unread = new HashSet<>(b.history.unread);
            muted = b.muted;
            expiresAt = b.expiresAt;
            updated = b.updated;
        }
    }

    static final class Result {
        final String message;
        String route;
        Result(String message) { this.message = message; }
    }

    static ViewData state(Device d) {
        ViewData data = CACHE.get(d.id);
        if (data == null || !d.endpoint.origin.equals(data.origin) || data.expiresAt <= now()) return null;
        return data;
    }

    static long now() { return System.currentTimeMillis() / 1000; }

    static Computers computers(Context c) {
        return new Computers(c.getSharedPreferences("computers", Context.MODE_PRIVATE));
    }

    static boolean connected(Context c, Device d) {
        return new AlertVault(c, d).exists();
    }

    static boolean any(Context c) {
        for (Device d : computers(c).items) if (connected(c, d)) return true;
        return false;
    }

    private static boolean current(Context c, Device d) {
        Device saved = computers(c).lookup(d.id);
        return saved != null && saved.endpoint.origin.equals(d.endpoint.origin);
    }

    static void act(Context ui, Device d, Action action, String value, String arg, Event clicked, Consumer<Result> done) {
        Context c = ui.getApplicationContext();
        WORK.execute(() -> {
            Result result = run(c, d, action, value, arg, clicked, new AlertApi());
            MAIN.post(() -> done.accept(result));
        });
    }

    static final class Batch {
        private final AlertApi api = new AlertApi();
        private final Future<?> task;

        Batch(Context caller, Runnable finished) {
            Context c = caller.getApplicationContext();
            task = WORK.submit(() -> {
                try {
                    for (Device d : computers(c).items) {
                        if (api.stopped()) break;
                        if (connected(c, d)) run(c, d, Action.POLL, "", "", null, api);
                    }
                } finally {
                    MAIN.post(() -> { if (!api.stopped()) finished.run(); });
                }
            });
        }

        void stop() { api.cancel(); task.cancel(true); }
    }

    private static void clear(Context c, Device d, AlertVault vault, boolean invalid) {
        vault.clear(invalid);
        CACHE.remove(d.id);
        Alerts.cancel(c, d.id);
    }

    private static Result run(Context c, Device d, Action action, String value, String arg, Event clicked, AlertApi api) {
        synchronized (LOCKS.computeIfAbsent(d.id, id -> new Object())) {
            AlertVault vault = new AlertVault(c, d);
            Binding b = null;
            try {
                if (api.stopped() || !current(c, d)) return new Result("电脑已移除。");
                if (action == Action.FORGET) {
                    clear(c, d, vault, false);
                    return new Result("本机提醒已清除，请在电脑端撤销授权。");
                }
                b = vault.read();
                if (b != null && b.expiresAt <= now()) {
                    clear(c, d, vault, true);
                    b = null;
                }
                if (action == Action.PAIR) {
                    if (b != null) return new Result("此电脑已连接，请先断开原授权。");
                    vault.prepare();
                    JSONObject input = new JSONObject().put("code", FeedPolicy.code(value))
                            .put("name", Endpoint.nickname(arg));
                    Binding fresh = new Binding(api.fetch(d.endpoint, EXCHANGE, null, input));
                    try {
                        if (!current(c, d) || fresh.expiresAt <= now()) throw new IOException();
                        vault.save(fresh);
                    } catch (Exception failed) {
                        try { api.fetch(d.endpoint, DISCONNECT, fresh.token, null); }
                        catch (Exception ignored) { /* No credentials are retained for retries. */ }
                        clear(c, d, vault, false);
                        return new Result("无法安全保存，请在电脑端核对并撤销本次授权。");
                    }
                    b = fresh;
                    Alerts.schedule(c);
                }
                if (b == null) return new Result("请重新连接任务提醒。");
                if (action == Action.DISCONNECT) {
                    if (!api.fetch(d.endpoint, DISCONNECT, b.token, null).optBoolean("ok"))
                        throw new IOException();
                    clear(c, d, vault, false);
                    return new Result("任务提醒已断开。");
                }
                if ((action == Action.OPEN || action == Action.READ || action == Action.MUTE)
                        && !b.remoteId.equals(arg)) return new Result("设备授权已变更，请刷新。");
                if (action == Action.MUTE || action == Action.READ) {
                    if (action == Action.MUTE) b.muted = !b.muted;
                    else b.history.unread.clear();
                    b.cancelTap();
                    ViewData old = state(d);
                    vault.save(b);
                    CACHE.put(d.id, new ViewData(d, b, old == null ? "" : old.problem));
                    Alerts.cancel(c, d.id);
                    return new Result(action == Action.READ ? "" : b.muted ? "已静音，消息仍会保留。" : "已恢复提醒。");
                }
                boolean opening = action == Action.TICKET || action == Action.OPEN;
                if (action == Action.TICKET && (b.ticket.isEmpty() || !b.ticket.equals(value)))
                    return new Result("这条提醒已过期，请查看消息中心。");
                // A concurrent poll may have replaced the card between render and tap.
                // Use the displayed record only for in-process user gestures. Notification
                // intents can resolve only the encrypted target for their checked ticket.
                Event original = action == Action.TICKET ? b.event(b.target) : clicked;
                if (opening && original == null) return new Result("消息已更新，请刷新。");
                JSONObject feed = api.fetch(d.endpoint, FEED, b.token, null);
                long expiry = feed.getLong("expires_at");
                if (!b.remoteId.equals(feed.getString("device_id")) || expiry <= now()) {
                    clear(c, d, vault, true);
                    return new Result("设备授权失效，请重新连接。");
                }
                ArrayList<Event> records = Binding.parse(feed.getJSONArray("events"));
                if (api.stopped() || !current(c, d)) return new Result("已停止刷新。");
                b.expiresAt = Math.min(b.expiresAt, expiry);
                b.updated = now();
                Event previousNotice = b.event(b.target);
                b.events = records;
                Event next = b.history.merge(records, b.muted);
                Result result = new Result(action == Action.PAIR ? "已连接，后续变化将显示在消息中心。" : "");
                if (opening) {
                    Event target = FeedPolicy.resolve(original, records);
                    if (target == null || !original.href.equals(target.href) || !FeedPolicy.validLink(target.href))
                        result = new Result("这条消息已失效，请查看最新动态。");
                    else {
                        result.route = target.href;
                        b.history.unread.remove(original.id);
                        b.history.unread.remove(target.id);
                        if (next != null && next.id.equals(target.id)) next = null;
                    }
                }
                if (next != null) {
                    if (b.ticket.isEmpty() || !FeedPolicy.sameTask(previousNotice, next))
                        b.ticket = UUID.randomUUID().toString();
                    b.target = next.id;
                } else if (!b.history.unread.contains(b.target)) b.cancelTap();
                vault.save(b);
                CACHE.put(d.id, new ViewData(d, b, ""));
                if (next != null) Alerts.post(c, d.id, b.ticket);
                else if (b.ticket.isEmpty()) Alerts.cancel(c, d.id);
                return result;
            } catch (AlertApi.Failure error) {
                if (b != null && (error.code == 401 || error.code == 403)) {
                    clear(c, d, vault, true);
                    return new Result("授权已失效，请在设备中心重新连接。");
                }
                return problem(d, b, error.reason(), action);
            } catch (SSLException e) {
                return problem(d, b, "HTTPS 证书异常，已停止本次连接。", action);
            } catch (IOException e) {
                return problem(d, b, "暂时无法同步，请检查网络和电脑。", action);
            } catch (JSONException e) {
                return problem(d, b, "返回格式异常，请核对工作台版本。", action);
            } catch (Exception e) {
                return problem(d, b, "请解锁手机后重试，或清除本机提醒并重新连接。", action);
            }
        }
    }

    private static Result problem(Device d, Binding b, String message, Action action) {
        if (b != null) CACHE.put(d.id, new ViewData(d, b, message));
        return new Result(action == Action.PAIR && b != null ? "配对已保存。" + message : message);
    }
}
