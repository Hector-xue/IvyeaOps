package main

import (
	"bufio"
	"os"
	"strings"
	"testing"
)

func TestLinuxAddressBookRoundTrip(t *testing.T) {
	old := stdin
	defer func() { stdin = old }()
	b, err := openBook(t.TempDir())
	if err != nil || !b.suggested() {
		t.Fatal(b, err)
	}
	// First remote replaces the suggested localhost. A blank line selects the
	// just-added second machine. Pin it, cancel removal, then exit in its menu.
	stdin = bufio.NewScanner(strings.NewReader("2\nOffice\nhttps://a.example/devices?pair=1&alerts=1\n2\nHome\nhttps://b.example\n\n7\n1\n9\n\n1\n12\n"))
	if err = choose(b); err != nil {
		t.Fatal(err)
	}
	if len(b.entries) != 2 || b.entries[0].Origin != "https://b.example" || b.entries[1].Origin != "https://a.example" {
		t.Fatal(b.entries)
	}
	stdin = bufio.NewScanner(strings.NewReader("2\n8\nRemote\n\n2\n9\n2\n0\n"))
	if err = choose(b); err != nil {
		t.Fatal(err)
	}
	if len(b.entries) != 1 || b.entries[0].Name != "Home" {
		t.Fatal(b.entries)
	}
}

func TestReturningProfile(t *testing.T) {
	b, err := openBook(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	if err = b.edit(-1, "工作台", "https://ops.example"); err != nil {
		t.Fatal(err)
	}
	c := b.entries[0]
	if err = os.MkdirAll(c.profile(b.dir, "webview2"), 0700); err != nil {
		t.Fatal(err)
	}
	if b.reuseWarning(0, "新名字", c.Origin) != "" {
		t.Fatal("warned about unchanged address")
	}
	if err = b.remove(0); err != nil {
		t.Fatal(err)
	}
	if len(b.entries) != 0 || !b.hasProfile(c) || b.reuseWarning(-1, c.Name, c.Origin) == "" {
		t.Fatal("profile should survive with warning")
	}
}
func TestAppRouteAndDisplayHint(t *testing.T) {
	c := computer{"工作台", "https://office.example.com"}
	for uri, want := range map[string]int{"/devices?pair=1&alerts=1": 4, "/devices?task=t": 3, "/bots/42": 1, "/terminal#session": 5, "/inbox?source=desktop": 2, "/console?session=demo": 0, "/login?workspace=/console": -1, "/console-other": -1} {
		if i := c.routeFor(c.Origin + uri); i != want {
			t.Error(uri, i, want)
		}
	}
	if c.routeFor("https://other.example.com/console") != -1 {
		t.Error("external page selected route")
	}
	const ua = "Browser/100.0 (Example) WebView/10"
	if desktopUA(ua) != ua+" IvyeaOpsDesktop/1.0" || desktopUA("") != "" || desktopUA(desktopUA(ua)) != desktopUA(ua) {
		t.Error("UA mutation")
	}
}
