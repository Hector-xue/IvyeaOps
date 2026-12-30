//go:build windows

package main

// Minimal native COM bindings for the Microsoft WebView2 SDK 1.0.3405.78.
// The packaged target is Windows x64 (RECT is passed indirectly). WebView2
// object calls and Invoke callbacks run on the locked STA UI thread.

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"unsafe"
)

const loaderHash = "ae26d6ef7c8f6b533585ead76318b6cbf8efad708064953a312dd97f4761ba45"
const runtimeHint = "请安装或更新 Microsoft Edge WebView2 Evergreen 运行时。也可在电脑列表选择「兼容窗口」。"

var (
	ole               = syscall.NewLazyDLL("ole32.dll")
	freeCOM           = ole.NewProc("CoTaskMemFree")
	createEnvironment uintptr
)

func loadRuntime() error {
	if createEnvironment != 0 {
		return nil
	}
	if runtime.GOARCH != "amd64" {
		return errors.New("内置工作台需要 Windows x64 版本")
	}
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	path := filepath.Join(filepath.Dir(exe), "WebView2Loader.dll")
	// Keep a read-only share lock between hash verification and LoadLibrary.
	handle, err := syscall.CreateFile(wide(path), syscall.GENERIC_READ, syscall.FILE_SHARE_READ, nil, syscall.OPEN_EXISTING, syscall.FILE_ATTRIBUTE_NORMAL, 0)
	if err != nil {
		return errors.New("缺少 WebView2Loader.dll，请完整解压 Windows 安装包后重试")
	}
	f := os.NewFile(uintptr(handle), path)
	defer f.Close()
	digest := sha256.New()
	if _, err = io.Copy(digest, io.LimitReader(f, 2<<20)); err != nil || fmt.Sprintf("%x", digest.Sum(nil)) != loaderHash {
		return errors.New("WebView2Loader.dll 校验失败，请重新解压原始安装包")
	}
	lib, _, _ := kernel.NewProc("LoadLibraryExW").Call(uintptr(unsafe.Pointer(wide(path))), 0, 0x800) // system32 dependencies
	if lib == 0 {
		return errors.New("无法加载 WebView2Loader.dll，请检查系统版本和程序文件")
	}
	proc, e := syscall.GetProcAddress(syscall.Handle(lib), "CreateCoreWebView2EnvironmentWithOptions")
	if e != nil {
		syscall.FreeLibrary(syscall.Handle(lib))
		return e
	}
	createEnvironment = proc
	return nil
}

type com uintptr

func failed(hr uintptr) bool { return int32(hr) < 0 }

// Keep pointers passed as uintptr alive and off the moving Go stack for the
// entire native call, including any synchronous re-entrant callbacks.
//
//go:uintptrescapes
func (p com) call(slot int, args ...uintptr) uintptr {
	if p == 0 {
		return 0x80004003
	}
	table := *(*uintptr)(unsafe.Pointer(p))
	method := *(*uintptr)(unsafe.Pointer(table + uintptr(slot)*unsafe.Sizeof(table)))
	hr, _, _ := syscall.SyscallN(method, append([]uintptr{uintptr(p)}, args...)...)
	return hr
}
func (p com) release() {
	if p != 0 {
		p.call(2)
	}
}
func (p com) object(slot int) com {
	var out com
	if failed(p.call(slot, uintptr(unsafe.Pointer(&out)))) {
		return 0
	}
	return out
}
func (p com) text(slot int) string {
	var value *uint16
	if failed(p.call(slot, uintptr(unsafe.Pointer(&value)))) || value == nil {
		return ""
	}
	defer freeCOM.Call(uintptr(unsafe.Pointer(value)))
	length, _, _ := kernel.NewProc("lstrlenW").Call(uintptr(unsafe.Pointer(value)))
	if length > 65536 {
		return ""
	}
	return syscall.UTF16ToString(unsafe.Slice(value, int(length)))
}
func (p com) number(slot int) int32 {
	var out int32
	if failed(p.call(slot, uintptr(unsafe.Pointer(&out)))) {
		return -1
	}
	return out
}
func guid(id string) syscall.GUID {
	var result syscall.GUID
	hr, _, _ := ole.NewProc("CLSIDFromString").Call(uintptr(unsafe.Pointer(wide("{"+id+"}"))), uintptr(unsafe.Pointer(&result)))
	if failed(hr) {
		panic("invalid WebView2 interface ID")
	}
	return result
}
func (p com) query(id string) com {
	iid := guid(id)
	var out com
	if failed(p.call(0, uintptr(unsafe.Pointer(&iid)), uintptr(unsafe.Pointer(&out)))) {
		return 0
	}
	return out
}

// One vtable for all two-argument WebView2 delegates. Native code retains only
// a pinned pointer-sized object, never closures or other Go-managed pointers.
// QueryInterface must reject unrelated interfaces such as IAgileObject.
type handler struct {
	refs   uint32
	iid    syscall.GUID
	pin    runtime.Pinner
	invoke func(uintptr, com)
}

var (
	callbackLock  sync.Mutex
	handlers      = map[uintptr]*handler{}
	callbackTable [4]uintptr
	iidUnknown    = syscall.GUID{Data4: [8]byte{0xc0, 0, 0, 0, 0, 0, 0, 0x46}}
)

func init() {
	callbackTable = [4]uintptr{syscall.NewCallback(queryHandler), syscall.NewCallback(retainHandler), syscall.NewCallback(releaseHandler), syscall.NewCallback(invokeHandler)}
}
func callback(id string, invoke func(uintptr, com)) uintptr {
	h := &handler{refs: 1, iid: guid(id), invoke: invoke}
	object := new(uintptr)
	*object = uintptr(unsafe.Pointer(&callbackTable[0]))
	h.pin.Pin(object)
	key := uintptr(unsafe.Pointer(object))
	callbackLock.Lock()
	handlers[key] = h
	callbackLock.Unlock()
	return key
}
func queryHandler(key, id, out uintptr) uintptr {
	if id == 0 || out == 0 {
		return 0x80004003
	}
	callbackLock.Lock()
	defer callbackLock.Unlock()
	ptr := (*uintptr)(unsafe.Pointer(out))
	*ptr = 0
	iid := *(*syscall.GUID)(unsafe.Pointer(id))
	h := handlers[key]
	if h == nil || iid != iidUnknown && iid != h.iid {
		return 0x80004002
	}
	h.refs++
	*ptr = key
	return 0
}
func retainHandler(key uintptr) uintptr {
	callbackLock.Lock()
	defer callbackLock.Unlock()
	h := handlers[key]
	if h == nil {
		return 0
	}
	h.refs++
	return uintptr(h.refs)
}
func releaseHandler(key uintptr) uintptr {
	callbackLock.Lock()
	defer callbackLock.Unlock()
	h := handlers[key]
	if h == nil {
		return 0
	}
	h.refs--
	if h.refs == 0 {
		delete(handlers, key)
		h.pin.Unpin()
	}
	return uintptr(h.refs)
}
func invokeHandler(key, first, second uintptr) uintptr {
	callbackLock.Lock()
	h := handlers[key]
	callbackLock.Unlock()
	if h == nil {
		return 0x80004003
	}
	h.invoke(first, com(second))
	return 0
}
func (p com) listen(slot int, id string, run func(com)) bool {
	cb := callback(id, func(_ uintptr, args com) { run(args) })
	defer releaseHandler(cb)
	var token int64
	return !failed(p.call(slot, cb, uintptr(unsafe.Pointer(&token))))
}
