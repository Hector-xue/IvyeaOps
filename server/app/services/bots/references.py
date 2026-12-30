"""随版本提供的可追溯产品资料。不能代表当前主机、用户账户或在线检索结果。"""
from __future__ import annotations

import re

# 只保存公开资料的摘要和出处。按主题选取，不复制用户对话或运行环境。
_NOTES = (
    (r"ivyea\s*ops|本工作台|桌面端|客户端|桌面包",
     "IvyeaOps 提供浏览器工作台、Windows x64 的 IvyeaOpsServer.exe 和 Apple Silicon 的 IvyeaOps.app。"
     "桌面包能启动本地服务，不能仅凭安装形式推断有原生多机管理界面。"
     "参考 https://github.com/Hector-xue/IvyeaOps#readme"),
    (r"ivyea\s*ops|多机|电脑|本机数据仓|助手|领星|卖家精灵",
     "IvyeaOps 的 Windows 助手支持跨电脑只读数据查询；数据通道不证明可以远程运行任意 Agent 或检查桌面。"
     "参考 https://github.com/Hector-xue/IvyeaOps#readme"),
    (r"工作单|总管|bot|验收|工作树",
     "本工作台的总管通过工作单保存讨论和每版方案，确认后才执行。指定仓库才可在独立工作树修改。"
     "普通拆任务的草案与总管对话为两种入口。参考本版 docs/BOT_MANAGER.md"),
    (r"(?<![a-z])orca(?![a-z])",
     "若指 stablyai/Orca 开发工作台，手机伴侣与桌面或 Remote Orca Server 配对，"
     "可通过中继或直连查看会话、操作终端与审阅文件。"
     "https://orca.dev/docs/mobile 远端主机持有运行时和工作区，多个客户端可重连原会话。"
     "https://orca.dev/docs/remote-servers 结构化对话展示智能体、工具与跟进消息。"
     "https://orca.dev/docs/agents/native-chat 同名产品需结合场景辨别。"),
)


def sources(text):
    matched = [body for pattern, body in _NOTES if re.search(pattern, text, re.I)]
    return ("随版本附带的资料摘要（2026-12-29 核对，引用时给出处，不代表实时状态或本机配置）\n"
            + "\n".join(matched)) if matched else ""


def exploring(goal):
    """未给出明确实施要求的方案问题。只影响拟案，不代替执行审批。"""
    if re.search(r"直接(?:开发|实现|修改|执行|动手)|立即(?:开发|实现|修改|执行)|请(?:帮我)?(?:开发|实现|修改)|"
                 r"并(?:开发|实现|完成|修改)|照此执行|开始实施|go ahead|implement it", goal, re.I):
        return False
    return bool(re.search(r"怎么实现|怎么做的|如何实现|是如何|做成这样吗|是否可行|可行性|是不是也要|有必要.*[吗么]|"
                          r"能否做到|能不能做|how does .+ work|is .+ feasible", goal, re.I))


ADVISE = ("用户在了解原理或评估选择。先回答每个实际问题，再说明已知事实、依据、建议与代价。"
          "区分现有能力与需要新增的部分。先给可行判断，不把探索中的功能当成定案。"
          "缺少源码不影响架构层面的解答。仅在确有必要时追问阻塞性取舍。")
