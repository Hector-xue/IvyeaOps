# ADR-0119 · Node Phase 30 本地 service diagnostics 与 sidecar 日志边界

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：事项 138 Phase 30，PR #187

## 背景

Python 的 `ivyea_agent_service.service_logs()` 会消费
`GET /v1/system/service/logs?lines=...`，但 Node compatibility facade 原先只返回
空日志数组。与此同时，Node 已经通过 `RuntimeMcpRegistry` 将本地兼容操作写入
`ivyea_mcp.sqlite3` 的 `mcp_audit`，这是一个可持久化、可脱敏且已经按 owner/session
保护的审计来源。真实 IvyeaAgent/FastAPI sidecar 的日志文件、端口健康和进程控制
仍不属于 Node 的安全等价迁移范围。

## 决策

Phase 30 只读取既有 `mcp_audit`，通过 `RuntimeMcpRegistry.auditLog` 提供
`GET /v1/system/service/logs` 的本地诊断兼容响应。查询强制精确 principal 过滤，
可选 `session_id` 只能在该 principal 范围内继续收窄；`lines` 默认 80、限制在 1 到
500，返回兼容的 `logs.lines`/`logs.limit` 和 bounded/redacted `logs.entries`。公共
条目不返回 principal，detail 再次脱敏并限制为 4096 字节。

响应明确使用 `source=node_compat_audit`、`provenance.source=mcp_audit`、
`sidecar_logs_available=false`、`sidecar_probe=false`、`plan_only=true`、
`fail_closed=true`。`/v1/system/service/status` 只报告 Node runtime，
`sidecar_health=not_probed`；start/stop/restart/autostart 继续返回
`501 sidecar_required`，不执行 shell、systemd、PowerShell、child process、browser
或 external network。

## 理由

复用已有审计存储避免了第二套日志数据库、同步机制和权限模型，也让 focused HTTP
 tests 与 fresh-process probes 能证明跨进程持久化、principal/session isolation、
redaction 和 bounded response。把本地审计明确标成 Node compatibility diagnostic，
可以保持 Python consumer 的数据形状，同时不把本地操作记录伪装成 FastAPI 日志或
sidecar health。

本阶段没有实现 tail sidecar 文件、读取 systemd journal、探测 `127.0.0.1:8765`、
启动/停止服务或引入通用日志代理，因为这些都会扩大权限和执行面，并且无法在
fixture/offline/no-network 环境中完成真实发布验证。

## 后果

Node-only 部署现在可以提供可回放的本地 service compatibility diagnostics，且
Python `service_logs(lines)` consumer 仍可读取 `logs.lines`/`logs.limit`。运维人员
必须理解这不是 sidecar 日志；需要真实 IvyeaAgent 日志、health、auth/OAuth 或
service control 时，仍需运行受保护的 FastAPI sidecar。`Dockerfile.fastapi`、
`docker-compose.yml`、`server/requirements.txt`、IvyeaAgent dependencies 和
`IVYEA_OPS_DATA_DIR` 持久化边界继续保留，事项 138 保持 In progress，
`complete=false`/`not_complete=true` 不得改变。
