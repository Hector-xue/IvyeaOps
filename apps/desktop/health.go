package main

import (
	"context"
	"crypto/sha256"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"
)

// A stateless direct request. Never inherit a browser profile, cookies, HTTP
// proxy credentials, or a redirect target, even on the same server.
var direct = &http.Transport{DisableKeepAlives: true, DisableCompression: true, MaxResponseHeaderBytes: 16384}

type health struct {
	State, Version string
	Checked        time.Time
	Delay          time.Duration
}

const (
	checking = "检查中"
	online   = "在线"
)

func probe(ctx context.Context, origin string, transport http.RoundTripper) (result health) {
	start := time.Now()
	defer func() { result.Checked = time.Now(); result.Delay = time.Since(start) }()
	result.State = "地址错误"
	c, err := parseComputer("工作台", origin)
	if err != nil || c.Origin != origin {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, "GET", origin+"/api/health", nil)
	if err != nil {
		return
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Cache-Control", "no-store")
	r, err := transport.RoundTrip(req)
	if err != nil {
		var cert *tls.CertificateVerificationError
		switch {
		case ctx.Err() != nil:
			result.State = "超时"
		case errors.As(err, &cert):
			result.State = "证书错误"
		default:
			result.State = "未连接"
		}
		return
	}
	defer r.Body.Close()
	switch {
	case r.StatusCode >= 300 && r.StatusCode < 400:
		result.State = "重定向"
		return
	case r.StatusCode == 401 || r.StatusCode == 403:
		result.State = "受限"
		return
	case r.StatusCode != http.StatusOK:
		result.State = fmt.Sprintf("HTTP %d", r.StatusCode)
		return
	}
	result.State = "未识别"
	data, err := io.ReadAll(io.LimitReader(r.Body, 4097))
	var payload struct{ Status, Service, Version string }
	if err != nil || len(data) > 4096 || json.Unmarshal(data, &payload) != nil || payload.Status != "ok" || payload.Service != "IvyeaOps" {
		return
	}
	result.State = online
	if len(payload.Version) <= 64 && strings.Trim(payload.Version, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-_+") == "" {
		result.Version = payload.Version
	}
	return
}

func (h health) hint(c computer) string {
	switch h.State {
	case "未连接", "超时":
		if c.local() {
			return "请先启动本机 IvyeaOps 服务，核对端口后再次检查。"
		}
		return "请确认电脑开机、服务已启动且网络可达，再次检查。"
	case "证书错误":
		return "请核对域名及 HTTPS 证书，确认可信后再连接。"
	case "重定向", "未识别":
		return "无法确认 IvyeaOps 服务，请核对工作台地址和登录网关。"
	case "受限":
		return "网络网关限制了检查。核对地址后，可尝试进入任务台登录。"
	case "":
		if c.local() {
			return "本机已启动服务可直接进入，连接其他电脑请选择「添加电脑」。"
		}
	}
	if c.local() {
		return "本机地址仅供这台电脑使用。连接手机请添加可达的 HTTPS 地址。"
	}
	return "连接手机时，请确保手机也能访问上面的 HTTPS 地址。"
}
func (h health) label() string {
	if h.State == "" {
		return "未检查"
	}
	return h.State
}
func (h health) detail() string {
	if h.Checked.IsZero() {
		if h.State == checking {
			return "正在检查服务连接…"
		}
		return "按 F5 检查服务连接"
	}
	s := h.Checked.Format("15:04:05")
	if h.State == online {
		s += fmt.Sprintf("   ·   %d ms", max(1, h.Delay.Milliseconds()))
		if h.Version != "" {
			s += "   ·   " + h.Version
		}
	}
	return s
}

// UI state stays on the window thread. Workers operate on an immutable copy,
// and a new address book generation makes old, late-arriving results harmless.
type reading struct {
	generation uint64
	origin     string
	h          health
}
type monitor struct {
	generation uint64
	cancel     context.CancelFunc
	states     map[string]health
	pending    int
}

func (m *monitor) stop() {
	if m.cancel != nil {
		m.cancel()
		m.cancel = nil
	}
	m.pending = 0
	m.generation++
}
func (m *monitor) accept(r reading) bool {
	if r.generation != m.generation || m.pending <= 0 || m.states[r.origin].State != checking {
		return false
	}
	m.states[r.origin] = r.h
	m.pending--
	return true
}

func (m *monitor) start(b *book, manual bool, transport http.RoundTripper, post func(context.Context, reading)) {
	m.stop()
	m.states = map[string]health{}
	// A synthetic first-run localhost row is only checked by an explicit refresh.
	raw, err := b.read()
	if err != nil || b.saved != sha256.Sum256(raw) || raw == nil && !manual {
		return
	}
	targets := make([]string, 0, len(b.entries))
	for _, c := range b.entries {
		targets = append(targets, c.Origin)
		m.states[c.Origin] = health{State: checking}
	}
	if len(targets) == 0 {
		return
	}
	ctx, cancel := context.WithCancel(context.Background())
	m.cancel = cancel
	m.pending = len(targets)
	generation := m.generation
	const workers = 4
	for i := 0; i < min(workers, len(targets)); i++ {
		go func(index int) {
			for ; index < len(targets) && ctx.Err() == nil; index += workers {
				origin := targets[index]
				h := probe(ctx, origin, transport)
				if ctx.Err() == nil {
					post(ctx, reading{generation, origin, h})
				}
			}
		}(i)
	}
}

func filterRows(entries []computer, query string) []int {
	query = strings.ToLower(strings.TrimSpace(query))
	var rows []int
	for i, c := range entries {
		if strings.Contains(strings.ToLower(c.Name+" "+c.Origin), query) {
			rows = append(rows, i)
		}
	}
	return rows
}
