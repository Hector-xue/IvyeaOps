//go:build windows

package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"syscall"
	"unsafe"
)

// The native application exposes no HTTP server or JavaScript bridge. Use Windows
// controls for keyboard input, IME, screen-reader names and high DPI text.
var (
	user         = syscall.NewLazyDLL("user32.dll")
	gdi          = syscall.NewLazyDLL("gdi32.dll")
	kernel       = syscall.NewLazyDLL("kernel32.dll")
	send         = user.NewProc("SendMessageW")
	drawText     = user.NewProc("DrawTextW")
	show         = user.NewProc("ShowWindow")
	focus        = user.NewProc("SetFocus")
	enable       = user.NewProc("EnableWindow")
	createWindow = user.NewProc("CreateWindowExW")
	notice       = user.NewProc("MessageBoxW")
	defaultProc  = user.NewProc("DefWindowProcW")
	invalidate   = user.NewProc("InvalidateRect")
	setText      = user.NewProc("SetWindowTextW")
	getText      = user.NewProc("GetWindowTextW")
	beginPaint   = user.NewProc("BeginPaint")
	endPaint     = user.NewProc("EndPaint")
	stockObject  = gdi.NewProc("GetStockObject")
	selectObject = gdi.NewProc("SelectObject")
	setInk       = gdi.NewProc("SetTextColor")
	setBG        = gdi.NewProc("SetBkMode")
	penColor     = gdi.NewProc("SetDCPenColor")
	brushColor   = gdi.NewProc("SetDCBrushColor")
	rounded      = gdi.NewProc("RoundRect")
	saveDC       = gdi.NewProc("SaveDC")
	restoreDC    = gdi.NewProc("RestoreDC")
	drawFocus    = user.NewProc("DrawFocusRect")
)

type rect struct{ l, t, r, b int32 }
type windowClass struct {
	style                         uint32
	callback                      uintptr
	extra, windowExtra            int32
	instance, icon, cursor, brush uintptr
	menu, name                    *uint16
}
type message struct {
	hwnd           uintptr
	id             uint32
	wParam, lParam uintptr
	time           uint32
	x, y           int32
	private        uint32
}
type paintInfo struct {
	dc              uintptr
	erase           int32
	area            rect
	restore, update int32
	reserved        [32]byte
}
type drawItem struct {
	kind, id, index, action, state uint32
	hwnd, dc                       uintptr
	area                           rect
	data                           uintptr
}

const (
	listID = 101 + iota
	addID
	consoleID
	botID
	inboxID
	devicesID
	phoneID
	terminalID
	pinID
	editID
	removeID
	nameID
	originID
	saveID
	cancelID
	filterID
	refreshID
	helpID
	compatID
	addressID
)
const (
	// COLORREF uses BGR order.
	accent     = 0x2b4eed
	deepAccent = 0x183ccb
	tint       = 0xedf3ff
	white      = 0xffffff
	paper      = 0xf7f9fb
	ink        = 0x24211f
	muted      = 0x706c68
	border     = 0xe5e7eb
	danger     = 0x3135bd
	labelFont  = iota
	bodyFont
	boldFont
	titleFont
	headFont
)

type control struct {
	id         int
	text       string
	x, y, w, h int
	hwnd       uintptr
}

var ui struct {
	b               *book
	selected, edit  int
	editing, hidden bool
	rows            []int
	monitor         monitor
	hwnd, inst      uintptr
	dpi             int
	fonts           map[int]uintptr
	controls        []control
	handles         map[int]uintptr
}

func wide(s string) *uint16    { p, _ := syscall.UTF16PtrFromString(s); return p }
func px(v int) int32           { return int32((v*ui.dpi + 48) / 96) }
func dim(v int) uintptr        { return uintptr(px(v)) }
func area(x, y, w, h int) rect { return rect{px(x), px(y), px(x + w), px(y + h)} }
func popup(body string, flags uintptr) uintptr {
	r, _, _ := notice.Call(ui.hwnd, uintptr(unsafe.Pointer(wide(body))), uintptr(unsafe.Pointer(wide(appName))), flags)
	return r
}

func box(dc uintptr, r rect, fill, line uintptr, radius int) {
	pen, _, _ := stockObject.Call(19)
	brush, _, _ := stockObject.Call(18)
	selectObject.Call(dc, pen)
	selectObject.Call(dc, brush)
	penColor.Call(dc, line)
	brushColor.Call(dc, fill)
	rounded.Call(dc, uintptr(r.l), uintptr(r.t), uintptr(r.r), uintptr(r.b), dim(radius*2), dim(radius*2))
}

func printText(dc uintptr, r rect, s string, font int, color uintptr, center bool) {
	const singleLineCenter = 0x20 | 0x04 | 0x800 | 0x8000 // single line, vertical center, literal &, end ellipsis
	flags := uintptr(singleLineCenter)
	if center {
		flags |= 1
	}
	setBG.Call(dc, 1)
	selectObject.Call(dc, ui.fonts[font])
	setInk.Call(dc, color)
	drawText.Call(dc, uintptr(unsafe.Pointer(wide(s))), ^uintptr(0), uintptr(unsafe.Pointer(&r)), flags)
}

func drawControl(d *drawItem) {
	dc, r := d.dc, d.area
	saveDC.Call(dc)
	defer restoreDC.Call(dc, ^uintptr(0))
	if d.id == listID {
		box(dc, r, paper, paper, 0)
		if uint64(d.index) >= uint64(len(ui.rows)) {
			return
		}
		entry := ui.b.entries[ui.rows[d.index]]
		r.t += px(2)
		r.b -= px(2)
		r.r -= px(4)
		color := uintptr(muted)
		if d.state&1 != 0 {
			box(dc, r, white, border, 12)
			color = accent
			marker := rect{r.l + px(8), r.t + px(20), r.l + px(11), r.t + px(48)}
			box(dc, marker, accent, accent, 2)
		}
		// Monitor glyph and base.
		x, y := r.l+px(22), r.t+px(16)
		box(dc, rect{x, y, x + px(18), y + px(13)}, color, color, 2)
		box(dc, rect{x + px(2), y + px(2), x + px(16), y + px(11)}, white, white, 1)
		box(dc, rect{x + px(4), y + px(15), x + px(14), y + px(17)}, color, color, 1)
		printText(dc, rect{r.l + px(50), r.t + px(8), r.r - px(83), r.t + px(36)}, entry.Name, boldFont, ink, false)
		h := ui.monitor.states[entry.Origin]
		_, statusColor := healthColor(h)
		printText(dc, rect{r.r - px(78), r.t + px(8), r.r - px(8), r.t + px(36)}, h.label(), labelFont, statusColor, true)
		printText(dc, rect{r.l + px(22), r.t + px(34), r.r - px(12), r.b - px(6)}, entry.Origin, labelFont, muted, false)
	} else {
		outer, fill, line, color := uintptr(white), uintptr(white), uintptr(border), uintptr(ink)
		if d.id == addID || d.id == refreshID || d.id == helpID {
			outer = paper
		}
		if d.id == removeID {
			color = danger
		}
		if d.id == consoleID || d.id == saveID {
			fill, line, color = accent, accent, white
			if d.state&1 != 0 {
				fill, line = deepAccent, deepAccent
			}
		} else if d.state&1 != 0 {
			fill = tint
		}
		if d.state&4 != 0 {
			color = muted
			fill = paper
		}
		box(dc, r, outer, outer, 0)
		box(dc, r, fill, line, 10)
		var buf [96]uint16
		getText.Call(d.hwnd, uintptr(unsafe.Pointer(&buf[0])), uintptr(len(buf)))
		printText(dc, r, syscall.UTF16ToString(buf[:]), boldFont, color, true)
	}
	if d.state&16 != 0 && d.state&0x200 == 0 {
		r.l += px(4)
		r.t += px(4)
		r.b -= px(4)
		r.r -= px(4)
		drawFocus.Call(dc, uintptr(unsafe.Pointer(&r)))
	}
}

func paintWindow() {
	var p paintInfo
	dc, _, _ := beginPaint.Call(ui.hwnd, uintptr(unsafe.Pointer(&p)))
	defer endPaint.Call(ui.hwnd, uintptr(unsafe.Pointer(&p)))
	if ui.b == nil {
		return
	}
	label := func(x, y, w, h int, text string, font int, color uintptr) {
		printText(dc, area(x, y, w, h), text, font, color, false)
	}
	box(dc, area(0, 0, 900, 600), paper, paper, 0)
	box(dc, area(28, 26, 16, 16), accent, accent, 5)
	label(54, 13, 210, 40, appName, titleFont, ink)
	connected := 0
	for _, h := range ui.monitor.states {
		if h.State == online {
			connected++
		}
	}
	summary := fmt.Sprintf("%d 台在线    /    共 %d 台电脑", connected, len(ui.b.entries))
	if ui.monitor.pending > 0 {
		summary = fmt.Sprintf("正在检查 %d 台电脑…", ui.monitor.pending)
	} else if len(ui.monitor.states) == 0 {
		summary = "电脑列表仅保存在本机"
	}
	label(354, 16, 284, 34, summary, bodyFont, muted)
	label(26, 72, 260, 26, "搜索电脑名或地址    Ctrl+F", labelFont, muted)
	box(dc, area(310, 72, 566, 504), white, border, 18)
	if ui.editing {
		heading := "添加电脑"
		if ui.edit >= 0 {
			heading = "编辑电脑"
		}
		label(342, 103, 452, 44, heading, headFont, ink)
		label(342, 167, 460, 27, "电脑名称", bodyFont, muted)
		label(342, 263, 460, 27, "工作台地址", bodyFont, muted)
		label(342, 354, 496, 30, "远程示例    https://ops.example.com", bodyFont, muted)
		label(342, 384, 496, 30, "本机示例    http://127.0.0.1:8001", bodyFont, muted)
		label(342, 425, 506, 26, "可粘贴设备中心链接。保存后定期检查连接，请只添加可信地址。", labelFont, muted)
	} else if ui.selected >= 0 {
		c := ui.b.entries[ui.selected]
		h := ui.monitor.states[c.Origin]
		background, color := healthColor(h)
		box(dc, area(342, 101, 90, 27), background, background, 12)
		printText(dc, area(342, 101, 90, 27), h.label(), labelFont, color, true)
		label(446, 100, 398, 29, h.detail(), labelFont, muted)
		label(342, 140, 500, 43, c.Name, headFont, ink)
		label(342, 422, 506, 28, h.hint(c), labelFont, muted)
		box(dc, area(342, 466, 502, 1), border, border, 0)
	} else if len(ui.b.entries) == 0 {
		label(342, 195, 490, 40, "连接你的第一台电脑", headFont, ink)
		label(342, 252, 490, 28, "点击左侧的「添加电脑」，输入已启动的工作台地址。", bodyFont, muted)
		label(342, 284, 490, 28, "每台电脑独立登录。移除入口不会停止工作台。", bodyFont, muted)
	} else {
		label(342, 195, 490, 40, "没有匹配的电脑", headFont, ink)
		label(342, 252, 490, 28, "按 Esc 清除筛选，或添加一台新电脑。", bodyFont, muted)
	}
}

func input(id int) string {
	var buf [1024]uint16
	getText.Call(ui.handles[id], uintptr(unsafe.Pointer(&buf[0])), uintptr(len(buf)))
	return syscall.UTF16ToString(buf[:])
}

func refresh() {
	for _, c := range ui.controls {
		permanent := c.id == listID || c.id == addID || c.id == filterID || c.id == refreshID || c.id == helpID
		form := c.id >= nameID && c.id <= cancelID
		visible := permanent || ui.editing && form || !ui.editing && !form && ui.selected >= 0
		show.Call(c.hwnd, 5*boolInt(visible))
		if permanent {
			enable.Call(c.hwnd, boolInt(!ui.editing || c.id == helpID))
		}
	}
	if ui.selected >= 0 {
		caption := "设为首选"
		if ui.b.suggested() {
			caption = "保存本机"
		} else if ui.selected == 0 {
			caption = "已是首选"
		}
		setText.Call(ui.handles[pinID], uintptr(unsafe.Pointer(wide(caption))))
		enable.Call(ui.handles[pinID], boolInt(ui.selected != 0 || ui.b.suggested()))
		setText.Call(ui.handles[addressID], uintptr(unsafe.Pointer(wide(ui.b.entries[ui.selected].Origin))))
	}
	invalidate.Call(ui.hwnd, 0, 1)
}
func boolInt(x bool) uintptr {
	if x {
		return 1
	}
	return 0
}
func refilter(n int) {
	list := ui.handles[listID]
	send.Call(list, 0x184, 0, 0)
	ui.rows = filterRows(ui.b.entries, input(filterID))
	row := 0
	for j, i := range ui.rows {
		if i == n {
			row = j
		}
		c := ui.b.entries[i]
		send.Call(list, 0x180, 0, uintptr(unsafe.Pointer(wide(c.Name+"  "+c.Origin))))
	}
	ui.selected = -1
	if len(ui.rows) > 0 {
		ui.selected = ui.rows[row]
		send.Call(list, 0x186, uintptr(row), 0)
	}
	refresh()
}
func populate(n int) {
	ui.editing = false
	setText.Call(ui.handles[filterID], uintptr(unsafe.Pointer(wide(""))))
	refilter(n)
	checkConnections(false)
	if ui.selected >= 0 {
		focus.Call(ui.handles[listID])
	} else {
		focus.Call(ui.handles[addID])
	}
}
func handle(id, code int) {
	if id == filterID && code == 0x300 && !ui.editing && ui.handles[cancelID] != 0 {
		refilter(ui.selected)
		return
	}
	if id == listID && !ui.editing && (code == 1 || code == 2) {
		sel, _, _ := send.Call(ui.handles[listID], 0x188, 0, 0)
		if sel >= uintptr(len(ui.rows)) {
			return
		}
		ui.selected = ui.rows[sel]
		refresh()
		if code == 2 {
			handle(consoleID, 0)
		}
		return
	}
	if code != 0 {
		return
	}
	i := ui.selected
	var err error
	switch {
	case id == helpID:
		popup(shortcuts, 0x40)
	case ui.editing && id == cancelID:
		ui.editing = false
		refresh()
		focus.Call(ui.handles[addID])
	case ui.editing && id == saveID:
		name, address := input(nameID), input(originID)
		if warning := ui.b.reuseWarning(ui.edit, name, address); warning != "" && popup(warning, 0x131) != 1 {
			return
		}
		if ui.edit >= 0 && forOrigin(ui.b.entries[ui.edit].Origin) != nil {
			popup("请关闭此电脑的工作台窗口后再保存。", 0x40)
			return
		}
		err = ui.b.edit(ui.edit, name, address)
		if err == nil {
			n := ui.edit
			if n < 0 {
				n = len(ui.b.entries) - 1
			}
			populate(n)
		}
	case ui.editing:
		return
	case id == refreshID:
		checkConnections(true)
	case id == addID || id == editID && i >= 0:
		var entry computer
		ui.edit = -1
		if id == editID {
			if forOrigin(ui.b.entries[i].Origin) != nil {
				popup("请先关闭该电脑的工作台窗口，再编辑名称或地址。", 0x40)
				return
			}
			ui.edit = i
			entry = ui.b.entries[i]
		}
		ui.editing = true
		setText.Call(ui.handles[nameID], uintptr(unsafe.Pointer(wide(entry.Name))))
		setText.Call(ui.handles[originID], uintptr(unsafe.Pointer(wide(entry.Origin))))
		refresh()
		focus.Call(ui.handles[nameID])
	case i < 0:
		return
	case id == pinID:
		err = ui.b.pin(i)
		if err == nil {
			populate(0)
		}
	case id == removeID:
		if forOrigin(ui.b.entries[i].Origin) != nil {
			popup("请先关闭该电脑的工作台窗口，再移除入口。", 0x40)
			return
		}
		if popup(ui.b.entries[i].removalText(), 0x131) == 1 {
			err = ui.b.remove(i)
			if err == nil {
				populate(i)
			}
		}
	case id == compatID:
		if popup("在 Edge 或 Chrome 中打开此电脑的任务台？\n\n兼容窗口独立登录，浏览器负责管理跳转和站点权限。", 0x41) == 1 {
			err = ui.b.launch(i, 0)
		}
	case id >= consoleID && id <= terminalID:
		err = openWorkspace(ui.b.entries[i], id-consoleID)
	}
	if err != nil {
		popup(err.Error(), 0x30)
	}
}

func windowProc(hwnd, msg, w, l uintptr) uintptr {
	switch msg {
	case 0x2c: // WM_MEASUREITEM
		if w == listID {
			info := (*[5]uint32)(unsafe.Pointer(l))
			info[4] = uint32(px(72))
			return 1
		}
	case 0x2b: // WM_DRAWITEM
		drawControl((*drawItem)(unsafe.Pointer(l)))
		return 1
	case 0x111: // WM_COMMAND
		handle(int(w&65535), int(w>>16))
		return 0
	case 0x138: // WM_CTLCOLORSTATIC, including the read-only address
		if ui.handles[addressID] != 0 && l == ui.handles[addressID] {
			setInk.Call(w, muted)
			gdi.NewProc("SetBkColor").Call(w, white)
			br, _, _ := stockObject.Call(0)
			return br
		}
	case 0x134: // WM_CTLCOLORLISTBOX
		brushColor.Call(w, paper)
		br, _, _ := stockObject.Call(18)
		return br
	case 0x0f:
		paintWindow()
		return 0
	case 0x14:
		return 1
	case monitorMessage:
		receiveConnections()
		return 0
	case 0x113: // WM_TIMER
		if !ui.editing && !ui.b.suggested() && ui.monitor.pending == 0 {
			checkConnections(false)
		}
		return 0
	case 0x10: // close the chooser without destroying open workspaces
		if len(workspaces) > 0 {
			ui.hidden = true
			show.Call(hwnd, 0)
			return 0
		}
	case 2:
		ui.monitor.stop()
		user.NewProc("PostQuitMessage").Call(0)
		return 0
	}
	ret, _, _ := defaultProc.Call(hwnd, msg, w, l)
	return ret
}

func initControls() error {
	ui.fonts = make(map[int]uintptr)
	for _, f := range []struct{ id, size, weight int }{
		{labelFont, 13, 400}, {bodyFont, 15, 400}, {boldFont, 15, 600}, {titleFont, 23, 700}, {headFont, 26, 650},
	} {
		h, _, _ := gdi.NewProc("CreateFontW").Call(uintptr(-px(f.size)), 0, 0, 0, uintptr(f.weight), 0, 0, 0, 1, 0, 0, 5, 0, uintptr(unsafe.Pointer(wide("Microsoft YaHei UI"))))
		if h == 0 {
			return fmt.Errorf("无法创建工作台字体")
		}
		ui.fonts[f.id] = h
	}
	ui.controls = []control{
		{filterID, "", 24, 105, 264, 31, 0},
		{listID, "我的电脑", 20, 148, 278, 356, 0},
		{addID, "＋  添加电脑", 24, 525, 262, 45, 0},
		{addressID, "", 342, 186, 502, 27, 0},
		{consoleID, "进入任务台   →", 342, 230, 502, 52, 0},
		{botID, "Bot 中控台", 342, 295, 160, 48, 0},
		{inboxID, "收件箱", 513, 295, 160, 48, 0},
		{terminalID, "终端", 684, 295, 160, 48, 0},
		{devicesID, "设备中心", 342, 355, 245, 48, 0},
		{phoneID, "连接手机", 599, 355, 245, 48, 0},
		{pinID, "设为首选", 342, 497, 120, 41, 0},
		{compatID, "兼容窗口", 472, 497, 116, 41, 0},
		{editID, "编辑", 655, 497, 89, 41, 0},
		{removeID, "移除入口", 755, 497, 89, 41, 0},
		{refreshID, "刷新   F5", 654, 14, 102, 38, 0},
		{helpID, "快捷键   F1", 766, 14, 110, 38, 0},
		{nameID, "", 342, 201, 502, 38, 0},
		{originID, "", 342, 298, 502, 38, 0},
		{saveID, "保存", 654, 497, 190, 42, 0},
		{cancelID, "取消", 520, 497, 120, 42, 0},
	}
	ui.handles = make(map[int]uintptr)
	for i := range ui.controls {
		c := &ui.controls[i]
		const base = 0x40000000 | 0x00010000 // WS_CHILD | WS_TABSTOP
		cls, style, ext := "BUTTON", uintptr(base|0x0b), uintptr(0)
		switch c.id {
		case listID:
			cls = "LISTBOX"
			style = base | 0x00200000 | 1 | 0x10 | 0x40 | 0x100 // VSCROLL, NOTIFY, OWNERDRAWFIXED, HASSTRINGS, NOINTEGRALHEIGHT
		case addressID:
			cls = "EDIT"
			style = base | 0x80 | 0x800 // ES_AUTOHSCROLL | ES_READONLY, keyboard-selectable URL
		case nameID, originID, filterID:
			cls = "EDIT"
			style = base | 0x80
			ext = 0x200 // ES_AUTOHSCROLL, WS_EX_CLIENTEDGE
		}
		h, _, e := createWindow.Call(ext, uintptr(unsafe.Pointer(wide(cls))), uintptr(unsafe.Pointer(wide(c.text))), style,
			dim(c.x), dim(c.y), dim(c.w), dim(c.h), ui.hwnd, uintptr(c.id), ui.inst, 0)
		if h == 0 {
			return fmt.Errorf("创建操作控件失败: %v", e)
		}
		c.hwnd = h
		ui.handles[c.id] = h
		send.Call(h, 0x30, ui.fonts[bodyFont], 0)
		if c.id == filterID || c.id == nameID || c.id == originID {
			send.Call(h, 0xc5, 1000, 0) // EM_SETLIMITTEXT
			margin := dim(8)
			send.Call(h, 0xd3, 3, margin|margin<<16)
		}
	}
	return nil
}

func run() error {
	var err error
	ui.b, err = openBook(dataDir())
	if err != nil {
		return err
	}
	// Render at the current system DPI. Windows rescales the whole window on
	// another display; keep every native control and owner-drawn caption together.
	user.NewProc("SetProcessDPIAware").Call()
	dc, _, _ := user.NewProc("GetDC").Call(0)
	d, _, _ := gdi.NewProc("GetDeviceCaps").Call(dc, 88)
	user.NewProc("ReleaseDC").Call(0, dc)
	ui.dpi = max(96, int(d))
	var screen rect
	ok, _, _ := user.NewProc("SystemParametersInfoW").Call(48, 0, uintptr(unsafe.Pointer(&screen)), 0)
	if ok == 0 {
		screen = rect{0, 0, 1280, 720}
	}
	ui.dpi = min(ui.dpi, int((screen.r-screen.l)*96/926), int((screen.b-screen.t-48)*96/610))
	if ui.dpi < 48 {
		ui.dpi = 48
	}
	ui.inst, _, _ = kernel.NewProc("GetModuleHandleW").Call(0)
	cursor, _, _ := user.NewProc("LoadCursorW").Call(0, 32512)
	var icon uintptr
	if exe, err := os.Executable(); err == nil {
		ico := filepath.Join(filepath.Dir(exe), "IvyeaOps.ico")
		icon, _, _ = user.NewProc("LoadImageW").Call(0, uintptr(unsafe.Pointer(wide(ico))), 1, 0, 0, 0x50)
	}
	if icon == 0 {
		icon, _, _ = user.NewProc("LoadIconW").Call(0, 32512)
	}
	wc := windowClass{callback: syscall.NewCallback(windowProc), instance: ui.inst, icon: icon, cursor: cursor, name: wide("IvyeaOpsDesktop")}
	if atom, _, e := user.NewProc("RegisterClassW").Call(uintptr(unsafe.Pointer(&wc))); atom == 0 {
		return fmt.Errorf("注册工作台窗口失败: %v", e)
	}
	const style = 0x00ca0000 | 0x02000000 // WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN
	bounds := area(0, 0, 900, 600)
	user.NewProc("AdjustWindowRectEx").Call(uintptr(unsafe.Pointer(&bounds)), style, 0, 0)
	w, h := bounds.r-bounds.l, bounds.b-bounds.t
	x, y := screen.l+(screen.r-screen.l-w)/2, screen.t+(screen.b-screen.t-h)/2
	hwnd, _, e := createWindow.Call(0, uintptr(unsafe.Pointer(wc.name)), uintptr(unsafe.Pointer(wide(appName))), style,
		uintptr(x), uintptr(y), uintptr(w), uintptr(h), 0, 0, ui.inst, 0)
	if hwnd == 0 {
		return fmt.Errorf("打开工作台窗口失败: %v", e)
	}
	ui.hwnd = hwnd
	if err = registerWorkspace(wc); err != nil {
		return err
	}
	initHR, _, _ := ole.NewProc("CoInitializeEx").Call(0, 2)
	if failed(initHR) {
		return fmt.Errorf("初始化工作台组件失败 (0x%08X)", uint32(initHR))
	}
	defer ole.NewProc("CoUninitialize").Call()
	if err = initControls(); err != nil {
		return err
	}
	defer func() {
		for _, font := range ui.fonts {
			gdi.NewProc("DeleteObject").Call(font)
		}
	}()
	populate(0)
	user.NewProc("SetTimer").Call(hwnd, 1, 60000, 0)
	show.Call(hwnd, 5)
	user.NewProc("UpdateWindow").Call(hwnd)
	var m message
	read := user.NewProc("GetMessageW")
	dialog := user.NewProc("IsDialogMessageW")
	translate := user.NewProc("TranslateMessage")
	dispatch := user.NewProc("DispatchMessageW")
	for {
		n, _, e := read.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(n) < 0 {
			return fmt.Errorf("读取窗口消息失败: %v", e)
		}
		if n == 0 {
			return nil
		}
		if workKey(&m) {
			continue
		}
		if m.hwnd == hwnd || chooserChild(m.hwnd) {
			if chooserKey(&m) {
				continue
			}
			if used, _, _ := dialog.Call(hwnd, uintptr(unsafe.Pointer(&m))); used != 0 {
				continue
			}
		}
		translate.Call(uintptr(unsafe.Pointer(&m)))
		dispatch.Call(uintptr(unsafe.Pointer(&m)))
	}
}

func main() {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if err := run(); err != nil {
		popup(err.Error(), 0x10)
	}
}
