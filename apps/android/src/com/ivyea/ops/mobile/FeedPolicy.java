package com.ivyea.ops.mobile;

import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

/** The feed contains references, never commands. All incoming links are checked again on open. */
final class FeedPolicy {
    private static final String ID = "[A-Za-z0-9_-]{1,128}";
    private static final Pattern PATH = Pattern.compile(
            "/(?:inbox|devices(?:\\?node=" + ID + "&task=" + ID + ")?|bots/" + ID + "|console\\?session=" + ID + ")");

    static String code(String raw) {
        if (raw == null || raw.length() > 48 || !raw.matches("[a-zA-Z0-9\\s-]+"))
            throw new IllegalArgumentException();
        String code = raw.replaceAll("[\\s-]", "").toUpperCase(Locale.ROOT);
        if (code.length() != 12) throw new IllegalArgumentException();
        return code;
    }

    static boolean validLink(String path) {
        return path != null && PATH.matcher(path).matches();
    }

    static boolean validToken(String value) {
        return value != null && value.matches("ivphone_[A-Za-z0-9_-]{43}");
    }

    static boolean validDevice(String id) {
        return id != null && id.matches("ph_[0-9a-f]{24}");
    }

    static byte[] scope(String localId, String origin) {
        return ("ivyea-reminders-v1\n" + localId + "\n" + origin).getBytes(StandardCharsets.UTF_8);
    }

    static final class Event {
        final String id, kind, label, href;
        final long at;
        Event(String id, String kind, String label, String href, long at) {
            if (id == null || !id.matches("[0-9a-f]{32}") ||
                    !("attention".equals(kind) || "progress".equals(kind) || "result".equals(kind)) ||
                    label == null || label.trim().isEmpty() || label.length() > 160 ||
                    label.matches("(?s).*[\\p{Cc}\\p{Cf}\\p{Zl}\\p{Zp}].*") ||
                    !validLink(href) || at < 0 || at > 253402300799L) throw new IllegalArgumentException();
            this.id = id;
            this.kind = kind;
            this.label = label;
            this.href = href;
            this.at = at;
        }

        String category() {
            return "attention".equals(kind) ? "待处理" : "progress".equals(kind) ? "进度" : "结果";
        }
    }

    // Only enter here after the caller has checked the local host and remote
    // device authorization. Never retarget an inbox item to a different item.
    static boolean sameTask(Event a, Event b) {
        return a != null && b != null && a.href.equals(b.href) && validLink(a.href)
                && !"/devices".equals(a.href) && !"/inbox".equals(a.href);
    }

    static Event resolve(Event before, List<Event> fresh) {
        if (before == null) return null;
        Event best = null;
        for (Event e : fresh) {
            if (before.id.equals(e.id)) {
                if (!before.href.equals(e.href)) return null;
                if (best == null || best.at <= e.at) best = e;
            } else if (sameTask(before, e) && e.at >= before.at && (best == null || e.at > best.at)) {
                best = e;
            }
        }
        return best;
    }

    static final class History {
        final LinkedHashSet<String> seen = new LinkedHashSet<>();
        final Set<String> unread = new HashSet<>();
        boolean initialized;

        // The first successful snapshot (even empty) is a silent baseline.
        Event merge(List<Event> events, boolean muted) {
            Event next = null;
            HashSet<String> current = new HashSet<>();
            for (Event e : events) {
                if (!current.add(e.id)) continue;
                if (initialized && !seen.contains(e.id)) {
                    unread.add(e.id);
                    if (!muted && (next == null || priority(e) > priority(next) ||
                            (priority(e) == priority(next) && e.at > next.at))) next = e;
                }
                seen.remove(e.id);
                seen.add(e.id);
            }
            unread.retainAll(current);
            while (seen.size() > 1024) seen.remove(seen.iterator().next());
            initialized = true;
            return next;
        }

        private int priority(Event e) {
            return e.kind.equals("attention") ? 2 : e.kind.equals("result") ? 1 : 0;
        }
    }
}
