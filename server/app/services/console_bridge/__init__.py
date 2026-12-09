"""任务台接外部智能体（Claude Code / Codex / Antigravity / Hermes）。

全局智能体不是 IvyeaAgent 时，任务台的一轮不再转发给 agent serve，而是走这里：

- ``store``    ops 自己存这些会话的对话（agent serve 那边没有它们）；会话 id 以 ``ext-`` 开头
- ``frames``   把各家统一后的事件（protocol.ChatEvent）翻成任务台的帧 (事件名, 数据)（纯函数）；
               编成 SSE 是路由层的事（routers/_sse.encode_named）
- ``asks``     那一轮里「停下来等人」的几步：写操作审批卡、提问卡；决定从路由线程送回
- ``turns``    跑一轮：有 ``chat()`` 的后端流式 + 原生续聊；没有的退回 run_task + 历史回放。
               浏览器断开不打断这一轮（跑完照样落库），「停止」真的杀进程，跑着时能插话

逐步审批 / 提问卡 / 插话看这家的 capabilities：Claude Code 都接上了（stdin 控制协议）；
接不上的几家，审批放行档按只读跑并当场说明、插话排到下一轮。按轮回退哪家都没有（不记文件快照）。
见 docs/decisions/0063。
"""
