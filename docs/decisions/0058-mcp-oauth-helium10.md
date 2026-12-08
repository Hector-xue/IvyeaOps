# 0058 MCP 数据源支持 OAuth 登录；预置 Helium 10

日期：2026-12-03

## 背景
维护者要在「其他数据源」里加 Helium 10 的预选项。2026-12-03 实测 Helium 10 官方 MCP（`https://mcp.helium10.com/mcp`）：

- 不带令牌请求返回 401，`WWW-Authenticate: Bearer resource_metadata="https://mcp.helium10.com/.well-known/oauth-protected-resource/mcp"`；
- 受保护资源元数据指向授权服务器 `https://h10api.pacvue.com/authhub/api/scenarios/mcp`，scope `mcp:tools`；
- 授权服务器元数据在「路径插入式」地址（`/.well-known/oauth-authorization-server/authhub/api/scenarios/mcp`），只支持 PKCE S256，支持动态注册（RFC 7591），注册返回公共客户端（`token_endpoint_auth_method: none`）；
- 授权页在 `members.helium10.com`，未登录时 302 到 Helium 10 登录页。

也就是说 **Helium 10 没有 API Key 这条路**，只能走 OAuth；原来自定义数据源只支持「请求头 / Bearer 密钥」。

## 决策
做一个**通用**的 MCP OAuth 客户端（`services/mcp_oauth.py`），而不是只为 Helium 10 写死：
- 发现：401 头里的 resource_metadata → 受保护资源元数据 → 授权服务器元数据（路径插入、路径追加、OpenID 三种地址依次试）；不支持 S256 的直接拒绝。
- 动态注册客户端，按「issuer + 回调地址」缓存，只注册一次。
- 登录：PKCE S256 + state（一次性、绑定当前用户、15 分钟过期）+ `resource` 参数；回调页把结果 postMessage 给打开它的设置页后自动关闭。
- 令牌存 `data/mcp_oauth.json`（权限 600），access / refresh token 与 client_secret 加密；到期前 90 秒自动续，续的响应没给新 refresh_token 就沿用旧的。
- 自定义数据源的认证方式多一种「账号登录授权（OAuth）」：建连时现取令牌当 Bearer 用；没登录 / 续不上给可读的中文原因（「先登录」「重新登录」）。
- 预置 Helium 10：端点、OAuth 方式、说明（需要 Diamond 及以上套餐）一键填好；登录后照常走「自动配置」按它实际提供的工具对接。

## 理由
- MCP 规范（2025-06）的授权就是这一套；以后别的 SaaS 的官方 MCP（多数也是 OAuth）直接能接。
- 否掉「让用户自己去 Helium 10 后台拿令牌粘贴」：令牌一小时过期，没法续，等于不能用。

## 后果
- 新增接口：`POST /data-sources/oauth/start`、`GET /data-sources/oauth/callback`、`GET /data-sources/oauth/status`、`POST /data-sources/oauth/logout`。`origin` 只接受 https 或 http://localhost，防止把授权码回调到别处。
- Helium 10 能提供哪些工具要登录后才列得出来，界面文案不写未核实的能力。

## 安全约束（2026-12-08 发版前复核补上）

- 对方元数据里给的每个地址（资源元数据、授权服务器、授权页、令牌、注册）都必须是 https；每一跳请求（含重定向）
  也查 scheme。否则授权页地址可以是 `javascript:`（在本站同源的弹窗里执行），令牌 / 注册地址可以指向内网（SSRF）。
- 回调页把结果嵌进 `<script>` 用 postMessage 传回：`error_description` 是任何人都能在链接里拼的，
  JSON 里的 `< > &` 和 U+2028/2029 一律转成 `\u` 转义，防反射型 XSS。
- 前端打开授权页前再校验一次 https。
