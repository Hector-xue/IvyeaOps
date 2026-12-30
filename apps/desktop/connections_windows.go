//go:build windows

package main

import (
	"context"
	"unsafe"
)

const monitorMessage = 0x8001

var readings = make(chan reading, 128)

const shortcuts = "电脑列表\nCtrl+F  搜索电脑    Ctrl+N  添加电脑    F2  编辑\nF5  检查连接    Enter  进入任务台    Esc  取消或清空搜索\n\n工作台\nCtrl+Shift+K  切换电脑    Ctrl+Shift+M  管理电脑\nCtrl+PageUp / PageDown  上一台 / 下一台\nCtrl+1 到 6  任务台、Bot、收件箱、设备、连接手机、终端\nF5  刷新页面    F6  切换工具栏和页面焦点\n\nTab / Shift+Tab  切换焦点    F1  查看快捷键"

func healthColor(h health) (uintptr, uintptr) {
	switch h.State {
	case "":
		return paper, muted
	case checking:
		return tint, deepAccent
	case online:
		return 0xeff9ea, 0x517622
	default:
		return 0xe8f3ff, 0x235791
	}
}
func checkConnections(manual bool) {
	hwnd := ui.hwnd
	ui.monitor.start(ui.b, manual, direct, func(ctx context.Context, r reading) {
		select {
		case readings <- r:
			postMessage.Call(hwnd, monitorMessage, 0, 0)
		case <-ctx.Done():
		}
	})
	redrawConnections()
}
func receiveConnections() {
	updated := false
	for {
		select {
		case r := <-readings:
			if ui.monitor.accept(r) {
				updated = true
			}
		default:
			if updated {
				redrawConnections()
			}
			return
		}
	}
}
func redrawConnections() {
	invalidate.Call(ui.hwnd, 0, 0)
	invalidate.Call(ui.handles[listID], 0, 0)
}
func chooserChild(hwnd uintptr) bool {
	for _, c := range ui.controls {
		if c.hwnd == hwnd {
			return true
		}
	}
	return false
}
func chooserKey(m *message) bool {
	if m.id != 0x100 {
		return false
	}
	if m.wParam == 'A' && pressed(17) && (m.hwnd == ui.handles[addressID] || m.hwnd == ui.handles[filterID] || m.hwnd == ui.handles[nameID] || m.hwnd == ui.handles[originID]) {
		send.Call(m.hwnd, 0xb1, 0, ^uintptr(0))
		return true
	}
	if m.wParam == 0x70 {
		handle(helpID, 0)
		return true
	}
	if !ui.editing {
		if pressed(17) {
			switch m.wParam {
			case 'F':
				focus.Call(ui.handles[filterID])
				send.Call(ui.handles[filterID], 0xb1, 0, ^uintptr(0))
				return true
			case 'N':
				handle(addID, 0)
				return true
			}
		}
		switch m.wParam {
		case 0x71:
			handle(editID, 0)
			return true
		case 0x74:
			handle(refreshID, 0)
			return true
		case 0x2e:
			if m.hwnd == ui.handles[listID] {
				handle(removeID, 0)
				return true
			}
		case 0x28:
			if m.hwnd == ui.handles[filterID] && ui.selected >= 0 {
				focus.Call(ui.handles[listID])
				return true
			}
		}
	}
	switch m.wParam {
	case 27:
		if ui.editing {
			handle(cancelID, 0)
		} else {
			setText.Call(ui.handles[filterID], uintptr(unsafe.Pointer(wide(""))))
		}
		return true
	case 13:
		switch m.hwnd {
		case ui.handles[listID], ui.handles[filterID]:
			handle(consoleID, 0)
		case ui.handles[nameID]:
			focus.Call(ui.handles[originID])
		case ui.handles[addressID]:
			send.Call(m.hwnd, 0xb1, 0, ^uintptr(0))
		case ui.handles[originID]:
			handle(saveID, 0)
		default:
			send.Call(m.hwnd, 0xf5, 0, 0)
		}
		return true
	}
	return false
}
