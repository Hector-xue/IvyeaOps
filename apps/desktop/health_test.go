package main

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestWorkspaceIsolation(t *testing.T) {
	a := computer{"甲", "https://office.example.com"}
	for _, uri := range []string{a.Origin, a.Origin + "/bots?tab=local", a.Origin + "/terminal", a.Origin + "/devices?pair=1", a.Origin + "/中文#frag"} {
		if !a.accepts(uri) {
			t.Error("blocked same-origin URL", uri)
		}
	}
	for _, uri := range []string{"https://office.example.com.attacker.example", "https://office.example.com@evil.example", "https://evil.example@office.example.com", "https://office.example.com:9000", "https://office.example.com\\@evil.example", "http://office.example.com", "javascript:alert(1)", "file:///etc", "https:////office.example.com", "data:text/html,x", "about:blank", "mailto:test@example.com", "//office.example.com", "https://office.example.com%2f.evil.example/"} {
		if a.accepts(uri) {
			t.Error("allowed external URL", uri)
		}
	}
	dir := t.TempDir()
	b := computer{"乙", a.Origin + ":9000"}
	if a.profile(dir, "webview2") == a.profile(dir, "edge") || a.profile(dir, "webview2") == b.profile(dir, "webview2") {
		t.Fatal("profile isolation")
	}
	for i, r := range routes {
		uri, err := a.target(i)
		if err != nil || uri != a.Origin+r.path || !a.accepts(uri) {
			t.Fatal("route", r, err)
		}
	}
	if _, err := (computer{"本机", localOrigin}).target(pairRoute); err == nil {
		t.Fatal("local phone link")
	}
}

const okPayload = `{"status":"ok","service":"IvyeaOps","version":"1.14.2+dsh.37c3f689"}`

func TestHealthEndpoint(t *testing.T) {
	var calls atomic.Int32
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.URL.RequestURI() != "/api/health" || r.Method != "GET" || len(r.Cookies()) != 0 || r.Header.Get("Authorization") != "" {
			t.Error("unexpected request", r.Method, r.URL.RequestURI())
		}
		w.Header().Set("Set-Cookie", "x=1")
		fmt.Fprint(w, okPayload)
	}))
	defer s.Close()
	for range 2 {
		h := probe(context.Background(), s.URL, s.Client().Transport)
		if h.State != online || h.Version != "1.14.2+dsh.37c3f689" || h.Checked.IsZero() || !strings.Contains(h.detail(), h.Version) {
			t.Fatal(h)
		}
	}
	if calls.Load() != 2 {
		t.Fatal(calls.Load())
	}
}
func TestNoHealthRedirect(t *testing.T) {
	var hits atomic.Int32
	target := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { hits.Add(1) }))
	defer target.Close()
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, target.URL, http.StatusFound)
	}))
	defer s.Close()
	h := probe(context.Background(), s.URL, direct)
	if h.State != "重定向" || hits.Load() != 0 {
		t.Fatal(h, hits.Load())
	}
}

type testTransport func(*http.Request) (*http.Response, error)

func (t testTransport) RoundTrip(req *http.Request) (*http.Response, error) { return t(req) }
func TestHealthBoundaries(t *testing.T) {
	for _, tc := range []struct {
		status     int
		body, want string
	}{
		{200, okPayload + strings.Repeat(" ", 4096), "未识别"},
		{200, "<html>login</html>", "未识别"},
		{200, `{"status":"ok","service":"Other"}`, "未识别"},
		{200, `{"status":"ok","service":"IvyeaOps","version":"x\nmalicious"}`, online},
		{403, okPayload, "受限"}, {500, okPayload, "HTTP 500"},
	} {
		h := probe(context.Background(), "https://192.168.1.19:8443", testTransport(func(req *http.Request) (*http.Response, error) {
			if _, ok := req.Context().Deadline(); !ok {
				t.Error("missing deadline")
			}
			return &http.Response{StatusCode: tc.status, Body: io.NopCloser(strings.NewReader(tc.body))}, nil
		}))
		if h.State != tc.want || h.Version != "" {
			t.Error(tc, h)
		}
	}
	noContact := testTransport(func(*http.Request) (*http.Response, error) { t.Fatal("invalid origin contacted"); return nil, nil })
	for _, origin := range []string{"https://user@office.example", "https://office.example/devices", "http://office.example", "https://office.example?token=test"} {
		if h := probe(context.Background(), origin, noContact); h.State != "地址错误" {
			t.Error(h)
		}
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if h := probe(ctx, localOrigin, testTransport(func(req *http.Request) (*http.Response, error) {
		return nil, req.Context().Err()
	})); h.State != "超时" {
		t.Error(h)
	}
}
func TestMonitorAndSelection(t *testing.T) {
	b, err := openBook(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	var m monitor
	defer m.stop()
	var calls atomic.Int32
	results := make(chan reading, 8)
	post := func(_ context.Context, r reading) { results <- r }
	transport := testTransport(func(req *http.Request) (*http.Response, error) {
		calls.Add(1)
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(okPayload))}, nil
	})
	m.start(b, false, transport, post)
	if m.pending != 0 || len(m.states) > 0 {
		t.Fatal("first-run default probed")
	}
	if err = b.pin(0); err != nil {
		t.Fatal(err)
	}
	if err = b.edit(-1, "办公室", "https://work.example.com"); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(filterRows(b.entries, "办公室"), []int{1}) || !slices.Equal(filterRows(b.entries, " WORK "), []int{1}) || len(filterRows(b.entries, "home")) > 0 {
		t.Error("row mapping")
	}
	m.start(b, false, transport, post)
	if m.pending != 2 {
		t.Fatal(m.pending)
	}
	for range 2 {
		select {
		case r := <-results:
			if !m.accept(r) || m.accept(r) {
				t.Fatal("duplicate result accepted")
			}
		case <-time.After(3 * time.Second):
			t.Fatal("monitor did not finish")
		}
	}
	if calls.Load() != 2 || m.pending != 0 {
		t.Fatal(calls.Load(), m.pending)
	}
	old := reading{m.generation, localOrigin, health{State: online}}
	fresh, err := openBook(b.dir)
	if err != nil {
		t.Fatal(err)
	}
	if err = fresh.remove(1); err != nil {
		t.Fatal(err)
	}
	m.start(b, false, transport, post)
	if m.pending != 0 || len(m.states) > 0 {
		t.Fatal("stale address book probed")
	}
	m.start(fresh, false, transport, post)
	if m.accept(old) {
		t.Fatal("old generation accepted")
	}
}
