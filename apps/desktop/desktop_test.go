package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestOrigins(t *testing.T) {
	for input, want := range map[string]string{
		"HTTPS://Office.Example.com:443/": "https://office.example.com",
		"https://desktop.lan:8443":        "https://desktop.lan:8443",
		"http://127.0.0.1:8001/":          localOrigin,
		"http://localhost:80":             "http://localhost",
		"http://[::1]:1000":               "http://[::1]:1000",
		"https://[2001:db8::1]:443":       "https://[2001:db8::1]",
		"https://192.168.1.5:8001":        "https://192.168.1.5:8001",
	} {
		got, e := parseComputer("  办公室 1  ", input)
		if e != nil || got.Origin != want || got.Name != "办公室 1" {
			t.Errorf("%s -> %#v, %v", input, got, e)
		}
	}
}

func TestSharedDeviceLinks(t *testing.T) {
	for input, want := range map[string]string{
		"HTTPS://Office.Example.com:443/devices":             "https://office.example.com",
		"https://office.example.com/devices?pair=1":          "https://office.example.com",
		"https://office.example.com/devices?pair=1&alerts=1": "https://office.example.com",
		"https://192.168.1.5:8443/devices?pair=1":            "https://192.168.1.5:8443",
		"https://10.18.2.15/devices":                         "https://10.18.2.15",
		"https://[fd60::cafe]:443/devices":                   "https://[fd60::cafe]",
		"https://laptop.example.ts.net/devices?pair=1":       "https://laptop.example.ts.net",
	} {
		c, err := parseComputer("工作台", input)
		if err != nil || c.Origin != want {
			t.Fatalf("%s -> %#v %v", input, c, err)
		}
		args, err := c.args(t.TempDir(), "edge", 4)
		if err != nil || args[3] != "--app="+want+"/devices?pair=1" {
			t.Fatal(err, args)
		}
	}
	for _, s := range []string{"//devices", "/Devices", "/devices?", "/devices?PAIR=1",
		"/devices?pair=1&alerts=1&token=abc", "/devices?pair=1&alerts=2", "/devices?alerts=1&pair=1", "/devices?alerts=1", "/devices?pair=1&token=abc", "/devices?pair=1?", "/devices?pair=1#", "/devices?pair=0",
		"/devices/?pair=1", "/devices/extra", "/devices#secret", "/devices/..", "/%64evices", "/?pair=1"} {
		if _, err := parseComputer("工作台", "https://desk.example.com"+s); err == nil {
			t.Error("accepted", s)
		}
	}
}

func TestChineseDirectoryAndName(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "我的资料", "运营 工作台")
	b, err := openBook(dir)
	if err != nil {
		t.Fatal(err)
	}
	if err = b.edit(-1, "家中电脑 2", "https://home.example.com/devices?pair=1"); err != nil {
		t.Fatal(err)
	}
	saved, err := openBook(dir)
	if err != nil || len(saved.entries) != 1 || saved.entries[0] != (computer{"家中电脑 2", "https://home.example.com"}) {
		t.Fatal(saved, err)
	}
	args, err := saved.entries[0].args(dir, "edge", 0)
	if err != nil || !strings.HasPrefix(args[0], "--user-data-dir="+dir) || len(args) != 4 {
		t.Fatal(args, err)
	}
	body, err := os.ReadFile(filepath.Join(dir, "computers.json"))
	if err != nil || bytes.Contains(body, []byte("pair=1")) {
		t.Fatal(err, "pairing URL persisted")
	}
}

func TestRejectUntrustedAddresses(t *testing.T) {
	for _, raw := range []string{
		"", "localhost", "http://work.lan", "http://127.0.0.2:80", "http://localhost.example", "http://127.1",
		"http://[::ffff:127.0.0.1]", "http://foo@[::1]", "file:///tmp", "javascript:alert(1)",
		"https://example.com/path", "https://example.com#part", "https://example.com?token=TEST", "https://example.com?",
		"https://user:pw@example.com", "https://example.com@foo", "https://example.com%00", "https://example.com\\@foo",
		"https://example.com --other", "https://example.com\"", "https://example.com\n", "https://example.com:0",
		"https://example.com:080", "https://example.com:77777", "https://example.com:", "https://[fe80::1%25eth0]",
		"https://127.1", "https://0x7f000001", "https://127.00.0.1", "https://2130706433",
		"https://а.example", "https://xn--l-7sba.example", "https://exam\u202eple.com", "https://bad..test",
		"https://[127.0.0.1]", "https://[localhost]", "https://0.0.0.0", "https://[::]",
	} {
		if _, err := parseComputer("测试", raw); err == nil {
			t.Errorf("accepted %q", raw)
		}
	}
	for _, name := range []string{"", "a\nb", "x\u202e", strings.Repeat("字", 25)} {
		if _, err := parseComputer(name, localOrigin); err == nil {
			t.Errorf("accepted name %q", name)
		}
	}
}

func TestNoProfileReuseAcrossOrigins(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "工作资料 1")
	a := computer{"甲", "https://ops.example.com"}
	b := computer{"乙", "https://ops.example.com:8001"}
	args, err := a.args(dir, "edge", 0)
	if err != nil || len(args) != 4 || args[3] != "--app=https://ops.example.com/console" || !strings.HasPrefix(args[0], "--user-data-dir="+dir) {
		t.Fatal(args, err)
	}
	other, _ := b.args(dir, "edge", 0)
	if args[0] == other[0] {
		t.Fatal("profile reused across ports")
	}
	other, _ = a.args(dir, "chrome", 0)
	if args[0] == other[0] {
		t.Fatal("profile reused across browsers")
	}
	a.Name = "改名"
	for i, want := range []string{"/console", "/bots", "/inbox", "/devices", "/devices?pair=1", "/terminal"} {
		got, e := a.args(dir, "edge", i)
		if e != nil || got[3] != "--app="+a.Origin+want || args[0] != got[0] {
			t.Fatal(got, e)
		}
	}
	for _, origin := range []string{localOrigin, "http://localhost", "https://[::1]", "https://127.0.0.2", "https://office.localhost"} {
		if _, err = (computer{"本机", origin}).args(dir, "edge", 4); err == nil {
			t.Error("mobile loopback pairing", origin)
		}
	}
	if _, err = a.args(dir, "edge", len(routes)); err == nil {
		t.Fatal("unknown route accepted")
	}
}

func TestPersistenceAndRemoval(t *testing.T) {
	dir := t.TempDir()
	b, err := openBook(dir)
	if err != nil || len(b.entries) != 1 || b.entries[0].Origin != localOrigin {
		t.Fatal(b, err)
	}
	if err = b.pin(0); err != nil {
		t.Fatal(err)
	}
	if err = b.edit(-1, "办公室", "https://office.example.com"); err != nil {
		t.Fatal(err)
	}
	if err = b.edit(-1, "家中", "https://OFFICE.example.com:443/"); err == nil {
		t.Fatal("duplicate address")
	}
	if err = b.edit(-1, "办公室", "https://home.example.com"); err == nil {
		t.Fatal("duplicate name")
	}
	if err = b.pin(1); err != nil {
		t.Fatal(err)
	}
	again, err := openBook(dir)
	if err != nil || again.entries[0].Name != "办公室" {
		t.Fatal(again, err)
	}
	if err = b.edit(0, "办公室电脑", b.entries[0].Origin); err != nil {
		t.Fatal(err)
	}
	if err = again.remove(0); err == nil {
		t.Fatal("stale data overwrote changes")
	}
	for len(b.entries) > 0 {
		if err = b.remove(0); err != nil {
			t.Fatal(err)
		}
	}
	again, err = openBook(dir)
	if err != nil || len(again.entries) != 0 {
		t.Fatal("deleted entries returned", again, err)
	}
}

func TestInvalidFileRemainsUntouched(t *testing.T) {
	dir := t.TempDir()
	p := filepath.Join(dir, "computers.json")
	for _, raw := range []string{"null", "", `[{"name":"测试","origin":"file:///foo"}]`, `[{"name":"测试","origin":"https://office.example.com","secret":"x"}]`} {
		if err := os.WriteFile(p, []byte(raw), 0600); err != nil {
			t.Fatal(err)
		}
		if _, err := openBook(dir); err == nil {
			t.Fatal("silently replaced invalid config")
		}
		if got, e := os.ReadFile(p); e != nil || !bytes.Equal(got, []byte(raw)) {
			t.Fatal("file changed")
		}
	}
}
