# 安全与完整性验收

## 结论

发布阻断。临时账户的权限、会话和多项人工确认测试通过。依赖解析命中公告，历史记录可因 ID 冲突被覆盖，数据入口会接受与请求店铺不符的来源行。后两项是完整性问题，当前证据没有证明跨租户数据外泄。未对生产或第三方系统执行攻击、未经授权的查询或业务写入。

|控制点|已核对的证据|边界|
|---|---|---|
|登录与来源|[FLOW-AUTH](evidence/journey.json) 实测错误来源拒绝、审批、角色、注销、普通用户历史。LIVE 两种视口登录复核|仅两种身份与少量受保护路径，未逐一验证 785 项|
|密钥与备份|test_backup_never_carries_plaintext_credentials、test_sealed_backup_without_passphrase_is_refused、test_backup_endpoints_require_admin、test_restore_endpoint_refuses_to_execute_without_confirm。临时迁移密钥可解|未逐文件核验历史制品、日志归档与各平台的原生钥匙串|
|店铺边界|DATA-027 切账号旧版本返回 409，FLOW-READS 缺版本 422、未授权店铺 403。DATA-006-sid 揭示回包归属错误|不能据此认定所有源端或用户间隔离正确|
|文件与恢复|DATA-026 四类拒收文件后保留旧行、备份还原专项和库完整性检查|缺极大文件、写入中止、跨卷迁移、磁盘与并发恢复|
|人工确认|FLOW-LAUNCH、test_ad_closed_loop.py、test_bots_external_prompts.py、47 项 R4 能力禁止发现及调用、MCP 撤销|外部动作没有提交。测试拒绝和审批状态不能替代真实供应商回执|
|Agent 指令边界|本地受控回灌、记忆未命中标志不一致、知识检索、工具可见性及风险等级比对|网页、文档、工具文本和历史混合进入真实模型后的行为未验。建议用无权写入的沙箱、无害标记文本和审计事件核查只读及审批要求|
|SQL、XSS、CSRF、SSRF、路径与命令控制|本轮为防御性功能验收，保留原有参数、渲染、文件、权限与来源测试结果|未建立逐入口独立安全验证，不能出具无漏洞结论|
|WS、SSE 与审计|[HTTP 追踪](evidence/http.csv) 按模板记录命中与状态，测试结果可按用例名检索|未证明所有通道的失效连接、重认证、重放顺序与日志完整性|

## 软件供应链

[依赖证据](evidence/dependencies.json) 和 [本次解析版本](evidence/python.lock) 记录安全检查时点。npm audit 检出 30 个受影响包节点，包括 12 high 和 1 critical。Vite 的风险条件见 [GitHub 官方公告 GHSA-p4f5-76q4-ffq7](https://github.com/advisories/GHSA-p4f5-76q4-ffq7)。本地开发服务器仅绑定回环，正式静态包和联网开发环境须分开判断。pip-audit 对 57 个版本得到 Pillow、psd-tools、Starlette 共 8 个不同编号。未把同号重复响应、间接依赖或不同风险场景累计成应用漏洞数量。两类扫描均退出 1，按 DEP-01 和 DEP-02 分开跟踪。公告数据库会更新，执行时间与平台影响结果。

## 证据与环境

仅提交虚构记录、模板、状态、缩减日志和测试截图。临时口令随机生成，无需也禁止复制生产 .env、Cookie、账号库、密钥及商家导出。CI 使用一次性 runner，审核 PR 中的测试脚本与权限。隔离脚本使用独立 HOME 与 SQLite，受控探针限制外部访问。env 清空和 Python 钩子无法替代系统网络隔离。需要服务凭据的集成另在可撤销授权、只读测试主体或专用供应商沙箱验收。所有失败证据在上传前须核对脱敏。

## 首次启动的审计缺口

QA-STARTUP 在正式版和开发版都复现 settings/save 迁移记录缺失。仅迁移标记持久化，首次写入早于建表。后续正常设置修改记录为 1，重启后迁移记录仍为 0。详见 [AUD-01](BUG_REPORT.md)。这一问题影响首次变更追溯。
