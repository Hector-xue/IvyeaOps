"""测试的全局隔离。

**为什么在 server/ 而不是 server/tests/**：conftest 的 fixture 只对**它所在目录的
子树**生效。这个文件原本放在 server/tests/ 下，于是 server/app/tests/ 那 224 个
测试完全没被隔离 —— 它们跑的时候 `settings.data_dir` 指的是**真实的 data 目录**。
（CI 里之所以一直没出事，是因为 CI 的 Test 步骤只跑 `tests`，压根没跑 app/tests。）
放到 server/ 根上，两棵测试树才都盖得住。


**为什么要有这个文件**：`console_sessions` 的库路径来自 `settings.data_dir`，也就是
生产数据。之前只有直接测它的两个文件自己 patch 了路径，别的文件是"我又不碰数据库"
——直到给审批加了留痕，`_tee_session_events` 顺手就往生产库里写了两行 r1/r2，
而那个测试文件从头到尾没提过数据库。

这类事只堵在"想得起来的地方"是堵不住的：任何一次给现有代码路径加落盘，都会让一批
本来干净的测试开始写生产数据，而且**悄无声息**。所以在这里一次性钉死 —— 跑测试时
`data_dir` 整个指向临时目录，谁都写不到真的那份。
"""
from __future__ import annotations

import os
import subprocess
import tempfile

import pytest

# 同样的道理，对日志落盘也要堵一次：`app.core.obs.configure_logging()` 是在
# `app.main` **被 import 的那一刻**执行的，比下面那个 fixture 换 data_dir 要早，
# 于是测试会在**真实** data/logs 下建出日志文件来。这里在 conftest 模块体里就
# 关掉落盘（pytest 先导入 conftest，再导入测试模块），需要验证落盘本身的测试
# 自己显式 configure 到 tmp_path。
os.environ.setdefault("IVYEA_OPS_LOG_FILE", "0")

# 托管测试机用临时上下文实跑隔离网页。自托管机器仍需显式启用。
# 缺 Chrome 时让测试暴露错误，不能将未执行的会员用例计为成功。
if os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted":
    os.environ.setdefault("IVYEA_TEST_BROWSER", "1")


# 第三件同类的事：`ensure_studio_dirs()` 会把**仓库自带的技能**播种进 SKILLS_ROOT。
# 于是每个把 SKILLS_ROOT 指向 tmp 目录、再自己造几个技能的测试，实际看到的是
# "自己造的 + 自带的"，断言"应该有 3 个"就永远拿到 7 个。指向一个空目录让播种
# 变成 no-op；真正验证播种行为的 tests/test_skill_paths_migration.py 自己
# monkeypatch seed_bundled_skills，不受影响。
os.environ.setdefault(
    "IVYEA_OPS_BUNDLED_SKILLS",
    tempfile.mkdtemp(prefix="ivyea-tests-no-bundled-skills-"),
)

# 第四件：下面那个 fixture 是**改 settings 对象的属性**，而好几个测试 fixture 会
# `importlib.reload(app.core.config)` —— reload 重新构造 settings，隔离当场失效，
# 测试又回去读写真实的 data 目录（test_brain 就是这样，日志里赫然是
# "data dir: /root/ivyea-ops/data"）。环境变量是 config 在类定义时读的，reload
# 之后照样生效，所以这里两条一起上：环境变量兜底，fixture 负责每次会话换新目录。
_ENV_DATA_DIR = tempfile.mkdtemp(prefix="ivyea-tests-data-")
os.environ.setdefault("IVYEA_OPS_DATA_DIR", _ENV_DATA_DIR)

# 第五件：`ensure_studio_dirs()` 还会做一次"从老位置 ~/.hermes 搬迁"。跑测试时
# 它读的是**开发者真实的 ~/.hermes**，日志里能看到 "migrated 759 skills entrie(s)"
# ——每个建 app 的测试都把 759 个真实条目 copy2 进自己的 tmp 目录。数据没丢
# （是拷贝不是移动，已核实），但它既让测试变慢，也让结果取决于这台机器上恰好
# 攒了什么。指向一个空目录，搬迁自然就是空操作。
# tests/test_skill_paths_migration.py 自己 monkeypatch.setenv 了 HERMES_HOME，
# 会盖掉这里的默认值，不受影响。
os.environ.setdefault("HERMES_HOME", tempfile.mkdtemp(prefix="ivyea-tests-legacy-home-"))

# 第六件：app/tests 里的 fixture 是 function-scoped 的 reload(app.main) +
# TestClient(app)，也就是**每个测试函数**都完整跑一遍 lifespan。lifespan 里那些
# 后台活儿（逐个跑 agent 二进制探版本、起终端采集、拉起 watchdog / 行情记录 /
# token 归档 / 领星自动化几个循环）跟被测逻辑一点关系没有，却占掉 setup 的大半。
# 224 个测试 × 每次一遍 = 分钟级的浪费。建表照做，只跳过后台任务。
os.environ.setdefault("IVYEA_OPS_SKIP_STARTUP_TASKS", "1")

# 第七件：测试不许碰这台机器上**真的在跑**的 IvyeaAgent。
# 2026-11-30 实测两处：①知识库镜像的测试把会话写进了生产 agent；②换了一个没装
# ivyea_agent 的解释器之后，"是不是源码安装"判成否，启动流程于是真的执行了
# `ivyea self update / service-stop / service-start`，生产 agent 被停掉、换成一个
# 从测试目录起的进程。地址指到没人听的端口，自动拉起关掉；
# 命令这条再用 Popen 兜一道 —— 那些测试会 reload 模块，按名字打补丁盖不住。
os.environ.setdefault("IVYEA_AGENT_URL", "http://127.0.0.1:9")
os.environ.setdefault("IVYEA_AGENT_AUTO_START", "0")

# 第八件：测试不许调用真的付费数据源。
# 2026-12-02：市场调研接上统一报告引擎后，老链路的桥接测试在配了 Sorftime Key 的开发机上
# 直接走了新引擎，真调 Sorftime 两次、扣了 56 点（CI 没 Key 所以看不出来）。数据目录隔离挡不住，
# 因为 Key 来自 server/.env（load_dotenv 不覆盖已有变量，所以这里抢先置空就生效），地址也指到
# 没人听的端口兜底。需要「已配置」的测试自己 monkeypatch，并且必须换成假的会话。
os.environ["SORFTIME_KEY"] = ""
os.environ["IVYEA_OPS_SORFTIME_BASE"] = "http://127.0.0.1:9"
# 同理：.env 里的飞书告警凭据会被灌进 hub_settings，测试里触发告警就是真发一条飞书消息。
for _name in ("IVYEA_OPS_ALERT_WEBHOOK", "IVYEA_OPS_ALERT_APP_ID", "IVYEA_OPS_ALERT_APP_SECRET", "IVYEA_OPS_ALERT_CHAT_ID"):
    os.environ[_name] = ""

# 第九件：测试里根本不读开发机的 server/.env。
# 2026-12-02 全量跑实测：上面「抢先置空」只管第一次导入 —— config 导入完立刻 secret_env.harvest()，
# 把置空的 SORFTIME_KEY 从 os.environ 摘走；之后任何一个 reload(app.core.config) 的测试再跑
# load_dotenv，变量已经不在了，于是真 Key 被重新灌进来（同一个洞也放进了 DeepSeek / APIMART /
# 飞书凭据）。CI 上没有 .env，本来就是这个状态；开发机跟它对齐。要测「读 .env」的，自己用临时文件。
import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *a, **k: False

# 第十件：IvyeaAgent 的配置目录（~/.ivyea）也指到临时目录。
# app/tests 每个测试都完整跑一遍 lifespan，启动时会把技能库根目录写进 agent 的 settings.json、
# 保存系统配置时会把 Sorftime / 西柚 Key 同步进 agent 的 mcp.json —— 不隔离就是改生产 agent 的真配置。
# 2026-12-03 查到：一个只隔离了 IVYEA_OPS_DATA_DIR 的端到端脚本，把 4 个 /tmp 下的临时技能目录
# 写进了真 ~/.ivyea/settings.json。CI 上没有 ~/.ivyea，测试本来就不能依赖它。
os.environ["IVYEA_HOME"] = tempfile.mkdtemp(prefix="ivyea-tests-agent-home-")

_POPEN_INIT = subprocess.Popen.__init__


def _no_real_agent_control(self, args, *a, **kw):
    words = args.split() if isinstance(args, str) else [str(x) for x in args]
    if "self" in words and {"update", "service-stop", "service-start"} & set(words) \
            and any(os.path.basename(w).split(".")[0] == "ivyea" for w in words):
        raise RuntimeError(f"测试里不许控制真的 IvyeaAgent：{' '.join(words[:5])}")
    _POPEN_INIT(self, args, *a, **kw)


subprocess.Popen.__init__ = _no_real_agent_control

from app.core.config import settings  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _isolate_data_dir(tmp_path_factory):
    real = settings.data_dir
    sandbox = tmp_path_factory.mktemp("ivyea-ops-data")
    settings.data_dir = sandbox
    # 换了目录就得建表：沙箱里是空的，不初始化的话原本"不碰数据库"的测试会撞
    # OperationalError: no such table，看着像功能坏了，其实只是隔离没做完整。
    from app.services import console_sessions
    console_sessions.init_db()
    try:
        yield sandbox
    finally:
        settings.data_dir = real
