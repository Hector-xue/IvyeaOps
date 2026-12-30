//go:build windows

package main

import (
	"fmt"
	"syscall"
	"unsafe"
)

const (
	actionSwitch = 301 + iota
	actionBack
	actionRefresh
	actionToolbar
	actionFollow
	actionError
	actionNext
	actionPrevious
	actionManage
	actionHelp
	actionRoute = 320
	workMessage = 0x8002
)
const workspaceClass = "IvyeaOpsWorkspace"

var (
	workspaces    = map[uintptr]*workspace{}
	isIconic      = user.NewProc("IsIconic")
	postMessage   = user.NewProc("PostMessageW")
	clientRect    = user.NewProc("GetClientRect")
	destroyWindow = user.NewProc("DestroyWindow")
	setFront      = user.NewProc("SetForegroundWindow")
	getKey        = user.NewProc("GetKeyState")
)

type workspace struct {
	hwnd                          uintptr
	host                          computer
	actions                       map[int]uintptr
	core, controller              com
	active                        int
	target, pending, status       string
	broken, blocked, disconnected bool
	navigationID                  uint64
}

func registerWorkspace(base windowClass) error {
	base.callback = syscall.NewCallback(workProc)
	base.name = wide(workspaceClass)
	if atom, _, e := user.NewProc("RegisterClassW").Call(uintptr(unsafe.Pointer(&base))); atom == 0 {
		return e
	}
	return nil
}
func (v *workspace) alive() bool { return workspaces[v.hwnd] == v }
func (v *workspace) post(action int) {
	if v.alive() {
		postMessage.Call(v.hwnd, workMessage, uintptr(action), 0)
	}
}
func (v *workspace) note(message string) {
	if !v.alive() {
		return
	}
	v.status = message
	title := v.host.Name + "    ·    " + v.host.Origin + "    —    " + appName
	if message != "" {
		title = message + "    —    " + title
	}
	setText.Call(v.hwnd, uintptr(unsafe.Pointer(wide(title))))
	invalidate.Call(v.hwnd, 0, 0)
}
func bringForward(hwnd uintptr) {
	if minimized, _, _ := isIconic.Call(hwnd); minimized != 0 {
		show.Call(hwnd, 9)
	} else {
		show.Call(hwnd, 5)
	}
	setFront.Call(hwnd)
}
func forOrigin(origin string) *workspace {
	for _, v := range workspaces {
		if v.host.Origin == origin {
			return v
		}
	}
	return nil
}
func openWorkspace(c computer, route int) error {
	if v := forOrigin(c.Origin); v != nil {
		bringForward(v.hwnd)
		if route < 0 {
			return nil
		} // switching machines preserves the other window's task and draft
		return v.openRoute(route)
	}
	if route < 0 {
		route = 0
	}
	uri, err := c.target(route)
	if err != nil {
		return err
	}
	if err = loadRuntime(); err != nil {
		return err
	}
	const style = 0x00cf0000 | 0x02000000 // resizable overlapped window, clip children
	var screen rect
	if ok, _, _ := user.NewProc("SystemParametersInfoW").Call(48, 0, uintptr(unsafe.Pointer(&screen)), 0); ok == 0 {
		screen = rect{0, 0, 1280, 720}
	}
	w, h := min(px(1440), (screen.r-screen.l)*95/100), min(px(980), (screen.b-screen.t)*94/100)
	x, y := screen.l+(screen.r-screen.l-w)/2, screen.t+(screen.b-screen.t-h)/2
	hwnd, _, e := createWindow.Call(0, uintptr(unsafe.Pointer(wide(workspaceClass))), uintptr(unsafe.Pointer(wide(appName))), style, uintptr(x), uintptr(y), uintptr(w), uintptr(h), 0, 0, ui.inst, 0)
	if hwnd == 0 {
		return e
	}
	v := &workspace{hwnd: hwnd, host: c, actions: map[int]uintptr{}, active: route, target: uri}
	workspaces[hwnd] = v
	v.note("正在打开工作台…")
	for _, id := range toolbarOrder() {
		handle, _, err := createWindow.Call(0, uintptr(unsafe.Pointer(wide("BUTTON"))), uintptr(unsafe.Pointer(wide(v.caption(id)))), 0x5001000b, 0, 0, 0, 0, hwnd, uintptr(id), ui.inst, 0)
		if handle == 0 {
			destroyWindow.Call(hwnd)
			return err
		}
		v.actions[id] = handle
		send.Call(handle, 0x30, ui.fonts[bodyFont], 0)
	}
	v.resize()
	bringForward(hwnd)
	if err := v.embed(); err != nil {
		destroyWindow.Call(hwnd)
		return err
	}
	return nil
}

func toolbarOrder() []int {
	ids := []int{actionSwitch, actionBack}
	for i := range routes {
		ids = append(ids, actionRoute+i)
	}
	return append(ids, actionRefresh)
}
func (v *workspace) caption(id int) string {
	switch id {
	case actionSwitch:
		return v.host.Name + "   ▾"
	case actionBack:
		return "返回"
	case actionRefresh:
		if v.disconnected {
			return "重试"
		}
		return "刷新"
	case actionRoute + 1:
		return "Bot"
	case actionRoute + 3:
		return "设备"
	case actionRoute + 4:
		return "连手机"
	}
	return routes[id-actionRoute].title
}

func (v *workspace) offline(value bool) {
	if v.disconnected == value {
		return
	}
	v.disconnected = value
	setText.Call(v.actions[actionRefresh], uintptr(unsafe.Pointer(wide(v.caption(actionRefresh)))))
	invalidate.Call(v.actions[actionRefresh], 0, 1)
	v.resize()
}
func (v *workspace) resize() {
	var r rect
	clientRect.Call(v.hwnd, uintptr(unsafe.Pointer(&r)))
	minimized, _, _ := isIconic.Call(v.hwnd)
	visible := minimized == 0 && r.b > px(60)
	if v.controller != 0 {
		v.controller.call(4, boolInt(visible && !v.disconnected))
	}
	if !visible {
		return
	}
	x := px(10)
	gap := px(4)
	hostWidth := min(px(228), r.r/4)
	width := min(px(94), (r.r-px(20)-hostWidth)/8-gap)
	for _, id := range toolbarOrder() {
		w := width
		if id == actionSwitch {
			w = hostWidth
		}
		if id == actionRefresh {
			x = r.r - px(10) - w
		}
		if h := v.actions[id]; h != 0 {
			user.NewProc("MoveWindow").Call(h, uintptr(x), dim(9), uintptr(max(1, w)), dim(38), 1)
		}
		x += w + gap
	}
	if v.controller != 0 {
		r.t = px(56)
		v.controller.call(6, uintptr(unsafe.Pointer(&r))) // put_Bounds, x64 RECT
	}
}
func (v *workspace) paint() {
	var p paintInfo
	dc, _, _ := beginPaint.Call(v.hwnd, uintptr(unsafe.Pointer(&p)))
	defer endPaint.Call(v.hwnd, uintptr(unsafe.Pointer(&p)))
	var r rect
	clientRect.Call(v.hwnd, uintptr(unsafe.Pointer(&r)))
	box(dc, r, paper, paper, 0)
	box(dc, rect{0, px(55), r.r, px(56)}, border, border, 0)
	if v.disconnected {
		mid := r.b / 2
		box(dc, rect{r.r/2 - px(310), mid - px(82), r.r/2 + px(310), mid + px(122)}, white, border, 18)
		line := func(offset int, s string, font int, color uintptr) {
			printText(dc, rect{r.r/2 - px(286), mid + px(offset), r.r/2 + px(286), mid + px(offset+34)}, s, font, color, true)
		}
		line(-58, v.host.Name, titleFont, ink)
		line(-17, v.host.Origin, bodyFont, muted)
		line(26, v.status, boldFont, deepAccent)
		hint := "恢复网络后按 F5 重试，或点击左上角切换电脑。"
		if v.host.local() {
			hint = "请启动本机服务并核对端口，按 F5 重试。"
		}
		line(61, hint, bodyFont, muted)
	} else if v.controller == 0 {
		printText(dc, rect{px(22), r.b/2 - px(60), r.r - px(22), r.b / 2}, v.host.Name, headFont, ink, true)
		printText(dc, rect{px(22), r.b / 2, r.r - px(22), r.b/2 + px(38)}, v.status, bodyFont, muted, true)
	}
}
func (v *workspace) draw(d *drawItem) {
	id := int(d.id)
	r, dc := d.area, d.dc
	saveDC.Call(dc)
	defer restoreDC.Call(dc, ^uintptr(0))
	bg, fg := uintptr(paper), uintptr(muted)
	if id == actionRefresh && v.disconnected {
		bg, fg = accent, white
	} else if id == actionSwitch {
		bg, fg = ink, white
	} else if id == actionRoute+v.active && v.active >= 0 || d.state&1 != 0 {
		bg, fg = tint, deepAccent
	}
	box(dc, r, paper, paper, 0)
	box(dc, r, bg, bg, 9)
	r.l += px(5)
	r.r -= px(5)
	printText(dc, r, v.caption(id), boldFont, fg, true)
	if d.state&16 != 0 && d.state&0x200 == 0 {
		drawFocus.Call(dc, uintptr(unsafe.Pointer(&r)))
	}
}

func (v *workspace) machines() {
	menu, _, _ := user.NewProc("CreatePopupMenu").Call()
	if menu == 0 {
		return
	}
	defer user.NewProc("DestroyMenu").Call(menu)
	appendMenu := user.NewProc("AppendMenuW")
	items := append([]computer(nil), ui.b.entries...)
	for i, c := range items {
		title := fmt.Sprintf("%s    ·    %s    ·    %s", c.Name, ui.monitor.states[c.Origin].label(), c.Origin)
		appendMenu.Call(menu, 8*boolInt(c.Origin == v.host.Origin), uintptr(i+1), uintptr(unsafe.Pointer(wide(title))))
	}
	if len(items) > 0 {
		appendMenu.Call(menu, 0x800, 0, 0)
	}
	appendMenu.Call(menu, 0, actionManage, uintptr(unsafe.Pointer(wide("管理电脑    Ctrl+Shift+M"))))
	appendMenu.Call(menu, 0, actionHelp, uintptr(unsafe.Pointer(wide("快捷键    F1"))))
	var r rect
	user.NewProc("GetWindowRect").Call(v.actions[actionSwitch], uintptr(unsafe.Pointer(&r)))
	choice, _, _ := user.NewProc("TrackPopupMenu").Call(menu, 0x102, uintptr(r.l), uintptr(r.b), 0, v.hwnd, 0)
	if choice >= 1 && choice <= uintptr(len(items)) {
		if err := openWorkspace(items[choice-1], -1); err != nil {
			v.alert(err.Error())
		}
	} else if choice == actionManage || choice == actionHelp {
		v.dispatch(int(choice))
	}
}
func (v *workspace) alert(body string) {
	notice.Call(v.hwnd, uintptr(unsafe.Pointer(wide(body))), uintptr(unsafe.Pointer(wide(appName))), 0x40)
}
func (v *workspace) dispatch(action int) {
	switch action {
	case actionSwitch:
		v.machines()
	case actionManage:
		ui.hidden = false
		bringForward(ui.hwnd)
	case actionHelp:
		v.alert(shortcuts)
	case actionToolbar:
		focus.Call(v.actions[actionSwitch])
	case actionBack:
		if v.core.number(38) == 1 {
			v.core.call(40)
		}
	case actionRefresh:
		if v.disconnected {
			v.navigate(v.target)
		} else if v.core != 0 {
			v.core.call(31)
		}
	case actionError:
		v.alert(v.status)
		destroyWindow.Call(v.hwnd)
	case actionFollow:
		if v.pending != "" {
			uri := v.pending
			v.pending = ""
			v.navigate(uri)
		}
	case actionNext, actionPrevious:
		entries := ui.b.entries
		for i, c := range entries {
			if c.Origin != v.host.Origin {
				continue
			}
			if action == actionPrevious {
				i += len(entries) - 1
			} else {
				i++
			}
			if err := openWorkspace(entries[i%len(entries)], -1); err != nil {
				v.alert(err.Error())
			}
			return
		}
	default:
		if action >= actionRoute && action < actionRoute+len(routes) {
			if err := v.openRoute(action - actionRoute); err != nil {
				v.alert(err.Error())
			}
		}
	}
}
func pressed(key uintptr) bool {
	state, _, _ := getKey.Call(key)
	return state&0x8000 != 0
}
func workShortcut(key uintptr) int {
	switch key {
	case 0x70:
		return actionHelp // F1
	case 0x74:
		return actionRefresh
	case 0x75:
		return actionToolbar
	}
	if pressed(17) {
		switch {
		case key >= '1' && key < '1'+uintptr(len(routes)):
			return actionRoute + int(key-'1')
		case key == 0x21:
			return actionPrevious
		case key == 0x22:
			return actionNext
		case key == 'M' && pressed(16):
			return actionManage
		case key == 'K' && pressed(16):
			return actionSwitch
		}
	}
	return 0
}

// The chooser uses IsDialogMessage for tab order. Never route a WebView's
// keystrokes through the chooser (especially Enter, Esc and terminal input).
func workKey(m *message) bool {
	if m.id != 0x100 {
		return false
	}
	for _, v := range workspaces {
		for i, id := range toolbarOrder() {
			if v.actions[id] != m.hwnd {
				continue
			}
			switch m.wParam {
			case 13:
				v.dispatch(id)
			case 9:
				if pressed(16) {
					i--
				} else {
					i++
				}
				if i >= 0 && i < len(v.actions) {
					focus.Call(v.actions[toolbarOrder()[i]])
				} else {
					v.controller.call(12, 0)
				}
			case 27, 0x75:
				v.controller.call(12, 0)
			default:
				if action := workShortcut(m.wParam); action != 0 {
					v.dispatch(action)
				} else {
					return false
				}
			}
			return true
		}
	}
	return false
}

func workProc(hwnd, msg, w, l uintptr) uintptr {
	v := workspaces[hwnd]
	if msg == 0x24 { // WM_GETMINMAXINFO
		info := (*[10]int32)(unsafe.Pointer(l))
		info[6], info[7] = px(720), px(440)
		return 0
	}
	if v != nil {
		switch msg {
		case 0x0f:
			v.paint()
			return 0
		case 0x14:
			return 1
		case 0x2b:
			v.draw((*drawItem)(unsafe.Pointer(l)))
			return 1
		case 0x111:
			if w>>16 == 0 {
				v.dispatch(int(w & 65535))
			}
			return 0
		case workMessage:
			v.dispatch(int(w))
			return 0
		case 5:
			v.resize()
			return 0
		case 3:
			if v.controller != 0 {
				v.controller.call(23)
			}
			return 0
		case 2:
			delete(workspaces, hwnd)
			v.closeView()
			if len(workspaces) == 0 && ui.hidden {
				destroyWindow.Call(ui.hwnd)
			}
			return 0
		}
	}
	result, _, _ := defaultProc.Call(hwnd, msg, w, l)
	return result
}
