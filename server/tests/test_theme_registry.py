"""主题注册表和 CSS 必须对得上。

主题的**视觉真相**在 `client/src/styles/workbench.css` 的 `[data-theme=x]` 变量块里，
**元数据真相**（中文名、图标、明暗、选择器上那颗圆点的颜色）在
`client/src/lib/themes.ts` 里。两份分处两种语言，没法靠类型系统对齐。

不钉住的后果已经发生过一次：在 `lib/themes.ts` 出现之前，同一份清单手抄了三份
（workbench.css / MainLayout.tsx / agents/utils/ivyeaOpsTheme.ts），其中
deep-space、smoke-gold、catppuccin、hermes 四套的强调色 CSS 和 TS 是两个值 ——
hermes 一个是橙 `#e8a84a`、一个是绿 `#34d399`。表现为主题选择器上的小圆点
和点进去之后的界面根本不是一个颜色，而且没有任何报错。

所以这里钉三条：
  ① 两边的主题 id 集合完全一致（加了 CSS 块忘了注册、或反过来，都红）；
  ② 每套的 accent 等于 CSS 里的 `--acc`；
  ③ 声明为 light 的主题，其 `--t`（正文色）确实比 `--bg`（页面底）暗。
     —— 明暗标错会让 agents 子树的 `.dark` 和 HSL 变量对不上，界面撕裂。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_CLIENT = Path(__file__).resolve().parents[2] / "client"
_CSS = _CLIENT / "src" / "styles" / "workbench.css"
_TS = _CLIENT / "src" / "lib" / "themes.ts"


# 调色板文件。**新增一套自带调色板的主题时要往这里加一行** —— 少加的表现是
# "`var(--acc)` 引用了未定义的变量"，看着像 CSS 写错了，其实是这条清单没跟上。
_TOKEN_FILES = [
    _CLIENT / "src" / "styles" / "mendao-tokens.css",   # 门道 + 静谧
    _CLIENT / "src" / "styles" / "lucent-tokens.css",   # 琉璃
    _CLIENT / "src" / "styles" / "zhumo-tokens.css",    # 朱墨（常春藤家族）—— 放在 lucent 之后，覆盖家族的通道值
]

# 选择器里的主题名：`[data-theme=light]` 和 `[data-theme="mendao-light"]` 都要认
_SEL = re.compile(r"\[data-theme=\"?([\w-]+)\"?\]")
# 主题家族：`[data-family="ivy"]` 等于点名了注册表里 family: "ivy" 的每一套
_FAM = re.compile(r"\[data-family=\"?([\w-]+)\"?\]")


def _families() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for tid, fields in _ts_themes().items():
        if fields.get("family"):
            out.setdefault(fields["family"], []).append(tid)
    return out


def _collect(text: str, into: dict[str, dict[str, str]]) -> None:
    """把一段 CSS 里的变量声明按主题归堆。

    要处理三种写法，因为三种都真实存在：
      · `:root{...}`                              —— 默认主题(dark)，同时是所有主题的底
      · `[data-theme=light]{...}`                 —— 旧 16 套，不带引号
      · `[data-theme="a"],\\n[data-theme="b"]{...}` —— 门道两套共用的接线块与别名块
    """
    # **先剥注释。** 这个解析器是按花括号切块的，而 CSS 注释里完全可以出现
    # 花括号（比如写一句 `#root{font-weight:…}` 当例子说明）—— 不剥的话那对
    # 括号会被当成真的规则块，从它往后**所有**主题的变量归属全部错位，
    # 表现是某套主题的 --acc 莫名其妙变成了另一套的值。踩过一次，见 git 历史。
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text, re.S):
        sel, body = m.group(1), m.group(2)
        decls = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", body))
        if not decls:
            continue
        names = _SEL.findall(sel)
        for fam in _FAM.findall(sel):
            members = _families().get(fam)
            assert members, f"CSS 里用了主题家族 {fam!r}，但 lib/themes.ts 里没有主题标 family: \"{fam}\""
            names += members
        if ":root" in sel and not names:
            names = ["*"]          # `*` = 所有主题共享的底
        for n in names:
            into.setdefault(n, {}).update(decls)


def _resolve(value: str, scope: dict[str, str], depth: int = 0) -> str:
    """把 `var(--x)` 一层层展开。门道那两套是两跳：
    `--acc: var(--md-info)` → `--md-info: rgb(var(--md-c-info))` → `rgb(64 120 242)`。
    """
    if depth > 8:
        raise AssertionError(f"变量解析成环：{value!r}")
    m = re.search(r"var\((--[\w-]+)\)", value)
    if not m:
        return value.strip()
    inner = scope.get(m.group(1))
    assert inner is not None, f"{value!r} 引用了未定义的变量 {m.group(1)}"
    return _resolve(value[: m.start()] + inner + value[m.end():], scope, depth + 1)


def _css_themes() -> dict[str, dict[str, str]]:
    """每套主题**最终生效**的变量值（已展开 var 间接层）。"""
    raw: dict[str, dict[str, str]] = {}
    for tokens in _TOKEN_FILES:
        _collect(tokens.read_text(encoding="utf-8"), raw)
    css = _CSS.read_text(encoding="utf-8")
    # 主题块全在文件开头的调色板区，正文样式里不会再出现 [data-theme=] 选择器。
    #
    # 切点用调色区结束处那条注释横幅，**不要用固定字节数**。这里原本写的是
    # `css[:14000]`，而调色区当时已经涨到 12100 字符 —— 再加一套主题的接线块就
    # 会把它自己截在外面，报出来是"注册表里有而 CSS 没有 quiet-*"，看起来像
    # 谁写漏了一个变量块，实际是这条切片的锅。找不到横幅时才退回字节数兜底。
    # 切点用横幅那一整行，**不要只用 "GLOBAL BASE" 两个词** —— 谁在上面的
    # 注释里提一句"全局基座那一节"并把这两个词写进去，index() 就会先命中那句
    # 注释，把它后面的主题块（包括它自己所在的那一块）拦腰截断。表现是
    # "某套主题的 --acc 变成了 :root 的默认值"，看着像 CSS 写错了。踩过一次。
    marker = "GLOBAL BASE — painting"
    head = css[: css.index(marker)] if marker in css else css[:14000]
    _collect(head, raw)

    shared = raw.pop("*", {})
    out: dict[str, dict[str, str]] = {}
    for name, decls in raw.items():
        scope = {**shared, **decls}          # 主题自己的声明压过 :root 的底
        out[name] = {k: _resolve(v, scope) for k, v in scope.items()}
    # `:root` 既是共享底、又是 dark 这一套本身
    out.setdefault("dark", {k: _resolve(v, shared) for k, v in shared.items()})
    return out


def _ts_themes() -> dict[str, dict[str, str]]:
    ts = _TS.read_text(encoding="utf-8")
    block = re.search(r"export const THEMES[^=]*=\s*\[(.*?)\n\];", ts, re.S)
    assert block, "lib/themes.ts 里没找到 THEMES 数组 —— 结构变了，这条守卫要跟着改"
    out: dict[str, dict[str, str]] = {}
    for row in re.finditer(r"\{([^}]*)\}", block.group(1)):
        fields = dict(re.findall(r"(\w+):\s*\"([^\"]*)\"", row.group(1)))
        if "id" in fields:
            out[fields["id"]] = fields
    return out


def _rgb(value: str) -> tuple[int, int, int]:
    v = value.strip()
    m = re.match(r"rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)", v, re.I)
    if m:
        return int(float(m.group(1))), int(float(m.group(2))), int(float(m.group(3)))
    m = re.fullmatch(r"#([0-9a-f]{6})", v, re.I)
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    raise AssertionError(f"认不出的颜色写法：{value!r}")


def _luma(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_theme_ids_match_between_css_and_registry():
    css, ts = set(_css_themes()), set(_ts_themes())
    assert css == ts, (
        f"CSS 里有而注册表没有：{sorted(css - ts)}\n"
        f"注册表里有而 CSS 没有：{sorted(ts - css)}\n"
        "加主题要同时改 workbench.css 的变量块和 lib/themes.ts 的 THEMES。"
    )


@pytest.mark.parametrize("theme_id", sorted(_ts_themes()))
def test_registry_accent_matches_css(theme_id: str):
    """选择器上那颗圆点必须就是这套主题真正的强调色。"""
    css_acc = _css_themes()[theme_id].get("--acc")
    assert css_acc, f"{theme_id} 在 CSS 里没有 --acc"
    assert _rgb(css_acc) == _rgb(_ts_themes()[theme_id]["accent"]), (
        f"{theme_id}: CSS --acc = {css_acc}，注册表 accent = "
        f"{_ts_themes()[theme_id]['accent']} —— 圆点和真实界面会是两个颜色"
    )


@pytest.mark.parametrize("theme_id", sorted(_ts_themes()))
def test_declared_mode_matches_actual_luminance(theme_id: str):
    """声明 light 的主题，正文色必须真的比页面底暗（深色主题反之）。

    明暗标错不会有任何报错，但 agents 子树会拿着错误的 `.dark` 去渲染 ——
    深色变量配浅色 class，整个子树撕裂。
    """
    v = _css_themes()[theme_id]
    bg_l, fg_l = _luma(_rgb(v["--bg"])), _luma(_rgb(v["--t"]))
    declared = _ts_themes()[theme_id]["mode"]
    actual = "light" if fg_l < bg_l else "dark"
    assert declared == actual, (
        f"{theme_id} 注册表标成 {declared}，但 CSS 里 --bg 亮度 {bg_l:.0f}、"
        f"--t 亮度 {fg_l:.0f} → 实际是 {actual}"
    )


# ── 默认主题与一次性迁移 ────────────────────────────────────────────────

def _ts_source() -> str:
    return _TS.read_text(encoding="utf-8")


def test_default_theme_is_registered():
    """DEFAULT_THEME 必须是注册表里真实存在的一项。

    它是**所有启动路径的兜底**（main.tsx、MainLayout、getTheme），拼错的话
    每个新用户和每个 localStorage 被清过的浏览器都会落到一个不存在的主题上，
    而 getTheme 又会把它兜回 DEFAULT_THEME —— 死循环般地一直是错的，且不报错。
    """
    m = re.search(r'export const DEFAULT_THEME\s*=\s*"([^"]+)"', _ts_source())
    assert m, "没找到 DEFAULT_THEME"
    assert m.group(1) in _ts_themes(), f"DEFAULT_THEME = {m.group(1)}，但注册表里没有这一项"


def test_default_theme_exists_in_css():
    """默认主题必须在 CSS 里有对应的变量块，否则全站会回落到 :root（暗夜）。"""
    m = re.search(r'export const DEFAULT_THEME\s*=\s*"([^"]+)"', _ts_source())
    assert m.group(1) in _css_themes()


def test_migration_only_runs_once():
    """迁移必须先写版本号、且只在版本号缺席时改用户已存的主题。

    顺序写反（先改主题后写版本号）在写 localStorage 抛异常时会变成每次刷新
    都强改一遍 —— 用户手动选的主题永远存不住，而且没有任何报错。
    """
    src = _ts_source()
    body = src[src.index("export function migrateTheme"):]
    body = body[: body.index("\n}")]
    set_v = body.index("MIGRATION_KEY, MIGRATION")
    set_theme = body.index("THEME_KEY, DEFAULT_THEME")
    assert set_v < set_theme, "必须先写迁移版本号，再改主题"
    # 只迁停在历届默认值上的人（PREVIOUS_DEFAULTS 白名单）；手动挑过别的主题的不碰。
    assert "PREVIOUS_DEFAULTS.includes(current)" in body, "只该迁移停在上一个默认主题上的用户"
    prev = re.search(r"const PREVIOUS_DEFAULTS = \[([^\]]*)\]", src)
    assert prev, "缺 PREVIOUS_DEFAULTS"
    ids = re.findall(r'"([^"]+)"', prev.group(1))
    default = re.search(r'export const DEFAULT_THEME = "([^"]+)"', src).group(1)
    assert default not in ids, "新默认不能在「要换走的旧默认」里"
    assert "ivy-white" in ids, "上一个默认（常春藤·白）要在白名单里"


def test_family_rules_do_not_name_member_themes():
    """家族共用的规则只许写 `[data-family=…]`，不许把成员主题的 id 逐个列进选择器。

    常春藤精装层曾把两个 id 写死在近 300 条选择器里，加第三套同家族主题就得逐条改；
    调色板块（`--lc-c-*` 这些变量）按主题点名是对的，规则不行。
    """
    fams = _families()
    styles = _CLIENT / "src" / "styles"
    bad = []
    for f in sorted(styles.glob("*.css")):
        text = re.sub(r"/\*.*?\*/", "", f.read_text(encoding="utf-8"), flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text, re.S):
            sel, body = m.group(1), m.group(2)
            named = set(_SEL.findall(sel))
            # 只点名一套 = 那一套自己的特例（常春藤·白的纯白底），是对的；同一家族点名两套以上 = 在手抄家族
            listing = any(len(named & set(ids)) >= 2 for ids in fams.values())
            only_vars = all(d.strip().startswith("--") for d in body.split(";") if d.strip())
            if listing and not only_vars:
                bad.append(f"{f.name}: {sel.strip()[:80]}")
    assert not bad, "这些规则把家族成员的 id 写进了选择器，改成 [data-family=…]：\n" + "\n".join(bad[:20])


_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b\d{1,3}\s+\d{1,3}\s+\d{1,3}\b|rgba?\(\s*\d")
# 代码高亮的几种颜色与主题色相无关，家族成员共用
_SHARED_OK = ("--lc-c-syn-",)


def _chromatic(value: str) -> bool:
    for h in re.findall(r"#([0-9a-fA-F]{6})\b", value):
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        if max(r, g, b) - min(r, g, b) > 12:
            return True
    for r, g, b in re.findall(r"\b(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})\b", value):
        if max(int(r), int(g), int(b)) - min(int(r), int(g), int(b)) > 12:
            return True
    return False


def test_family_member_with_own_palette_overrides_every_tinted_token():
    """家族成员如果换了主色（朱墨之于常春藤），家族块里每个写死成「带色相」颜色的变量都要自己再定义一遍。

    漏一个就透出原家族的颜色：朱墨刚做出来时热力图、侧栏发丝线、登录页、/agents 的中性阶都还是绿的。
    """
    fams = _families()
    ts = _ts_themes()
    styles = _CLIENT / "src" / "styles"
    family_vars: dict[str, dict[str, str]] = {}
    own_vars: dict[str, set[str]] = {}
    for f in sorted(styles.glob("*.css")):
        text = re.sub(r"/\*.*?\*/", "", f.read_text(encoding="utf-8"), flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text, re.S):
            sel = m.group(1).strip().splitlines()[-1].strip()
            decls = {k.strip(): v.strip() for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+)", m.group(2))}
            if not decls:
                continue
            fam = re.fullmatch(r"(?::root|html)?\[data-family=\"?([\w-]+)\"?\]", sel)
            if fam:
                family_vars.setdefault(fam.group(1), {}).update(decls)
                continue
            for part in sel.split(","):
                own = re.fullmatch(r"\s*(?::root|html)?\[data-theme=\"?([\w-]+)\"?\]\s*", part)
                if own:
                    own_vars.setdefault(own.group(1), set()).update(decls)
    problems = []
    for fam, members in fams.items():
        base = family_vars.get(fam, {})
        base_acc = (ts[members[0]].get("accent") or "").lower()
        tinted = {k for k, v in base.items() if _LITERAL.search(v) and _chromatic(v) and not k.startswith(_SHARED_OK)}
        for tid in members:
            if (ts[tid].get("accent") or "").lower() == base_acc:
                continue            # 和家族同一主色：沿用家族的颜色就是对的
            missing = sorted(tinted - own_vars.get(tid, set()))
            if missing:
                problems.append(f"{tid} 没覆盖：{', '.join(missing)}")
    assert not problems, "\n".join(problems)


# ── 家族之间互不借用（2026-12-09：朱墨从常春藤里拆出来自成一家）─────────────────

_STYLES = _CLIENT / "src" / "styles"


def _rules(path: Path):
    text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
    # 去掉 @media 外壳，只留里面的规则
    text = re.sub(r"@media[^{]*\{", "", text)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text, re.S):
        yield m.group(1).strip(), m.group(2)


def _top_level_parts(sel: str) -> list[str]:
    """按顶层逗号拆选择器列表（:is(a, b) 里的逗号不算）。"""
    parts, depth, cur = [], 0, ""
    for ch in sel:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return [p.strip() for p in parts + [cur] if p.strip()]


def test_every_family_has_its_own_rules():
    """themes.ts 里出现的每个家族都要有自己的外观规则（`[data-family="x"]`）。

    朱墨曾经是「常春藤家族的一套调色板」，维护者看了说其他页面感觉不到变化：家族没有自己的规则，
    长相就全是别人的。
    """
    named = set()
    for f in _STYLES.glob("*.css"):
        named |= set(_FAM.findall(f.read_text(encoding="utf-8")))
    missing = sorted(set(_families()) - named)
    assert not missing, f"这些家族没有任何 [data-family=…] 规则：{missing}"


def test_zhumo_skin_is_scoped_and_independent():
    """朱墨的外观层：每条规则都只认 [data-family="zhumo"]，且不读常春藤精装层的变量（--rf-*）。
    所有 zhumo-*.css 都算（2026-12-15 加了 zhumo-head.css 页头卡片，之前还有 zhumo-login.css）。"""
    unscoped, borrowed = [], []
    files = sorted(p.name for p in _STYLES.glob("zhumo-*.css"))
    assert {"zhumo-skin.css", "zhumo-tokens.css", "zhumo-head.css"} <= set(files)
    for f in files:
        for sel, body in _rules(_STYLES / f):
            if sel.startswith("@") or re.fullmatch(r"(from|to|[\d.]+%)(\s*,\s*(from|to|[\d.]+%))*", sel):
                continue           # @keyframes 里的帧
            if re.fullmatch(r"\s*display\s*:\s*none\s*;?\s*", body):
                continue           # 朱墨专属的元素在别的主题里默认藏起来（zhumo-login 的 .ink-stage）：不会改到别人
            for part in _top_level_parts(sel):
                if 'data-family="zhumo"' not in part and 'data-theme="zhumo-light"' not in part:
                    unscoped.append(f"{f}: {part[:80]}")
            if re.search(r"var\(--rf-", body):
                borrowed.append(f"{f}: {sel[:60]}")
    assert not unscoped, "朱墨的规则漏了作用域（会改到别的主题）：\n" + "\n".join(unscoped[:20])
    assert not borrowed, "朱墨读了常春藤精装层的变量（应该用自己的 --zm-* / 通用 --x-*）：\n" + "\n".join(borrowed[:20])


@pytest.mark.parametrize("name", ["quota.css", "fab-accessories.css", "browser-tabs.css"])
def test_shared_components_do_not_read_family_private_tokens(name):
    """通用组件只认通用令牌（--x-*，含 --x-data / --x-data-2 / --x-hatch / --x-solid），
    不许读某个主题家族的私有变量：读了就等于组件知道「有个叫朱墨 / 常春藤的主题」。"""
    text = re.sub(r"/\*.*?\*/", "", (_STYLES / name).read_text(encoding="utf-8"), flags=re.S)
    bad = sorted(set(re.findall(r"var\((--(?:rf|zm)-[\w-]+)", text)))
    assert not bad, f"{name} 读了家族私有变量：{bad}"


def test_table_headers_are_never_transparent():
    """表头首列横向吸附、整行纵向吸顶：哪条规则把 thead th 的底色设成透明，横滑时滑过去的表头字就会
    叠在冻结的那一列上（2026-12-10 朱墨「明细」表叠字，ADR-0069）。"""
    bad = []
    for f in sorted(_STYLES.glob("*.css")):
        for sel, body in _rules(f):
            # 只看落到 th 上的规则（thead 自身透明无妨，格子有自己的底色）
            if not re.search(r"thead[^,{]*\bth\b", sel):
                continue
            if re.search(r"background(?:-color)?\s*:\s*(?:transparent|none)\b", body):
                bad.append(f"{f.name}: {sel[:90]}")
    assert not bad, "表头背景被设成透明：\n" + "\n".join(bad)


def test_selected_browser_tab_differs_from_strip():
    """浏览器式标签：选中那张（--bt-page）和标签条（--bt-strip）同色，就只剩边线和两只「脚」——
    看上去是两条小竖线（2026-12-10 朱墨，ADR-0069）。同一条规则里两个都设时不许相同。
    只管主题家族自己的规则：默认规则里两者都是页头原来的底色（ADR-0071，其它主题不改颜色），选中那张靠边线、投影和脚区分。"""
    bad = []
    for f in sorted(_STYLES.glob("*.css")):
        for sel, body in _rules(f):
            if not sel.startswith("html[data-family="):
                continue
            page = re.search(r"--bt-page\s*:\s*([^;]+);", body)
            strip = re.search(r"--bt-strip\s*:\s*([^;]+);", body)
            if page and strip and page.group(1).strip() == strip.group(1).strip():
                bad.append(f"{f.name}: {sel[:90]}")
    assert not bad, "--bt-page 和 --bt-strip 一样：\n" + "\n".join(bad)



def test_tab_strip_color_only_in_zhumo():
    """浏览器式标签全主题都有（居中 + 圆角脚），但**灰底标签条只有朱墨**：做朱墨时错写成全主题，常春藤等主题的页头
    变成灰色（2026-12-10 用户：「颜色恢复就行」，ADR-0071）。给 .dsx-head.has-tabs 设底色的规则必须挂在朱墨下，
    默认的 --bt-strip 不许往页头底色里掺墨。"""
    bad = []
    for sel, body in _rules(_STYLES / "browser-tabs.css"):
        if not re.search(r"\.dsx-head\.has-tabs\s*$", sel.split(",")[-1].strip()):
            continue
        sets_bg = re.search(r"(?<![-\w])background(?:-color)?\s*:(?!\s*none)", body)
        if sets_bg and not sel.startswith('html[data-family="zhumo"]'):
            bad.append(f"底色没挂朱墨：{sel[:80]}")
        strip = re.search(r"--bt-strip\s*:\s*([^;]+);", body)
        if strip and "--x-ink" in strip.group(1) and not sel.startswith('html[data-family="zhumo"]'):
            bad.append(f"默认标签条掺了墨：{strip.group(1).strip()}")
    assert not bad, "\n".join(bad)
