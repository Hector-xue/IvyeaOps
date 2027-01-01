# IvyeaOps 客户端

Windows x64 桌面客户端与 Android 手机应用。使用已部署的工作台时，仍然可以在浏览器登录。若只想在个人电脑上运行，可在 Windows 客户端里启动独立空间。

[下载本版 Windows 安装包](https://github.com/Hector-xue/IvyeaOps/releases/download/client-v0.1.0/IvyeaOps-Client-Windows-x64.exe) · [下载 Android 安装包](https://github.com/Hector-xue/IvyeaOps/releases/download/client-v0.1.0/IvyeaOps-Client-Android.apk) · [发布说明与校验文件](https://github.com/Hector-xue/IvyeaOps/releases/tag/client-v0.1.0)

## 更新客户端

- 启动 Windows 客户端、打开 Android 应用或回到前台时会检查是否需要获取新版信息。正常情况下每 12 小时最多自动检查一次。点击「稍后提醒」可暂缓本版本提醒 24 小时。
- Windows 在「设置 → 客户端更新」，Android 在「我的 → 检查更新」。可以关闭自动检查，也可以随时手动检查。获取版本信息会匿名访问 GitHub Releases，不会发送工作台地址、登录信息或业务数据。离线时可继续使用已安装的客户端。
- 确认后由系统浏览器下载新版。请对照应用中显示的 SHA-256 核对文件。Windows 可运行 `Get-FileHash .\IvyeaOps-Client-Windows-x64.exe -Algorithm SHA256`。等任务结束后，从系统托盘退出客户端再覆盖安装。安卓直接打开 APK 按系统提示更新。勿先卸载，卸载可能清除本机资料。
- 从 Windows Beta 3 或 Android Beta 16 升级时，首次需要手动安装本版。旧安装标识沿用，保留独立的数据目录及 Android 包名。原服务端、网页版和电脑采集工具仍按各自的方式更新。

## 连接已经使用的工作台

Windows 首次打开选「连接已有工作台 → 远程工作台」。已有本机空间时点左侧「工作台」旁的加号。输入服务器的 HTTPS 根地址和当前工作台的账号、密码。选择「启动本机工作台」会另建独立的本机空间。

Android 在首页点「登录服务器」。也可在网页「设备中心 → 连接手机 → 扫码访问」显示二维码，手机点「扫码或从相册连接」。地址核对无误后在手机中登录，电脑可以关机。已经连接其他工作台时，在「我的」里点「添加工作台」。

## Windows 本机空间与手机配对

1. 在 Windows 选择「启动本机工作台」。客户端启动自己的服务，使用独立的本机空间，原有账号、商品和历史不会自动导入。点击「系统配置」配置模型，或在「完整工作台」中导入测试报表。未配置模型、未连接智能体时，相关内容会显示原因。
2. 已有服务可选择「连接已有工作台」。Windows 上同一台电脑的普通服务默认地址为 `http://127.0.0.1:8001`，远端填写可信 HTTPS 根地址。每个工作台使用自己的账号和会话。连接正式服务后的读取和操作会访问真实数据，谨慎授予操作权限。
3. 点击左下「手机配对」。手机与电脑在同一局域网时选择电脑的局域网地址，需要外出时建议两端先加入同一个受信任的 Tailscale 网络并选择其地址。手机打开 [Android 版](android/README.md) 扫码，核对工作台名称与权限后确认。二维码 5 分钟内有效，仅可用一次。每个工作台单独授权。换网后可以点「刷新地址」。设备授权发生变化或停止本机服务会关闭当前配对，请重新生成二维码。
4. 「全部工作台」汇总任务、对话和消息。按电脑或账号筛选，经营指标保持来源分离。Ctrl + K 搜索任务、会话和消息。点击任务核对本次操作，审批会再次确认并检查是否过期。派发电脑任务默认演练。看不全操作参数时请在原工作台或原会话里核对，此处只保留拒绝入口。广告审批结果会区分等待电脑执行和已经执行。
5. 关闭主窗口后可通过托盘继续运行。要暂停本机任务，请在设置中停止服务，或通过托盘退出。电脑离线时手机无法继续提交操作。不要在有运行中任务时中断电脑。

## 网络与授权

- 不需要给个人电脑购买域名或开放公网端口。发现服务只帮助已经配对的设备在局域网重新找到电脑。受访客网络隔离、公司策略、VPN 或 Windows 防火墙限制时，要先确认两端能互通。只在受信任的专用网络允许应用连接，不转发 8001 或 48631 到公网。
- 手机配对时开启独立的 HTTPS 接口，端口为 48631。通过二维码固定电脑证书的 SHA-256 指纹，换地址仍须核对证书。配对后电脑只保存授权令牌的摘要。电脑使用系统密钥保护工作台登录会话及配对资料。手机在 Android Keystore 中持有用于保护授权和草稿的密钥。
- 默认只读。选择可操作授权时，手机可代表该工作台当前账号发起对话、派单、标记已读、处理审批，可能改变真实广告和业务状态。设备遗失时在电脑「手机配对」中撤销。已交付的操作无法通过撤销授权撤回。切换账号或移除工作台会撤销对应授权。
- 手机连接会优先利用可用的已配对地址，支持配对时保存多个内网和 Tailscale 地址。网络切换失败可以手动调整。没有独立部署公共转发或系统推送服务，跨网络依赖 VPN 或 Tailscale。系统休眠可能推迟通知，紧急审批可开启 15 分钟跟进。
- 桌面客户端使用系统 Edge 或 Chrome 满足浏览器采集依赖。完整报表和系统配置在本机空间的隔离窗口打开，连接已有服务器时可在系统浏览器单独登录扩展功能。主界面的任务、对话、消息、审批、派单和配对使用客户端自己的界面和接口。

## 从源码构建

客户端遵循 [AGPL-3.0](LICENSE)。接口见 [CONTRACT.md](CONTRACT.md)，上游版本见 [ci/versions.json](ci/versions.json)。源码可从对应发布页的 Source code 下载。桌面端打包用的 [IvyeaOps v1.14.8](https://github.com/Hector-xue/IvyeaOps/releases/tag/v1.14.8) 含 [IvyeaAgent v1.17.2](https://github.com/Hector-xue/ivyea-agent/releases/tag/v1.17.2) 和已构建的完整工作台。

Windows x64 构建使用 Node.js 24、Python 3.12 和 PowerShell 7。在干净的 Windows 构建环境中运行以下命令。临时目录应为空。引擎构建脚本会下载并核对固定版本源码包，在当前 Python 环境安装依赖。

```powershell
$env:RUNNER_TEMP = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
python -m venv .venv
.\.venv\Scripts\Activate.ps1
npm ci --no-audit --no-fund
npm test
npm run build
./ci/prepare-engine.ps1
npm run windows
```

安装包在 `out` 目录。内部文件名保留早期版本标识以支持覆盖升级。移动端构建说明见 [Android](android/README.md)。请使用自己的签名和应用标识分发自行修改的版本。
