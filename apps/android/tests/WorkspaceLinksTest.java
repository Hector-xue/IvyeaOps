package com.ivyea.ops.mobile;

public class WorkspaceLinksTest {
    static void check(boolean ok) { if (!ok) throw new AssertionError(); }

    public static void main(String[] args) {
        Endpoint host = Endpoint.parse("https://desktop.example.com/");
        for (String u : new String[]{"https://desktop.example.com", "https://desktop.example.com:443/console?session=abc",
                "https://DESKTOP.example.com/terminal", "https://desktop.example.com/路径?x=1#ok"})
            check(WorkspaceLinks.staysOn(host,u));
        for (String u : new String[]{null, "file:/tmp/data", "content://desktop.example.com",
                "https://desktop.example.com:8443", "http://desktop.example.com",
                "https://desktop.example.com.evil.test/", "https://desktop.example.com@evil.test/",
                "https://evil.test@desktop.example.com", "https://desktop.example.com\\@evil.test",
                "https://desktop.example.com%2f.evil.test", "intent://desktop.example.com"})
            check(!WorkspaceLinks.staysOn(host,u));
        for (String link : new String[]{"/terminal", "/console", "/console?session=my-thread",
                "/devices?node=n1&task=t_1", "/bots/abc-123", "/inbox"})
            check(WorkspaceLinks.initial(link).equals(link));
        for (String link : new String[]{null,"/console?session=https://other.test","/admin","/devices?token=foo",
                "/bots/../../inbox", "//other.test", "/inbox?redirect=https://other.test"})
            check(WorkspaceLinks.initial(link).equals("/devices"));
        check(WorkspaceLinks.section(host, host.origin + "/bots/my-1").equals("/bots"));
        check(WorkspaceLinks.sameDevice("a",host,"a",Endpoint.parse("desktop.example.com:443")));
        check(!WorkspaceLinks.sameDevice("a",host,"b",host));
        check(!WorkspaceLinks.sameDevice("a",host,"a",Endpoint.parse("desktop.example.com:444")));
        check(!WorkspaceLinks.sameDevice("a",host,"a",Endpoint.parse("second.example.com")));
        System.out.println("Workspace links OK");
    }
}
