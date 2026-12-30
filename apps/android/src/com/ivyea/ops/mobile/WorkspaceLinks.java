package com.ivyea.ops.mobile;

import java.net.URI;

/** Incoming intents never carry a server, a cookie or a general navigation URL. */
final class WorkspaceLinks {
    private WorkspaceLinks() {}

    static String initial(String path) {
        if (path != null && path.length() <= 380 &&
            (path.matches("/(console|bots|devices|inbox|terminal|approvals)") ||
             path.matches("/devices\\?node=[a-zA-Z0-9_-]{1,128}&task=[a-zA-Z0-9_-]{1,128}") ||
             path.matches("/console\\?session=[a-zA-Z0-9_-]{1,128}") ||
             path.matches("/bots/[a-zA-Z0-9_-]{1,128}"))) return path;
        return "/devices";
    }

    static boolean staysOn(Endpoint server, String url) {
        if (url == null || url.indexOf('\\') >= 0) return false;
        try {
            URI address = URI.create(url);
            if (address.isOpaque() || !"https".equalsIgnoreCase(address.getScheme())
                    || address.getRawUserInfo() != null || address.getHost() == null) return false;
            return server.origin.equals(Endpoint.parse("https://" + address.getRawAuthority()).origin);
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    // Match only the current address-book entry. A recycled hostname must never
    // reconnect a tab to a different account after a removal and re-add.
    static boolean sameDevice(String id, Endpoint server, String otherId, Endpoint other) {
        return id != null && id.equals(otherId) && other != null && server.origin.equals(other.origin);
    }

    static String section(Endpoint server, String url) {
        if (!staysOn(server, url)) return "";
        String path = URI.create(url).getPath();
        if (path.startsWith("/bots/")) return "/bots";
        return path;
    }
}
