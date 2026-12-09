"""Listing 工作台业务层（2026-12-08 从 routers/listing 拆出，见 docs/decisions/0062）。

模块划分：
- common       共享基础（DB / 解析 / 产品上下文 / 白底检测 / 图片字节）
- ai           统一文本链 + 统一视觉链入口
- jobs         通用后台任务引擎（sqlite 持久化 + 进度事件）
- projects     项目 CRUD / 产品信息 / 素材图
- scrape       ASIN 采集（curl 直连 → 本机无头浏览器 → sorftime，全程零 Docker）
- analyze      AI 深度分析
- copywriting  文案管线（项目 job + 兼容 copy-jobs）
- copy_rules   文案长度硬规则（标题 75 / 商品亮点 125 / Search Terms 249 字节），纯函数
- competitor_teardown  竞品拆解：抓竞品原文 + 主图，程序算结构、模型拆打法与空白点
- product_truth  多张产品真值：角色 + 每张分镜挑哪几张参考，纯函数
- visuals      套图策划 / 计划规范化 / 质检复核
- images       生图执行（提交 / 轮询 / 质检 / 自动重画 / 批量）
- export       成图导出（PSD 分层文件）

HTTP 路由在 routers/listing，只做参数解析与响应包装。
"""
