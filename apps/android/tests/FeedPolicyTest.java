package com.ivyea.ops.mobile;

import java.util.Arrays;
import java.util.Collections;
import static com.ivyea.ops.mobile.FeedPolicy.*;

public final class FeedPolicyTest {
    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static void reject(Runnable work) {
        try { work.run(); } catch (IllegalArgumentException expected) { return; }
        throw new AssertionError();
    }

    private static Event event(int id, String kind) {
        return new Event(String.format("%032x", id), kind, "任务动态", "/inbox", id);
    }

    public static void main(String[] args) {
        check(code(" Abcd-1234 wXyZ ").equals("ABCD1234WXYZ"));
        for (String bad : new String[]{"", "a", "123456789ABCX", "123456789ABC!", "123456789abß",
                "ABC%20ABCABC", "123456789AB２"}) reject(() -> code(bad));
        for (String link : new String[]{"/devices", "/inbox", "/bots/ab-C_1",
                "/devices?node=node_1&task=job_2", "/console?session=ctx_3"}) check(validLink(link));
        for (String link : new String[]{null, "/devices?node=1", "/console", "/bots", "/terminal",
                "https://invalid.test/inbox", "//invalid.test", "/bots/../approve", "/inbox\n",
                "/console?session=1&send=yes", "/devices?task=b&node=a", "/bots/%2F", "/inbox#x",
                "/devices?node=1&task=2&x=3", "/bots/" + String.format("%0129d", 1)}) check(!validLink(link));
        check(validToken("ivphone_" + String.format("%043d",1)));
        check(!validToken("ivphone_" + String.format("%043d",1) + "\r\nX: 1"));
        check(validDevice("ph_" + String.format("%024d", 1)) && !validDevice("ph_A"));
        reject(() -> event(1, "unknown"));
        reject(() -> new Event(event(1, "attention").id, "attention", "按钮\u202e", "/devices", 0));
        reject(() -> new Event(event(1, "attention").id, "result", "已完成", "/foo", 0));
        check(!Arrays.equals(scope("a", "https://a.example"), scope("b", "https://a.example")));
        check(!Arrays.equals(scope("a", "https://a.example"), scope("a", "https://b.example")));
        Event a = event(1, "attention"), r = event(2, "result"), p = event(3, "progress");
        check(resolve(a, Collections.singletonList(r)) == null);
        check(resolve(a, Arrays.asList(a, r)) == a);
        for (String href : new String[]{"/devices?node=n1&task=job", "/console?session=s", "/bots/b1"}) {
            Event stale = new Event(a.id, "progress", "运行中", href, 10);
            Event complete = new Event(r.id, "result", "完成", href, 20);
            Event otherNode = new Event(p.id, "progress", "运行中", "/devices?node=n2&task=job", 30);
            check(resolve(stale, Arrays.asList(complete, otherNode)) == complete);
            check(resolve(stale, Collections.singletonList(otherNode)) == null);
            check(resolve(complete, Collections.singletonList(stale)) == null);
            check(resolve(stale, Arrays.asList(a, complete)) == null);
        }
        History one = new History(), two = new History();
        check(one.merge(Arrays.asList(a, a), false) == null && one.unread.isEmpty());
        check(two.merge(Collections.emptyList(), false) == null);
        check(two.merge(Arrays.asList(p, r, a), false) == a && two.unread.size() == 3);
        check(one.merge(Arrays.asList(p, r, a), false) == r && one.unread.size() == 2);
        check(one.merge(Collections.singletonList(p), false) == null && one.unread.size() == 1);
        one.unread.clear();
        check(one.merge(Arrays.asList(a, r, p), false) == null && one.unread.isEmpty());
        Event other = event(4, "result");
        check(one.merge(Arrays.asList(other, p), true) == null && one.unread.contains(other.id));
        check(one.merge(Arrays.asList(other, p), false) == null);
        for (int i = 5; i < 1050; i++) one.merge(Collections.singletonList(event(i,"progress")), false);
        check(one.seen.size() == 1024 && one.unread.size() == 1);
        System.out.println("Companion routing, pairing format, baseline, grouping, mute and isolation passed.");
    }
}
