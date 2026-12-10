"""AI 命令行的订阅额度监控（服务器监控 → AI 额度）。参照 VibeBar（NanmiCoder/VibeBar）的「零 OAuth」做法：

**只通过各家官方命令行自己的本地接口读额度**，不碰钥匙串 / OAuth 令牌，不直接调任何一家的接口：
  Claude Code   `claude -p /usage --output-format json`（本地命令，不花额度）
  Codex         `codex app-server --stdio` 的 JSON-RPC：account/read + account/rateLimits/read
  Antigravity   `agy usage --json`
  Grok          `grok agent stdio`（ACP）：initialize → authenticate → _x.ai/billing

结构：model（数据形状）/ proc（起子进程、JSON-RPC）/ providers（每家一个适配器）/ registry（登记）/
service（缓存、后台低频刷新、低额度提醒）。加一家 = 在 providers 里写一个适配器、登记进 registry。
"""
