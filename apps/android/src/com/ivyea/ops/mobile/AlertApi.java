package com.ivyea.ops.mobile;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.CookieHandler;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONException;
import org.json.JSONObject;

/** No WebView cookies, scripted login, arbitrary URLs, or redirect handling. */
final class AlertApi {
    enum Call {
        EXCHANGE("exchange"), FEED("feed"), DISCONNECT("disconnect");
        final String path;
        Call(String path) { this.path = path; }
    }

    static final class Failure extends IOException {
        final int code;
        Failure(int code) { this.code = code; }

        String reason() {
            switch (code) {
                case 401: return "配对码已失效，请在电脑上重新生成。";
                case 403: return "站点拒绝请求，请核对 HTTPS 地址与代理设置。";
                case 404: return "未找到提醒服务，请升级电脑上的工作台。";
                case 409: return "提醒设备已达 12 台，请先在电脑的设备中心移除旧设备。";
                case 422: return "请检查配对码与手机名。";
                case 429: return "请求过于频繁，请稍后重试。";
                default: return "提醒服务暂不可用，请稍后重试。";
            }
        }
    }

    private volatile boolean cancelled;
    private volatile HttpsURLConnection active;

    void cancel() {
        cancelled = true;
        // disconnect() may block on network I/O. JobService callbacks run on the main thread.
        HttpsURLConnection c = active;
        if (c != null) new Thread(c::disconnect, "Stop feed request").start();
    }

    boolean stopped() {
        return cancelled || Thread.currentThread().isInterrupted();
    }

    JSONObject fetch(Endpoint endpoint, Call call, String token, JSONObject body) throws IOException, JSONException {
        if (stopped() || CookieHandler.getDefault() != null) throw new IOException();
        if ((call == Call.EXCHANGE) != (token == null) || (token != null && !FeedPolicy.validToken(token)))
            throw new IOException();
        URL url = new URL(endpoint.origin + "/api/companion/" + call.path);
        HttpsURLConnection c = (HttpsURLConnection) url.openConnection();
        active = c;
        try {
            if (stopped()) throw new IOException();
            c.setConnectTimeout(5000);
            c.setReadTimeout(7000);
            c.setUseCaches(false);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("Origin", endpoint.origin);
            c.setRequestProperty("Accept", "application/json");
            if (token != null) c.setRequestProperty("Authorization", "Bearer " + token);
            if (call != Call.FEED) {
                c.setRequestMethod("POST");
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                byte[] payload = (body == null ? "{}" : body.toString()).getBytes(StandardCharsets.UTF_8);
                c.setFixedLengthStreamingMode(payload.length);
                try (OutputStream stream = c.getOutputStream()) { stream.write(payload); }
            }
            int status = c.getResponseCode();
            if (status != 200 && status != 201) throw new Failure(status);
            final int limit = 196608;
            if (c.getContentLengthLong() > limit) throw new IOException();
            try (InputStream stream = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] block = new byte[4096];
                int n;
                while ((n = stream.read(block)) >= 0) {
                    if (stopped() || out.size() + n > limit) throw new IOException();
                    out.write(block, 0, n);
                }
                return new JSONObject(new String(out.toByteArray(), StandardCharsets.UTF_8));
            }
        } finally {
            active = null;
            c.disconnect();
        }
    }
}
