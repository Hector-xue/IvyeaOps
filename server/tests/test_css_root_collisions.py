"""守卫：两个组件用了同一个根类名。

2026-12-15 维护者问「我的店铺 → 广告 → 优化建议 → AI 分析右侧怎么留白那么多」：
「优化建议 · AI 分析」的根是 `.lxa { display: grid; 两栏 }`，12-03 加的「多个领星账号」设置也用 `.lxa`
（`display: flex; 竖排`），后者在文件里靠后、把前者压成了一列；`.lxa-form` 同样撞了（表单成了灰盒子）。
12-08 那次「删必然被覆盖的死声明」又把已经不起作用的 `display: grid` 删了 —— 判断没错，但把撞名藏得更深。

这里查的是撞名最直接的症状：同一个单类名选择器（`.foo`，不在 @media 等里面）在样式里定义了不止一处，
而且给的 display 不一样。同一个组件分层写（基础层 + 主题层）的放进 ALLOWED 并写明原因。
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

STYLES = Path(__file__).resolve().parents[2] / "client" / "src" / "styles"

#: 同一个组件在两层样式里各写了一次，不是两个组件撞名
ALLOWED = {
    "confirm-icon-ring": "确认弹窗的图标圈：workbench.css 基础层用 flex 居中，refine.css 精装层改 grid 居中，同一个元素",
}


def _top_level_rules(css: str):
    """(选择器, 声明体, 行号)：只要不在任何 at-rule 里面的规则。够用的小解析器（样式里没有嵌套规则）。"""
    css = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), css, flags=re.S)
    stack: list[str] = []
    prelude_start = 0
    i = 0
    out = []
    while i < len(css):
        ch = css[i]
        if ch == "{":
            prelude = css[prelude_start:i].strip()
            kind = "at" if prelude.startswith("@") else "rule"
            if kind == "rule" and "at" not in stack:
                depth, j = 1, i + 1
                while j < len(css) and depth:
                    depth += {"{": 1, "}": -1}.get(css[j], 0)
                    j += 1
                out.append((prelude, css[i + 1:j - 1], css.count("\n", 0, i) + 1))
                i = j
                prelude_start = j
                continue
            stack.append(kind)
            prelude_start = i + 1
        elif ch == "}":
            if stack:
                stack.pop()
            prelude_start = i + 1
        elif ch == ";" and not stack:
            prelude_start = i + 1
        i += 1
    return out


def _split_selectors(prelude: str) -> list[str]:
    """按顶层逗号拆选择器列表：`:is(.a, .b)` 括号里的逗号不拆。"""
    out, depth, cur = [], 0, ""
    for ch in prelude:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [x.strip() for x in out + [cur] if x.strip()]


def _displays():
    seen: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for f in sorted(STYLES.glob("*.css")):
        for prelude, body, line in _top_level_rules(f.read_text(encoding="utf-8")):
            m = re.search(r"(?:^|;)\s*display\s*:\s*([^;!]+)", body)
            if not m:
                continue
            for sel in _split_selectors(prelude):
                if re.fullmatch(r"\.[A-Za-z][\w-]*", sel):
                    seen[sel[1:]].append((f"{f.name}:{line}", m.group(1).strip()))
    return seen


def test_no_two_components_share_a_root_class():
    bad = []
    for cls, uses in _displays().items():
        if cls in ALLOWED or len({v for _, v in uses}) < 2:
            continue
        bad.append(f".{cls}: " + "；".join(f"{where} display:{v}" for where, v in uses))
    assert not bad, "这些类名在不同地方给了不同的 display，多半是两个组件撞了名（给后加的那个换个前缀）：\n" + "\n".join(bad)


def test_ai_suggest_layout_is_two_columns_again():
    d = _displays()
    assert [v for _, v in d["lxa"]] == ["grid"], d["lxa"]
    assert [v for _, v in d["lxa-form"]] == ["grid"], d["lxa-form"]
    assert [v for _, v in d["lxacc"]] == ["flex"], d["lxacc"]


def test_selector_list_split_ignores_commas_inside_is():
    assert _split_selectors(":root :is(.a, .b) .c, .d") == [":root :is(.a, .b) .c", ".d"]


def test_parser_skips_media_queries():
    rules = _top_level_rules(".a { display: grid; }\n@media (max-width: 9px) { .a { display: flex; } }\n.b{display:block}")
    assert [(p, b.strip()) for p, b, _ in rules] == [(".a", "display: grid;"), (".b", "display:block")]
