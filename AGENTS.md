# IvyeaOps 协作约定

IvyeaOps 是自托管的 Amazon 运营工作台。前端位于 `client/`，后端位于 `server/`，配套组件为 [IvyeaAgent](https://github.com/Hector-xue/ivyea-agent)。`CLAUDE.md` 指向本文件。

## 日常开发

- 先核对目标工作树、未提交修改、调用方、数据来源和实际配置。保护现有数据和兼容入口。
- 范围明确的任务可直接实施和验证。复杂变更先说明风险、方案与验证范围。已有授权内连续推进，涉及授权外操作或无法推断的取舍时再询问。
- 修复先留复现步骤或失败用例。新行为补回归，覆盖本次影响的正常路径、异常和权限边界。改接口时核对调用方与相应清单。
- 智能体差异放在 `services/agent_backends/` 适配器。调用方按能力或协议接入，适配器通过 `ops_port` 使用工作台服务。其他模块参见[开发注意事项](docs/DEVELOPMENT.md)。

## 验证与交付

在隔离的开发副本中选用相关命令。具体环境有专用入口时遵循环境要求。

```bash
(cd client && npm run typecheck && npm run build)
(cd server && python3 -m pytest tests/test_architecture.py -q)
```

- 后端按改动运行相应用例。前端用真实组件核实桌面和手机布局。经营指标要独立复算并核对展示和导出。智能体验证要检查调用、授权、回执和答案，注明模拟和实测范围。
- 使用隔离账户和临时目录。未经授权不访问生产数据、不触发扣费或外部操作。日志和文档不含密钥、真实账号或客户资料。停止进程前核准身份与 PID。
- 用户可见变化写入 [CHANGELOG](CHANGELOG.md)。长期架构取舍记录到 [ADR](docs/decisions/README.md)。用复现入口和证据说明实际结果、失败及未验范围。
- 日常核心检查、发布核验与按需专项见[验证指南](docs/qa-audit/README.md)。必需检查缺失、跳过或失败时停止相应合并或发布。保留原始失败，不得通过削弱断言、删用例、伪造结果或绕过保护取得通过。

## 发布边界

推送、合并、部署、打标签和公开发布各按明确授权执行。通过分支和 PR 更新受保护的 `main`，禁止强推。打包核对 [.github/agent-release.json](.github/agent-release.json) 中的正式标签、提交和配套来源，不能回退到浮动分支。升级或恢复已有安装遵循[升级说明](docs/UPGRADE.md)。
