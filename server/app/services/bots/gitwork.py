"""代码类工作单：写文件的卡在独立的 git worktree 里做，做完自动提交、算出改动；用户看过再合并 / 开 PR。

* 每张卡一个 worktree：``<工作单目录>/wt/<卡>``，分支 ``bot/<工作单>/<卡>``，从工作区当前 HEAD 开；
* 执行完 ``commit()``：有改动就提交（作者 = IvyeaOps Bot），返回改了哪些文件、diff（截断）；
* ``merge()``：工作区有未提交的改动就拒绝（不替用户收拾现场）；冲突就 ``merge --abort`` 原样退回；
* ``push_pr()``：推分支 + ``gh pr create``，**只在用户点按钮时调用**；
* 删工作单 ``cleanup()``：移掉 worktree、删分支（没合并的分支也删 —— 删工作单就是不要了）。

叶子模块：只用 git / gh 命令行，不碰 store 以外的业务。所有 git 调用都显式 ``-C 目录``，绝不依赖当前目录。
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

#: 存进卡片的 diff 最多多少字（完整的写在卡片目录 改动.diff）
DIFF_KEEP = 200_000
GIT_TIMEOUT = 120
_AUTHOR = ["-c", "user.name=IvyeaOps Bot", "-c", "user.email=bot@ivyea-ops.local"]


class GitError(RuntimeError):
    """给用户看的一句话。"""


_local = ContextVar("bot_local_git", default=False)


@contextmanager
def local_only():
    """仅总管单。限定仓库和协议，不影响普通手动合并与 PR。"""
    token = _local.set(True)
    try:
        yield
    finally:
        _local.reset(token)


def require_local_repo(root: str) -> None:
    names = _git(root, "config", "--null", "--list", "--name-only").lower().split("\0")
    if any(re.fullmatch(r"core\.(?:hookspath|fsmonitor)|filter\..*\.(?:clean|smudge|process)|"
                        r"diff\.(?:external|.*\.(?:command|textconv))|commit\.gpgsign", name) for name in names):
        raise GitError("存在外部 Git 处理程序或签名策略，请使用专用测试仓库")
    hooks = Path(_git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks").strip())
    if hooks.is_dir() and any(not f.name.endswith(".sample") and os.access(f, os.X_OK) for f in hooks.iterdir()):
        raise GitError("仓库配置了 Git 钩子，请使用专用测试仓库")


def _git(cwd: Path | str, *args: str, timeout: int = GIT_TIMEOUT, check: bool = True) -> str:
    from app.core.proc import child_env, no_window_kwargs

    env = None
    if _local.get():
        env = {k: v for k, v in child_env().items() if not k.startswith("GIT_")}
        env.update(GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], env=env, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", **no_window_kwargs())
    except FileNotFoundError as exc:
        raise GitError("这台机器上没有 git") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} 超时") from exc
    if check and r.returncode != 0:
        raise GitError(f"git {args[0]} 失败：{(r.stderr or r.stdout).strip()[:400]}")
    return r.stdout


def repo_root(path: str) -> str:
    """工作区必须是 git 仓库：返回仓库根目录。不是就抛 GitError。"""
    p = Path(path or "").expanduser()
    if not p.is_dir():
        raise GitError(f"目录不存在：{path}")
    try:
        root = _git(p, "rev-parse", "--show-toplevel").strip()
    except GitError as exc:
        raise GitError(f"{path} 不是 git 仓库") from exc
    from app.core import system_paths

    if system_paths.system_dir_hit(root):
        raise GitError("不能把系统目录当工作区")
    return root


def branch_name(mid: str, cid: str) -> str:
    return f"bot/{mid}/{cid}"


def worktree_path(mission_dir: Path, cid: str) -> Path:
    return mission_dir / "wt" / cid


def ensure(workspace: str, mission_dir: Path, mid: str, cid: str) -> dict[str, Any]:
    """这张卡的 worktree（没有就开）。返回 {path, branch, base}。返工时复用同一个，接着改。"""
    root = repo_root(workspace)
    wt = worktree_path(mission_dir, cid)
    branch = branch_name(mid, cid)
    if (wt / ".git").exists():
        base = _git(wt, "merge-base", "HEAD", _git(root, "rev-parse", "HEAD").strip(), check=False).strip()
        return {"path": str(wt), "branch": branch, "base": base}
    wt.parent.mkdir(parents=True, exist_ok=True)
    base = _git(root, "rev-parse", "HEAD").strip()
    exists = bool(_git(root, "branch", "--list", branch).strip())
    if exists:
        _git(root, "worktree", "add", str(wt), branch)
    else:
        _git(root, "worktree", "add", "-b", branch, str(wt), base)
    return {"path": str(wt), "branch": branch, "base": base}


_STAT = re.compile(r"^(\d+|-)\t(\d+|-)\t(.+)$")


def parse_numstat(text: str) -> list[dict[str, Any]]:
    out = []
    for line in (text or "").splitlines():
        m = _STAT.match(line)
        if m:
            out.append({"path": m.group(3), "add": int(m.group(1)) if m.group(1) != "-" else 0,
                        "del": int(m.group(2)) if m.group(2) != "-" else 0, "binary": m.group(1) == "-"})
    return out


#: 自动提交时不收的东西（仓库自己的 .gitignore 照样生效，这里兜没写 .gitignore 的仓库）：
#: 跑测试留下的缓存、依赖目录（含软链——曾把软链的 node_modules 提交进去替换掉真目录）、给智能体的超长任务文件。
#: 生产真跑时 Claude 跑完测试，__pycache__/*.pyc 进了提交，第二轮它还以为那是仓库原有文件去「恢复」。
#: 只挡「新加」，仓库本来就跟踪的不动。
JUNK_PATHSPECS = (
    ":(exclude,glob)**/__pycache__", ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.py[co]",
    ":(exclude,glob)**/node_modules", ":(exclude,glob)**/node_modules/**",
    ":(exclude,glob)**/.pytest_cache/**", ":(exclude,glob)**/.mypy_cache/**", ":(exclude,glob)**/.ruff_cache/**",
    ":(exclude,glob)**/.DS_Store", ":(exclude,glob)**/.ivyea-task.md",
)


def commit(wt: str, base: str, message: str) -> dict[str, Any]:
    """把 worktree 里的改动提交掉，返回相对 base 的全部改动：{commit, files, diff, changed}。"""
    _git(wt, "add", "-A", "--", ".", *JUNK_PATHSPECS)
    # 只看暂存区：没收的缓存文件还在工作区里算「未跟踪」，拿 status 判会去提交一个空提交
    if _git(wt, "diff", "--cached", "--name-only").strip():
        _git(wt, *_AUTHOR, "commit", "-q", "-m", message[:200] or "IvyeaOps Bot")
    head = _git(wt, "rev-parse", "HEAD").strip()
    files = parse_numstat(_git(wt, "diff", "--numstat", f"{base}..{head}"))
    diff = _git(wt, "diff", f"{base}..{head}") if files else ""
    return {"commit": head, "files": files, "diff": diff, "changed": bool(files)}


def merge(workspace: str, branch: str, message: str) -> str:
    """合进工作区当前分支。返回合并后的提交。脏工作区 / 冲突都抛 GitError（冲突会先 abort 回原样）。"""
    root = repo_root(workspace)
    dirty = _git(root, "status", "--porcelain", "--untracked-files=no").strip()
    if dirty:
        raise GitError("工作区有没提交的改动，先提交或收起来（git stash）再合并，免得混在一起")
    r = subprocess.run(["git", "-C", root, *_AUTHOR, "merge", "--no-ff", "-m", message[:200], branch],
                       capture_output=True, text=True, timeout=GIT_TIMEOUT, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        _git(root, "merge", "--abort", check=False)
        raise GitError("合并有冲突，已原样退回。可以让它在最新代码上重做（卡片上点「再做一次」），或者自己合："
                       + (r.stdout + r.stderr).strip()[-300:])
    return _git(root, "rev-parse", "HEAD").strip()


def push_pr(workspace: str, branch: str, title: str, body: str) -> str:
    """推分支并开 PR。返回 PR 链接。要有 origin 远端和登录好的 gh。"""
    root = repo_root(workspace)
    if not _git(root, "remote").strip():
        raise GitError("这个仓库没有远端（origin），开不了 PR")
    _git(root, "push", "-u", "origin", branch, timeout=300)
    gh = shutil.which("gh")
    if not gh:
        raise GitError("分支已推上去了，但这台机器没有 gh 命令行，PR 要自己去网页上开")
    r = subprocess.run([gh, "pr", "create", "--head", branch, "--title", title[:200], "--body", body[:6000]],
                       cwd=root, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise GitError(f"分支已推上去了，开 PR 失败：{(r.stderr or r.stdout).strip()[:300]}")
    url = (r.stdout.strip().splitlines() or [""])[-1]
    return url


def push(workspace: str, branch: str) -> None:
    """把分支再推一次（PR 检查没过、改好了之后）。"""
    root = repo_root(workspace)
    _git(root, "push", "origin", branch, timeout=300)


def gh(workspace: str, *args: str, timeout: int = 120) -> tuple[int, str, str]:
    """在仓库目录里跑 gh，原样返回 (退出码, stdout, stderr)：``gh pr checks`` 有检查没过 / 还在跑时退出码不是 0，
    要看输出判断，不能当失败。没有 gh 抛 GitError。"""
    exe = shutil.which("gh")
    if not exe:
        raise GitError("这台机器没有 gh 命令行")
    try:
        r = subprocess.run([exe, *args], cwd=repo_root(workspace), capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"gh {args[0]} 超时") from exc
    return r.returncode, r.stdout, r.stderr


def remove_card(workspace: str, folder: Path, mid: str, cid: str) -> None:
    """严格按单清理。不能顺便 prune 其他仓库副本，也不能猜测分支归属。"""
    wt = worktree_path(folder, cid)
    if not wt.exists() and not wt.is_symlink():
        return
    require_local_repo(workspace)
    branch = branch_name(mid, cid)
    if wt.is_symlink() or _git(wt, "branch", "--show-current").strip() != branch:
        raise GitError("副本与分支不匹配，未清理")
    _git(workspace, "worktree", "remove", "--force", str(wt))
    _git(workspace, "branch", "-D", branch)
    for parent in (wt.parent, folder):
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()


def cleanup(workspace: str, mission_dir: Path, mid: str) -> None:
    """删工作单时：移掉它开过的每个 worktree（含赛跑各家的）、删 ``bot/<工作单>/*`` 分支。出错不抛。"""
    try:
        root = repo_root(workspace)
    except GitError:
        return
    wt_root = mission_dir / "wt"
    if wt_root.is_dir():
        for wt in wt_root.iterdir():
            _git(root, "worktree", "remove", "--force", str(wt), check=False)
    for line in _git(root, "branch", "--list", f"bot/{mid}/*", check=False).splitlines():
        name = line.strip().lstrip("*+ ").strip()
        if name.startswith(f"bot/{mid}/"):
            _git(root, "branch", "-D", name, check=False)
    _git(root, "worktree", "prune", check=False)


def diff_of(git: Optional[dict[str, Any]]) -> str:
    return (git or {}).get("diff") or ""
