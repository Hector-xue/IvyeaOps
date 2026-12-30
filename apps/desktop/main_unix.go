//go:build linux || darwin

package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"runtime"
	"strconv"
	"strings"
)

// macOS ships a native chooser. Only constant scripts are interpreted.
// Labels, machine names and addresses are passed as data in argv.
const chooseScript = `on run argv
    set idx to (item 2 of argv) as integer
    set choices to items 4 thru -1 of argv
    set preferred to item idx of choices
    set picked to choose from list choices with title "IvyeaOps" with prompt (item 1 of argv) default items {preferred} OK button name "选择" cancel button name (item 3 of argv)
    if picked is false then return "0"
    repeat with i from 1 to (count choices)
        if item i of choices is equal to item 1 of picked then return i as text
    end repeat
    return "0"
end run`
const askScript = `on run argv
    try
        set answer to display dialog (item 1 of argv) default answer (item 2 of argv) with title "IvyeaOps" buttons {"取消", "继续"} default button "继续" cancel button "取消"
        return text returned of answer
    on error number -128
        return ""
    end try
end run`
const informScript = `on run argv
   display dialog (item 1 of argv) with title "IvyeaOps" buttons {"知道了"} default button 1
end run`

func apple(script string, args ...string) (string, error) {
	cmd := exec.Command("/usr/bin/osascript", append([]string{"-e", script}, args...)...)
	result, err := cmd.Output()
	if err != nil {
		return "", fmt.Errorf("无法打开 macOS 选择窗口: %w", err)
	}
	return strings.TrimSuffix(string(result), "\n"), nil
}

var stdin = bufio.NewScanner(os.Stdin)

func menu(title string, choices []string) (int, error) {
	return pick(title, choices, 0, "返回")
}
func pick(title string, choices []string, preferred int, back string) (int, error) {
	if preferred < 0 || preferred >= len(choices) {
		preferred = 0
	}
	for {
		var value string
		if runtime.GOOS == "darwin" {
			raw, err := apple(chooseScript, append([]string{title, strconv.Itoa(preferred + 1), back}, choices...)...)
			if err != nil {
				return -1, err
			}
			value = raw
		} else {
			fmt.Println("\nIvyeaOps · " + title)
			for i, option := range choices {
				fmt.Printf("  %d  %s\n", i+1, option)
			}
			fmt.Printf("回车选择 %d  ·  0 %s  › ", preferred+1, back)
			if !stdin.Scan() {
				return -1, stdin.Err()
			}
			value = strings.TrimSpace(stdin.Text())
			if value == "" {
				return preferred, nil
			}
		}
		if n, err := strconv.Atoi(value); err == nil && n >= 0 && n <= len(choices) {
			return n - 1, nil
		}
		fmt.Printf("请输入 0 到 %d 之间的序号。\n", len(choices))
	}
}

func ask(prompt, current string) (string, error) {
	if runtime.GOOS == "darwin" {
		return apple(askScript, prompt, current)
	}
	if current != "" {
		fmt.Println("原值  " + current)
		fmt.Print(prompt + "（回车保留，0 取消）  ")
	} else {
		fmt.Print(prompt + "（留空取消）  ")
	}
	if !stdin.Scan() {
		return "", stdin.Err()
	}
	value := stdin.Text()
	if current != "" {
		if value == "0" {
			return "", nil
		}
		if value == "" {
			return current, nil
		}
	}
	return value, nil
}

func notify(err error) {
	inform(err.Error(), os.Stderr)
}
func inform(text string, out *os.File) {
	if runtime.GOOS == "darwin" {
		if _, e := apple(informScript, text); e == nil {
			return
		}
	}
	fmt.Fprintln(out, text)
}

func editForm(b *book, i int) error {
	var c computer
	if i >= 0 {
		c = b.entries[i]
	}
	name, err := ask("电脑名称", c.Name)
	if err != nil || name == "" {
		return err
	}
	origin, err := ask("工作台地址，例如 https://ops.example.com 或 http://127.0.0.1:8001", c.Origin)
	if err != nil || origin == "" {
		return err
	}
	if message := b.reuseWarning(i, name, origin); message != "" {
		picked, e := menu(message, []string{"取消添加", "继续添加"})
		if e != nil || picked != 1 {
			return e
		}
	}
	return b.edit(i, name, origin)
}

func choose(b *book) error {
	selected := 0
	for {
		var options []string
		for i, entry := range b.entries {
			label := entry.Name + "    " + entry.Origin
			if b.suggested() {
				label += "    ·  临时本机"
			} else if i == 0 {
				label += "    ·  首选"
			}
			options = append(options, label)
		}
		options = append(options, "＋  添加电脑")
		title := "选择电脑"
		if b.suggested() {
			title = "本机已启动服务可直接进入，连接其他电脑请选择添加"
		}
		i, err := pick(title, options, selected, "退出")
		if err != nil || i < 0 {
			return err
		}
		if i == len(b.entries) {
			before := b.saved
			if err = editForm(b, -1); err != nil {
				notify(err)
			} else if before != b.saved {
				selected = len(b.entries) - 1
			}
			continue
		}
		selected = i
		c := b.entries[i]
		options = nil
		for _, r := range routes {
			options = append(options, r.title)
		}
		pin := "设为首选"
		if b.suggested() {
			pin = "保存本机为首选"
		} else if i == 0 {
			pin = "已是首选"
		}
		options = append(options, pin, "编辑电脑", "移除入口", "检查连接", "切换电脑", "退出选择器")
		action, err := menu(c.Name+"    "+c.Origin, options)
		if err != nil {
			return err
		}
		switch action {
		case -1, len(routes) + 4:
			continue
		case len(routes):
			if i != 0 || b.suggested() {
				err = b.pin(i)
				if err == nil {
					selected = 0
				}
			}
		case len(routes) + 1:
			err = editForm(b, i)
		case len(routes) + 2:
			var ok int
			ok, err = menu(c.removalText(), []string{"保留", "确认移除"})
			if err == nil && ok == 1 {
				err = b.remove(i)
				if err == nil {
					selected = max(0, min(i, len(b.entries)-1))
				}
			}
		case len(routes) + 3:
			if runtime.GOOS == "linux" {
				fmt.Println("正在检查服务连接，最多等待 5 秒…")
			}
			h := probe(context.Background(), c.Origin, direct)
			inform(c.Name+"    "+h.label()+"    "+h.detail()+"\n"+h.hint(c), os.Stdout)
		case len(routes) + 5:
			return nil
		default:
			if action == pairRoute {
				if c.local() {
					notify(errors.New("手机不能直连本机地址。请返回电脑列表添加手机可达的 HTTPS 地址"))
					continue
				}
				ok, e := menu("手机也需要能打开 "+c.Origin, []string{"打开连接页", "返回"})
				if e != nil {
					return e
				}
				if ok != 0 {
					continue
				}
			}
			err = b.launch(i, action)
			if err == nil && runtime.GOOS == "darwin" {
				next, e := pick("已请求打开「"+c.Name+"」。退出选择器会保留浏览器窗口。", []string{"退出选择器", "继续选择电脑"}, 0, "关闭")
				if e != nil || next != 1 {
					return e
				}
			} else if err == nil {
				fmt.Printf("已请求打开「%s」· %s。可继续选择其他电脑，退出菜单不会关闭已打开的窗口。\n", c.Name, routes[action].title)
			}
		}
		if err != nil {
			notify(err)
		}
	}
}

func main() {
	b, err := openBook(dataDir())
	if err == nil {
		err = choose(b)
	}
	if err != nil {
		notify(err)
		os.Exit(1)
	}
}
