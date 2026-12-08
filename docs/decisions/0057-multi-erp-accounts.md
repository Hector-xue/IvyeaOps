# 0057 真·多店铺：一个实例接多个领星账号；其它 ERP 复用业务层、只换适配器

日期：2026-12-03

## 背景
以前「多店铺」实际是**一个领星账号下的多个卖家账号 × 多个站点**：凭证只有一组（AppId / AppSecret），所有选择器是一长串「欧洲-UK / 欧洲-DE / 日本-JP …」，看不出哪些是同一家店。维护者要的是真正的多店铺 —— 另一家公司、另一个品牌各自有自己的领星账号，都接进同一个 IvyeaOps。

同时被问到：积加、马帮、易仓、店小秘等主流 ERP 能不能接，要不要重做一套。

约束：
- 领星的 SID（店铺编号）只在一个账号内唯一，两个账号可能撞号；而全站的缓存、经营分析数据仓、工单、广告审计都以 SID 作主键。
- 单账号的老用户必须一点不受影响。
- 凭证不能明文落盘。

## 决策
1. **账号表**（`services/store_accounts.py`，存在 hub_settings 的 `lingxing_accounts`，AppSecret 按字段加密）。主账号 = 原来那组凭证，编号 0，SID 不变；额外账号编号 k≥1（删了也不复用，记在 `lingxing_accounts_retired`）。
2. **全局 SID = 真实 SID + k × 100,000,000**。账号 0 的 SID 原样，所以老数据、老缓存、老工单全部不用迁移。
3. **网关层分发**（`lingxing_service.call_openapi`）：按 SID 区间拆到各账号；不带 SID 的读接口逐账号扇出再合并（`merge`），返回里的 SID 改写成全局号（`rewrite_sids`），店铺打上 `erp_account / erp_account_name`。**写操作跨两个账号直接拒绝**。某个账号失败只记进 `_account_errors`，不拖垮别的账号。
4. 每个账号独立的令牌文件（`lingxing_token.<id>.json`）、连接状态、失败通知去重、限流器、令牌锁。
5. **`is_multi()` 为假时走原来的代码路径，逐字节相同**；缓存键也只在多账号时才带账号指纹。
6. 界面：店铺选择器按「ERP 账号 → 卖家账号 → 站点」分组（`lib/storeGroups.ts` + `ds` 的 Select / MultiSelect 分组头，多选可整组勾选）；领星设置里「更多领星账号」折叠项管理增删、测试、停用。

**其它 ERP**：业务层（经营分析、规则引擎、工单、巡检、Agent 工具）读的是「领星形状」的数据集（店铺、产品表现、广告报表、搜索词…），不关心数据来自哪家。所以接别的 ERP **不用重做一套**：账号表已有 `provider` 字段，给新 ERP 写一个适配器，把它的接口转成同样的数据集即可。没现在就写，是因为积加 / 马帮 / 易仓 / 店小秘的开放接口文档都要开发者账号登录后才能看，凭猜写字段违反「没核实不写」。

## 理由
- 否掉「每个账号单独一套实例」：要的就是一个地方看全部店铺。
- 否掉「SID 改成 (账号, SID) 复合键」：牵动数据仓、缓存、工单、广告审计等十几处表结构和接口，老数据要迁移；偏移编号只在网关一处做，其余代码无感。
- 1 亿的偏移量远大于领星 SID 的量级（本机生产实测 11 个店铺 SID 在 1863~1876），不会撞。

## 后果
- 新增接口：`GET/POST /lingxing/accounts`、`POST /lingxing/accounts/{id}/test`、`DELETE /lingxing/accounts/{id}`、`POST /lingxing/accounts/primary-name`（能力表已登记）。
- 坑：`lingxing_openapi` 里的数据目录必须**现取**（`_data_dir()`），不能用模块级的 `settings` —— 有测试会 reload(config)，模块攥着旧对象会把令牌写到别的目录。
- 经营分析的 `bi_stores` 多了 `group_key / group_name / erp_name` 三列。
