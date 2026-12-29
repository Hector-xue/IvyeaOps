# 生产环境部署

假设环境为 Linux + Python 3.9+ + Node 22 LTS 和 npm + nginx + certbot。
全文把 `ops.example.com` 替换成你自己的域名。

> 提示：本地快速试用直接跑 `bash scripts/install.sh`（自动建虚拟环境、装依赖、构建前端、生成 `.env`）即可，下面是手动的生产部署流程。

## 0. 前置依赖

```bash
# 安装系统依赖（以 CentOS/RHEL/Fedora 为例，其他发行版自行调整）
sudo dnf install -y python3 python3-pip nodejs nginx certbot \
                    python3-certbot-nginx gettext

# 选一个目录克隆仓库
sudo mkdir -p /opt && cd /opt
git clone https://github.com/YOUR_USERNAME/IvyeaOps.git
cd IvyeaOps
```

## 1. 后端

依赖装进独立虚拟环境（避免污染系统 Python，也绕开 Debian/Ubuntu/Fedora 的
`externally-managed-environment` 限制）：

```bash
cd server
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

生成密钥：

```bash
cp .env.example .env

# 会话签名密钥
.venv/bin/python -c "import secrets; print('IVYEA_OPS_SECRET=' + secrets.token_urlsafe(32))"
# 把这行粘进 .env

# 管理员密码
PYTHONPATH=. .venv/bin/python -m app.core.hashpw
# 把输出的 IVYEA_OPS_PASSWORD_HASH=... 粘进 .env
```

编辑 `.env`：

- `IVYEA_OPS_USER` —— 管理员登录名
- `IVYEA_OPS_ALLOWED_ORIGINS=https://ops.example.com` —— 你的公网地址
- `IVYEA_OPS_COOKIE_DOMAIN=` —— 留空即可，除非需要子域共享
- `IVYEA_OPS_DEV=0` —— 生产模式

## 2. 前端

```bash
cd ../client
npm ci
npm run build
```

产物在 `client/dist/`，由 FastAPI 直接托管。

## 3. 渲染部署模板

```bash
cd ..
cp deploy/install.conf.example deploy/install.conf
$EDITOR deploy/install.conf
# 至少设置 SERVER_NAME=ops.example.com、INSTALL_DIR=/opt/IvyeaOps
# 并把 PYTHON_BIN 指向 server/.venv/bin/python

bash scripts/render-deploy.sh
# → 把 nginx / systemd / cron.d 模板渲染到 deploy/dist/
```

## 4. DNS + certbot

在你的 DNS 服务商处，为 `ops.example.com` 添加一条指向服务器公网 IP 的 A 记录。
等 `dig ops.example.com` 能解析到该 IP 后：

```bash
sudo certbot certonly --nginx -d ops.example.com
# 若 nginx 还没起来：
# sudo certbot certonly --standalone -d ops.example.com
```

## 5. 安装渲染好的配置

```bash
# nginx
sudo cp deploy/dist/nginx/ivyea-ops.conf /etc/nginx/conf.d/
sudo nginx -t && sudo systemctl reload nginx

# systemd
sudo cp deploy/dist/systemd/ivyea-ops.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ivyea-ops.service

# CPU 告警 cron（可选，建议开启）
sudo mkdir -p /var/log/IvyeaOps
sudo cp deploy/dist/cron.d/ivyea-ops-cpu-alert /etc/cron.d/
```

## 6. 冒烟测试

```bash
# 本地健康检查
curl -sS http://127.0.0.1:8001/api/health

# 公网地址
curl -sSI https://ops.example.com/ | head -5
```

浏览器打开 `https://ops.example.com`，登录后进入「系统配置」：最上面那排连接卡
会写明每项连没连上、出错时是哪一类错和下一步怎么做；更细的逐项状态在
「运维 → 系统状态」。

## 升级更新

已有安装请停止原地更新，先按[隔离升级与恢复](UPGRADE.md)核对数据、运行身份、备份和旧服务自启。禁止把新代码、虚拟环境或恢复包直接覆盖到当前实例。旧服务模板也须在隔离环境中重新生成并核对入口。

## 常见问题排查

- **登录 403 / “origin not allowed”** —— `.env` 里的 `IVYEA_OPS_ALLOWED_ORIGINS`
  没包含浏览器实际访问的地址。加进去后 `systemctl restart ivyea-ops`。
- **nginx 返回 502** —— 看 `systemctl status ivyea-ops` 和
  `journalctl -u ivyea-ops -n 50`。多半是缺 Python 依赖或 PYTHONPATH 不对。
- **Cookie 不生效** —— 如果你用的子域和配置的不一致，把 `IVYEA_OPS_COOKIE_DOMAIN`
  设成共同的上级域（如 `.example.com`）。
- **systemd `Restart=on-failure` 反复重启** —— 通常是 `.env` 语法错误（值里有未加
  引号的空格）。在 shell 里 `set -a; . .env; set +a` 可复现解析错误。

## 源码构建兼容性

当前锁的交集为 Node.js 20.x 从 20.19.0 起，或稳定版 22 及以上。建议在独立环境使用仍受维护的 22 LTS 安全补丁版本及 npm。18、20 已结束上游支持。使用随包前端无需安装 Node。独立命令行扩展可能另有要求。旧更新脚本不会预先检查新锁，升级前须先在副本验证构建工具和数据恢复，不要用旧写端打开已升级的存储。

## 可选的离线环境验证

在隔离副本中使用受维护的 CPython 3.12 和 [离线服务环境工具](../scripts/stage_runtime.py)。运行 `python -IB scripts/stage_runtime.py --help` 查看参数。目标须是独立私有父目录下的全新路径。Windows 使用本机 x64 的 Python，Linux 和 macOS 使用与硬件匹配的轮子。新环境只能就地保留，不能挪动。

先独立核准完整的目标平台介质和清单摘要，再参考[隔离升级步骤](UPGRADE.md)。工具不读取服务端 .env，必须另行清点数据、技能、恢复目录与启动身份。它不切换或启动服务，不覆盖现有解释器，不替代内核和浏览器的独立验收。失败后保留旧环境和新建目录，排查后换另一个新目录。严禁让旧进程或旧恢复工具访问新版可写存储。
