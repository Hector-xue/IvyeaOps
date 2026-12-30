package com.ivyea.ops.mobile;

import java.net.URI;
import java.util.Locale;

/** The only entry point for typed, shared, and persisted addresses. No DNS or I/O. */
final class Endpoint {
    private static final String INVALID = "请输入完整的 HTTPS 工作台地址，请勿带上账号、密码或其他参数。";
    final String origin;
    final String host;

    private Endpoint(String host, int port) {
        this.host = host;
        origin = "https://" + host + (port < 0 || port == 443 ? "" : ":" + port);
    }

    static Endpoint parse(String text) {
        if (text == null || text.length() > 512) throw new IllegalArgumentException(INVALID);
        String value = text.trim();
        if (!value.matches("[!-~]+") || value.contains("\\") || value.contains("%"))
            throw new IllegalArgumentException(INVALID);
        if (!value.contains("://")) value = "https://" + value;
        URI uri;
        try { uri = URI.create(value); }
        catch (IllegalArgumentException e) { throw new IllegalArgumentException(INVALID); }
        String path = uri.getRawPath();
        int port = uri.getPort();
        String host = uri.getHost();
        if (!"https".equalsIgnoreCase(uri.getScheme()) || host == null ||
                uri.getRawUserInfo() != null || uri.getRawFragment() != null ||
                port == 0 || port > 65535 || path == null ||
                !("".equals(path) || "/".equals(path) || "/devices".equals(path) || "/devices/".equals(path)) ||
                (uri.getRawQuery() != null && !("/devices".equals(path) && ("pair=1".equals(uri.getRawQuery()) ||
                        "pair=1&alerts=1".equals(uri.getRawQuery())))))
            throw new IllegalArgumentException(INVALID);

        host = host.toLowerCase(Locale.ROOT);
        if (host.contains(":") && host.charAt(0) != '[') host = "[" + host + "]";
        String authority = host + (port < 0 ? "" : ":" + port);
        if (!authority.equalsIgnoreCase(uri.getRawAuthority()) || host.length() > 253)
            throw new IllegalArgumentException(INVALID);
        if (host.startsWith("[")) {
            if (!host.matches("\\[[0-9a-f:.]+\\]")) throw new IllegalArgumentException(INVALID);
        } else if (host.matches("[0-9.]+")) {
            String[] parts = host.split("\\.", -1);
            if (parts.length != 4) throw new IllegalArgumentException(INVALID);
            for (String part : parts) {
                if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255)
                    throw new IllegalArgumentException(INVALID);
            }
        } else {
            for (String label : host.split("\\.", -1)) {
                if (!label.matches("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"))
                    throw new IllegalArgumentException(INVALID);
            }
            if (host.substring(host.lastIndexOf('.') + 1).matches("0x[0-9a-f]+|[0-9]+"))
                throw new IllegalArgumentException(INVALID);
        }
        return new Endpoint(host, port);
    }

    static String nickname(String name) {
        String clean = name == null ? "" : name.trim();
        if (clean.isEmpty() || clean.codePointCount(0, clean.length()) > 24 ||
                clean.matches("(?s).*[\\p{Cc}\\p{Cf}\\p{Zl}\\p{Zp}].*"))
            throw new IllegalArgumentException("请用 1 至 24 个字符给电脑命名。");
        return clean;
    }
}
