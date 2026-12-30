<!-- 本段追加在当版变更记录后。包名使用同一发布页上的稳定名称。 -->
### 安装前先看这里

**已有安装或数据时，请保留原目录、配置和备份，先读同版本的 `docs/UPGRADE.md`。** 请将新包解压到独立空目录。支持同代更新的 Windows x64 服务端可由管理员从左下角检查更新，其他安装按升级说明操作。请确保旧程序没有新数据目录的写权限。当前冷迁移流程限受管 Linux 隔离演练。

新装请从本发布页选包，核对来源与版本后，在独立账号和空目录中操作。三个包的前端已构建，配套 IvyeaAgent 的标签和提交记录在本版源码的 `.github/agent-release.json`。

| 文件 | 新装方式 |
|---|---|
| `IvyeaOps.zip` | 解压后进入 `IvyeaOps`。Windows 运行「安装 IvyeaOps.bat」，Linux 或 macOS 运行 `bash scripts/install.sh`。推荐 Python 3.12。 |
| `IvyeaOps-Windows-x64.zip` | 自带 Python。保留整个解压目录及 `_internal`，运行 `IvyeaOpsServer.exe`。 |
| `IvyeaOps-macOS.zip` | 解压后核实来源及系统签名提示，再打开 `IvyeaOps.app`。系统拒绝时停止，不绕过安全检查。 |

通用包为 Windows x64 的 CPython 3.12 预置后端依赖。选用离线轮子后，缺件或校验失败会停止。其他平台、Agent 构建依赖和可选组件仍可能需要网络。安装或启动失败时保留日志与两侧数据，先停止写入，核对最近一次可验证的恢复点。不要用旧备份覆盖当前目录。
