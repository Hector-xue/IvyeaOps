package com.ivyea.ops.mobile;

public final class EndpointTest {
    private static void fail(Runnable work) {
        try { work.run(); }
        catch (IllegalArgumentException expected) { return; }
        throw new AssertionError("Invalid input accepted");
    }

    private static void same(String input, String expected) {
        Endpoint result = Endpoint.parse(input);
        if (!result.origin.equals(expected) || !Endpoint.parse(result.origin).origin.equals(expected))
            throw new AssertionError(input);
    }

    public static void main(String[] args) {
        same("https://ops.example.com/devices?pair=1", "https://ops.example.com");
        same("https://ops.example.com:8443/devices?pair=1&alerts=1", "https://ops.example.com:8443");
        same("HTTPS://Ops.Example.COM:443/devices", "https://ops.example.com");
        same("  demo.example:8443/devices/ ", "https://demo.example:8443");
        same("https://192.168.1.10:3030/", "https://192.168.1.10:3030");
        same("https://[fd01::7]:8443", "https://[fd01::7]:8443");
        same("workstation.private", "https://workstation.private");
        for (String bad : new String[] {
            "https://example.com/devices?alerts=1", "https://example.com/devices?pair=1&alerts=1&token=x",
            "https://example.com/devices?pair=1&alerts=0", "https://example.com/?pair=1&alerts=1",
            null, "", "http://computer.example", "ftp://example.com/", "javascript:alert(1)",
            "https://user:pass@example.com", "https://example.com:0", "https://example.com:65536",
            "https://example.com:", "https://example.com:0443", "https://example.com./",
            "https://example.com/console", "https://example.com//devices", "https://example.com/?pair=1",
            "https://example.com/devices?pair=1&token=secret", "https://example.com/devices#anything",
            "https://example.com/devices/?access=x", "https://example.com/%64evices", "https://%65xample.org",
            "https://example.com\\@attacker.net", "https://example.com\nhttps://different.net",
            "https://example.com/../devices", "https://example.\u202emob", "https://[fe80::1%25eth0]",
            "https://0x7f000001", "https://127.1", "https://0127.0.0.1", "https://256.1.1.1"
        }) fail(() -> Endpoint.parse(bad));
        if (!"笔记本 A".equals(Endpoint.nickname(" 笔记本 A "))) throw new AssertionError();
        for (String bad : new String[] {null, "", " \t", "电脑\n二", "X\u202eABC", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"})
            fail(() -> Endpoint.nickname(bad));
        System.out.println("Android endpoint and device name checks passed.");
    }
}
