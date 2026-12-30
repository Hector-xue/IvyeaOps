//go:build windows

package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

// Interface IDs and slot numbers below come from WebView2.h, not the order
// on the documentation website. We use the base interfaces unless noted.
const (
	environmentReady = "4e8a3389-c9d8-4bd2-b6b5-124fee6cc14d"
	controllerReady  = "6c4819f3-c9b7-4260-8127-c9f5bde7f68c"
	environment7     = "43c22296-3bbd-43a4-9c00-5c0df6dd29a2"
	settings4        = "cb56846c-4168-4d53-b04f-03b6d6796ff2"
	webView18        = "7a626017-28be-49b2-b865-3ba2b3522d90"
	starting         = "9adbe429-f36d-432b-9ddc-f8881fbd76e3"
	completed        = "d33a35bf-1c49-4f98-93ab-006e0533fe1c"
	sourceChanged    = "3c067f9f-5388-4772-8b48-79f7ef1ab37c"
	newWindow        = "d4c185fe-c81c-4989-97af-2d3fa7ab5651"
	externalScheme   = "74f712e0-8165-43a9-a13f-0cce597e75df"
	processFailed    = "79e0aea4-990b-42d9-aa1d-0fcc2e5bc7f1"
	accelerator      = "b29c7e28-fa79-41a8-8e44-65811c76dcb2"
	moveFocus        = "69035451-6dc7-4cb8-9bce-b2bd70ad289f"
)

func (v *workspace) embed() error {
	profile := v.host.profile(ui.b.dir, "webview2")
	if err := os.MkdirAll(profile, 0700); err != nil {
		return err
	}
	cb := callback(environmentReady, func(hr uintptr, env com) {
		if !v.alive() {
			return
		}
		if failed(hr) || env == 0 {
			v.fail(hr, runtimeHint)
			return
		}
		// An enterprise policy or an environment variable may override this folder.
		// Do not allow even the first navigation under another origin's profile.
		info := env.query(environment7)
		actual := info.text(15)
		info.release()
		if !strings.EqualFold(filepath.Clean(actual), filepath.Clean(profile)) {
			v.fail(0, "无法确认独立登录目录，请检查 WebView2 运行时及其用户目录策略。")
			return
		}
		ready := callback(controllerReady, v.attach)
		defer releaseHandler(ready)
		if result := env.call(3, v.hwnd, ready); failed(result) {
			v.fail(result, runtimeHint)
		}
	})
	defer releaseHandler(cb)
	hr, _, _ := syscall.SyscallN(createEnvironment, 0, uintptr(unsafe.Pointer(wide(profile))), 0, cb)
	if failed(hr) {
		return fmt.Errorf("内置工作台初始化失败 (0x%08X)。%s", uint32(hr), runtimeHint)
	}
	return nil
}
func (v *workspace) attach(hr uintptr, controller com) {
	if !v.alive() {
		if controller != 0 {
			controller.call(24)
		}
		return
	}
	if failed(hr) || controller == 0 {
		v.fail(hr, runtimeHint)
		return
	}
	controller.call(1) // retain beyond this callback
	v.controller = controller
	v.core = controller.object(25)
	if v.core == 0 || !v.secure() {
		v.fail(0, "无法启用独立工作台的访问保护。"+runtimeHint)
		return
	}
	v.resize()
	v.navigate(v.target)
}
func (v *workspace) closeView() {
	if v.controller != 0 {
		v.controller.call(24)
	} // Close releases all event handlers
	v.core.release()
	v.controller.release()
	v.controller, v.core = 0, 0
}

func (v *workspace) secure() bool {
	settings := v.core.object(3)
	defer settings.release()
	extended := settings.query(settings4)
	defer extended.release()
	modern := v.core.query(webView18)
	defer modern.release()
	if settings == 0 || extended == 0 || modern == 0 {
		return false
	}
	// Web messaging, status bar, DevTools and host objects. Script remains on
	// for the application. No injected scripts, bridge or credentials.
	for _, slot := range []int{6, 10, 12, 16} {
		if failed(settings.call(slot, 0)) {
			return false
		}
	}
	// Settings4 inherits Settings2's UA accessors. Keep the native browser
	// identity intact. This optional display hint grants no privileges.
	if raw := extended.text(21); raw != "" {
		if tagged := desktopUA(raw); raw != tagged {
			extended.call(22, uintptr(unsafe.Pointer(wide(tagged))))
		}
	}
	// Password autosave and general form autofill.
	if failed(extended.call(26, 0)) || failed(extended.call(28, 0)) {
		return false
	}
	return v.core.listen(7, starting, v.onNavigation) &&
		v.core.listen(17, starting, func(args com) {
			uri := args.text(3)
			if uri != "about:blank" && uri != "about:srcdoc" && !v.host.accepts(uri) {
				args.call(8, 1)
			}
		}) &&
		v.core.listen(44, newWindow, func(args com) {
			args.call(6, 1) // no implicit pop-up in the system browser
			uri := args.text(3)
			if v.host.accepts(uri) && args.number(8) == 1 {
				v.pending = uri
				v.post(actionFollow)
			} else {
				v.block()
			}
		}) &&
		modern.listen(117, externalScheme, func(args com) { args.call(7, 1); v.block() }) &&
		v.core.listen(11, sourceChanged, func(_ com) { v.syncLocation() }) &&
		v.core.listen(15, completed, func(args com) {
			if !v.alive() || v.broken {
				return
			}
			var completedID uint64
			if !failed(args.call(5, uintptr(unsafe.Pointer(&completedID)))) && completedID != v.navigationID {
				return
			}
			if args.number(3) == 1 {
				v.offline(false)
				v.note("")
				v.syncLocation()
			} else if args.number(4) != 14 && !v.blocked {
				v.offline(true)
				v.note("未能打开工作台，请检查网络后重试")
			}
		}) &&
		v.core.listen(25, processFailed, func(args com) {
			// Only browser/primary renderer exits are fatal to this window.
			if kind := args.number(3); kind == 0 || kind == 1 {
				v.fail(0, "工作台内核已退出，请重新打开当前电脑。")
			}
		}) &&
		v.controller.listen(19, accelerator, func(args com) {
			if args.number(3) != 0 {
				return
			}
			if action := workShortcut(uintptr(args.number(4))); action != 0 {
				args.call(8, 1)
				v.post(action)
			}
		}) &&
		v.controller.listen(13, moveFocus, func(args com) {
			args.call(5, 1)
			v.post(actionToolbar)
		})
}

func (v *workspace) onNavigation(args com) {
	if !v.alive() || v.broken || !v.host.accepts(args.text(3)) {
		args.call(8, 1)
		v.block()
		return
	}
	v.blocked = false
	args.call(9, uintptr(unsafe.Pointer(&v.navigationID)))
	v.target = args.text(3)
	v.note("正在连接…")
}
func (v *workspace) block() {
	v.blocked = true
	v.note("已拦截站外跳转或弹窗")
}
func (v *workspace) navigate(uri string) {
	if v.broken {
		return
	}
	if !v.host.accepts(uri) {
		v.block()
		return
	}
	v.target = uri
	v.setActive(uri)
	if v.core != 0 && failed(v.core.call(5, uintptr(unsafe.Pointer(wide(uri))))) {
		v.offline(true)
		v.note("无法打开，请重试")
	}
}
func (v *workspace) syncLocation() {
	if !v.alive() {
		return
	}
	uri := v.core.text(4)
	if !v.host.accepts(uri) {
		return
	}
	v.target = uri
	v.setActive(uri)
}
func (v *workspace) setActive(uri string) {
	v.active = v.host.routeFor(uri)
	for _, b := range v.actions {
		invalidate.Call(b, 0, 0)
	}
}

func (v *workspace) fail(hr uintptr, message string) {
	if !v.alive() || v.broken {
		return
	}
	v.broken = true
	if failed(hr) {
		message += fmt.Sprintf(" (0x%08X)", uint32(hr))
	}
	v.note(message)
	// WebView2 forbids nested message loops and modal windows inside callbacks.
	v.post(actionError)
}

func (v *workspace) openRoute(route int) error {
	if v.broken {
		return errors.New("请先关闭并重新打开此电脑的工作台")
	}
	uri, err := v.host.target(route)
	if err != nil {
		return err
	}
	if v.core == 0 || v.active != route || v.disconnected || route == pairRoute {
		v.navigate(uri)
	}
	if v.controller != 0 {
		v.controller.call(12, 0)
	}
	return nil
}
