// IvyeaOps Desktop keeps an origin-only address book. Profiles never cross origins.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/netip"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"unicode"
)

const appName = "IvyeaOps"
const localOrigin = "http://127.0.0.1:8001"

var routes = []struct{ title, path string }{
	{"任务台", "/console"},
	{"Bot 中控台", "/bots"},
	{"收件箱", "/inbox"},
	{"设备中心", "/devices"},
	{"连接手机", "/devices?pair=1"},
	{"终端", "/terminal"},
}

type computer struct {
	Name   string `json:"name"`
	Origin string `json:"origin"`
}

func localHost(host string) bool {
	return host == "localhost" || host == "127.0.0.1" || host == "::1"
}

// Keep the exact authority presented to the user. In particular, browsers interpret
// some numeric hostnames (octal, short or hex IPv4) differently from net/url.
func validHost(host string) bool {
	if addr, err := netip.ParseAddr(host); err == nil {
		return addr.String() == host && addr.Zone() == "" && !addr.Is4In6() && !addr.IsUnspecified() && !addr.IsMulticast()
	}
	if len(host) == 0 || len(host) > 253 {
		return false
	}
	parts := strings.Split(host, ".")
	last := parts[len(parts)-1]
	if strings.Trim(last, "0123456789") == "" || strings.HasPrefix(last, "0x") {
		return false
	}
	for _, part := range parts {
		if len(part) == 0 || len(part) > 63 || part[0] == '-' || part[len(part)-1] == '-' || strings.HasPrefix(part, "xn--") {
			return false
		}
		for _, c := range part {
			if !(c == '-' || 'a' <= c && c <= 'z' || '0' <= c && c <= '9') {
				return false
			}
		}
	}
	return true
}

func parseComputer(name, raw string) (computer, error) {
	name = strings.TrimSpace(name)
	if n := len([]rune(name)); n < 1 || n > 24 {
		return computer{}, errors.New("电脑名称需要 1 到 24 个字")
	}
	for _, c := range name {
		if !unicode.IsLetter(c) && !unicode.IsDigit(c) && !strings.ContainsRune(" -_.·()（）", c) {
			return computer{}, errors.New("名称请使用文字、数字、空格或常用分隔符")
		}
	}
	invalid := errors.New("请只填写工作台地址，如 https://ops.example.com 或 http://127.0.0.1:8001")
	raw = strings.Trim(raw, " ")
	if len(raw) > 320 || strings.ContainsAny(raw, "%@#\\") {
		return computer{}, invalid
	}
	for _, c := range raw {
		if c <= 32 || c >= 127 {
			return computer{}, invalid
		}
	}
	// Parse the path and query without lowercasing them. Only the supported device-center
	// links are recognized, and only the origin survives in the address book.
	u, err := url.Parse(raw)
	if err != nil || u.User != nil || u.Opaque != "" || u.ForceQuery || (u.Scheme != "https" && u.Scheme != "http") {
		return computer{}, invalid
	}
	if !(u.Path == "" || u.Path == "/" || u.Path == "/devices") || (u.RawQuery != "" && !(u.Path == "/devices" && (u.RawQuery == "pair=1" || u.RawQuery == "pair=1&alerts=1"))) {
		return computer{}, invalid
	}
	host := strings.ToLower(u.Hostname())
	if addr, e := netip.ParseAddr(host); e == nil && addr.Is6() && !addr.Is4In6() {
		host = addr.String()
	}
	if !validHost(host) || strings.HasSuffix(u.Host, ":") {
		return computer{}, invalid
	}
	if u.Scheme == "http" && !localHost(host) {
		return computer{}, errors.New("访问其他电脑请使用可达的 HTTPS 地址。本机可用 http://127.0.0.1:8001")
	}
	if strings.Contains(host, ":") {
		if !strings.HasPrefix(u.Host, "[") {
			return computer{}, invalid
		}
		host = "[" + host + "]"
	} else if strings.ContainsAny(u.Host, "[]") {
		return computer{}, invalid
	}
	p := u.Port()
	if p != "" {
		n, e := strconv.Atoi(p)
		if e != nil || n < 1 || n > 65535 || strconv.Itoa(n) != p {
			return computer{}, invalid
		}
		if !(u.Scheme == "http" && n == 80 || u.Scheme == "https" && n == 443) {
			host += ":" + p
		}
	}
	return computer{name, u.Scheme + "://" + host}, nil
}

func (h computer) local() bool {
	u, err := url.Parse(h.Origin)
	if err != nil {
		return false
	}
	host := u.Hostname()
	addr, _ := netip.ParseAddr(host)
	return localHost(host) || strings.HasSuffix(host, ".localhost") || addr.IsLoopback()
}

type book struct {
	dir     string
	entries []computer
	saved   [32]byte
}

func (b *book) read() ([]byte, error) {
	path := filepath.Join(b.dir, "computers.json")
	info, err := os.Lstat(path)
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil || !info.Mode().IsRegular() || info.Size() > 65536 {
		return nil, errors.New("无法读取电脑列表。请检查 " + path)
	}
	return os.ReadFile(path)
}

func validList(entries []computer) error {
	if entries == nil || len(entries) > 64 {
		return errors.New("请保留不超过 64 台电脑")
	}
	for i, c := range entries {
		if x, err := parseComputer(c.Name, c.Origin); err != nil || x != c {
			return errors.New("电脑列表中存在无效地址或名称")
		}
		for _, other := range entries[:i] {
			if other.Origin == c.Origin {
				return errors.New("这个工作台已在列表中")
			}
			if strings.EqualFold(other.Name, c.Name) {
				return errors.New("名称已存在。请换个容易区分的名称")
			}
		}
	}
	return nil
}

func openBook(dir string) (*book, error) {
	if !filepath.IsAbs(dir) {
		return nil, errors.New("无法定位本机用户资料目录")
	}
	b := &book{dir: dir}
	raw, err := b.read()
	if err != nil {
		return nil, err
	}
	if raw == nil {
		b.entries = []computer{{"这台电脑", localOrigin}}
	} else {
		dec := json.NewDecoder(bytes.NewReader(raw))
		dec.DisallowUnknownFields()
		if !json.Valid(raw) || dec.Decode(&b.entries) != nil || validList(b.entries) != nil {
			return nil, errors.New("电脑列表格式有误。旧文件已保留，请检查 " + filepath.Join(dir, "computers.json"))
		}
	}
	b.saved = sha256.Sum256(raw)
	return b, nil
}

func (b *book) commit(next []computer) error {
	if err := validList(next); err != nil {
		return err
	}
	if err := os.MkdirAll(b.dir, 0700); err != nil {
		return err
	}
	raw, err := json.MarshalIndent(next, "", "  ")
	if err != nil {
		return err
	}
	f, err := os.CreateTemp(b.dir, "computers-*.tmp")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = f.Write(raw); err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	prev, err := b.read()
	if err != nil {
		return err
	}
	if sha256.Sum256(prev) != b.saved {
		return errors.New("其他窗口已修改列表，请重新打开 IvyeaOps 后再操作")
	}
	if err = os.Rename(f.Name(), filepath.Join(b.dir, "computers.json")); err != nil {
		return err
	}
	b.saved = sha256.Sum256(raw)
	b.entries = next
	return nil
}

// The row shown before any save is a suggestion. Saving a different host
// must not silently enroll localhost in background requests.
func (b *book) suggested() bool { return b.saved == sha256.Sum256(nil) }

func (b *book) hasProfile(c computer) bool {
	for _, kind := range []string{"webview2", "edge", "chrome", "chromium"} {
		if st, err := os.Stat(c.profile(b.dir, kind)); err == nil && st.IsDir() {
			return true
		}
	}
	return false
}
func (b *book) reuseWarning(index int, name, origin string) string {
	c, err := parseComputer(name, origin)
	if err != nil || index >= 0 && b.entries[index].Origin == c.Origin || !b.hasProfile(c) {
		return ""
	}
	return "这台设备上已有 " + c.Origin + " 的本地资料。继续添加可能沿用上次登录，请确认属于自己的账号。"
}
func (c computer) removalText() string {
	return "移除「" + c.Name + "」的入口？\n" + c.Origin + "\n\n重新添加相同地址可能沿用上次登录。若要退出账号，请先在工作台侧栏底部的设置中选择「退出登录」，再关闭窗口。"
}

func (b *book) edit(index int, name, origin string) error {
	c, err := parseComputer(name, origin)
	if err != nil {
		return err
	}
	next := slices.Clone(b.entries)
	if index < 0 {
		if b.suggested() {
			next = nil
		}
		next = append(next, c)
	} else {
		next[index] = c
	}
	return b.commit(next)
}

func (b *book) remove(index int) error {
	return b.commit(slices.Delete(slices.Clone(b.entries), index, index+1))
}

func (b *book) pin(index int) error {
	next := slices.Clone(b.entries)
	copy(next[1:], b.entries[:index])
	next[0] = b.entries[index]
	return b.commit(next)
}

func dataDir() string {
	dir, err := os.UserConfigDir()
	if runtime.GOOS == "windows" {
		dir = os.Getenv("LOCALAPPDATA")
	}
	if dir == "" || err != nil {
		return ""
	}
	return filepath.Join(dir, "IvyeaOps Desktop")
}

type browser struct{ kind, path string }

func installedBrowsers() []browser {
	switch runtime.GOOS {
	case "windows":
		var choices []browser
		for _, app := range []struct{ kind, rel string }{
			{"edge", `Microsoft\Edge\Application\msedge.exe`},
			{"chrome", `Google\Chrome\Application\chrome.exe`},
		} {
			for _, key := range []string{"ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"} {
				if dir := os.Getenv(key); filepath.IsAbs(dir) {
					choices = append(choices, browser{app.kind, filepath.Join(dir, app.rel)})
				}
			}
		}
		return choices
	case "darwin":
		choices := []browser{{"chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"},
			{"edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"},
			{"chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"}}
		if home, err := os.UserHomeDir(); err == nil && filepath.IsAbs(home) {
			for _, candidate := range choices {
				choices = append(choices, browser{candidate.kind, filepath.Join(home, candidate.path)})
			}
		}
		return choices
	default:
		return []browser{{"chrome", "/usr/bin/google-chrome"}, {"chrome", "/usr/bin/google-chrome-stable"},
			{"edge", "/usr/bin/microsoft-edge"}, {"edge", "/usr/bin/microsoft-edge-stable"},
			{"chromium", "/usr/bin/chromium"}, {"chromium", "/usr/bin/chromium-browser"}, {"chromium", "/snap/bin/chromium"}}
	}
}

const pairRoute = 4

// Reflect the real page after sign-in, in-page navigation and phone setup.
// URL parameters must never become persistent address book entries.
func (c computer) routeFor(uri string) int {
	if !c.accepts(uri) {
		return -1
	}
	u, err := url.Parse(uri)
	if err != nil {
		return -1
	}
	if u.Path == "/devices" && u.Query().Get("pair") == "1" {
		return pairRoute
	}
	for i, r := range routes {
		if u.Path == r.path || strings.HasPrefix(u.Path, r.path+"/") {
			return i
		}
	}
	return -1
}

func desktopUA(raw string) string {
	if raw == "" || strings.Contains(raw, " IvyeaOpsDesktop/") {
		return raw
	}
	return raw + " IvyeaOpsDesktop/1.0"
}

func (h computer) target(route int) (string, error) {
	if c, err := parseComputer(h.Name, h.Origin); err != nil || c != h || route < 0 || route >= len(routes) {
		return "", errors.New("无效的工作台或入口")
	}
	if route == pairRoute && h.local() {
		return "", errors.New("手机无法直接使用本机回环地址。请添加手机可访问的 HTTPS 工作台地址，再选择连接手机")
	}
	return h.Origin + routes[route].path, nil
}

func (h computer) profile(dir, kind string) string {
	digest := sha256.Sum256([]byte(h.Origin))
	return filepath.Join(dir, "profiles", kind, fmt.Sprintf("%x", digest[:16]))
}

// Embedded views accept navigations within this exact origin only. Reject raw
// backslashes before parsing to avoid URL parser differences with Chromium.
func (h computer) accepts(raw string) bool {
	if strings.ContainsAny(raw, "\\\r\n\t\x00") {
		return false
	}
	u, err := url.Parse(raw)
	if err != nil || u.User != nil || u.Opaque != "" || u.Host == "" {
		return false
	}
	return u.Scheme+"://"+u.Host == h.Origin
}

func (h computer) args(dir, kind string, route int) ([]string, error) {
	target, err := h.target(route)
	if err != nil {
		return nil, err
	}
	return []string{"--user-data-dir=" + h.profile(dir, kind), "--no-first-run", "--no-default-browser-check", "--app=" + target}, nil
}

func (b *book) launch(index, route int) error {
	for _, app := range installedBrowsers() {
		if info, err := os.Stat(app.path); err != nil || !info.Mode().IsRegular() || runtime.GOOS != "windows" && info.Mode().Perm()&0111 == 0 {
			continue
		}
		args, err := b.entries[index].args(b.dir, app.kind, route)
		if err != nil {
			return err
		}
		// Never pass a URL through a shell, an OS protocol handler or an extension.
		cmd := exec.Command(app.path, args...)
		if err = cmd.Start(); err != nil {
			return err
		}
		if runtime.GOOS == "linux" {
			// Keep the terminal menu alive without accumulating exited browser helpers.
			go func() { _ = cmd.Wait() }()
			return nil
		}
		return cmd.Process.Release()
	}
	return errors.New("未找到可用浏览器。请安装 Chrome、Edge 或 Chromium，或在浏览器中手动打开 " + b.entries[index].Origin)
}
