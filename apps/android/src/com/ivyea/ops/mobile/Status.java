package com.ivyea.ops.mobile;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;
import org.json.JSONException;
import org.json.JSONObject;

/** One bounded foreground availability check per saved address. Never follows redirects. */
enum Status {
    READY("在线"), LOCKED("需登录"), TLS("证书异常"), UNKNOWN("未确认"), DOWN("连接失败"), WAIT("检查中");
    final String label;
    Status(String label) { this.label = label; }

    static Status query(Endpoint endpoint) {
        HttpsURLConnection c = null;
        try {
            c = (HttpsURLConnection) new URL(endpoint.origin + "/api/health").openConnection();
            c.setConnectTimeout(4500);
            c.setReadTimeout(4500);
            c.setRequestProperty("Accept", "application/json");
            c.setUseCaches(false);
            c.setInstanceFollowRedirects(false);
            int code = c.getResponseCode();
            if (code == 401 || code == 403) return LOCKED;
            if (code != 200 || c.getContentLengthLong() > 16384) return UNKNOWN;
            try (InputStream stream = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] block = new byte[1024];
                int n;
                while ((n = stream.read(block)) != -1) {
                    if (out.size() + n > 16384) return UNKNOWN;
                    out.write(block, 0, n);
                }
                JSONObject json = new JSONObject(new String(out.toByteArray(), StandardCharsets.UTF_8));
                return "ok".equals(json.optString("status")) &&
                       json.opt("version") instanceof String && !json.optString("version").trim().isEmpty() &&
                       "IvyeaOps".equals(json.optString("service", "IvyeaOps")) ? READY : UNKNOWN;
            }
        } catch (SSLException e) {
            return TLS;
        } catch (JSONException e) {
            return UNKNOWN;
        } catch (IOException | SecurityException e) {
            return DOWN;
        } finally {
            if (c != null) c.disconnect();
        }
    }
}
