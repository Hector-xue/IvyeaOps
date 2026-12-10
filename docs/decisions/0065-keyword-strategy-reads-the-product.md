# 0065 关键词策略先读懂产品再挑词；Listing 采集失败照实说

日期：2026-12-09

## 背景
用户拿一台**不带 Wi-Fi、不带蜂窝**的打猎相机（B0CB3Y1C5J）跑关键词策略，推荐里有 wifi、cellular 词，否定词也基本没有。
复查 0059 的实现：

1. **根本没读产品**：只拿标题做字面相关度，`product_content`（五点 / 描述 / 参数表）和 `product_customers_say`（买家评价）一次都没取。
   「产品有什么、没有什么、卖给谁、用在哪」完全不知道，含主词的 `cellular trail camera` 相关度满分照样进精准组。
2. **否定词只有两类**：领星高点击 0 单（多数人没接）和「free / used」这种意图词。和产品属性冲突的词一个都否不掉。
3. **出价表里和批量表里不一致**：表里显示推荐出价，批量表里是压线后的出价。
4. **数据源写死 Sorftime、分析写死全局智能体**，页面上不能选。

同一天用户的 Listing 任务第一步「采集」什么都没拿到：亚马逊直连被拦 5 次、浏览器也被拦，Sorftime 兜底从 `product_detail`
里读主图和五点 —— 这两样只在 `product_content` 里，于是只拿到标题，任务照样显示「完成」，后面几步无米下锅。

## 决策

**一、产品画像（`insight/product_profile.py`）：AI 抽取，程序核实。**
Listing 原文（标题 / 五点 / 描述 / 参数表）+ 买家评价主题 → AI 按固定结构抽出 规格 / 有什么 / **没有什么** / 人群 / 场景 / 容易混的别的产品。
每条结论程序再核一遍，核不过的丢掉并写进报告：
- 「有什么」「规格」要在原文里找得到出处（覆盖率 ≥ 80%）。
- 「没有什么」分两种：`explicit` 要原文里真有否定句（No Wi-Fi / does not include …）；`implicit`（同类常见、Listing 没提）
  自动写明「Listing 没提」。AI 给的某个说法在 Listing 里正面出现过（参数表写着 Wireless Technology: USB），
  **只剔除那个说法**，不整条丢 —— 整条丢曾让 wifi 词漏判。
- 和主词同义的说法不能当「没有」（否则会把主词自己否掉）。
- AI 不可用时退回纯程序版（只认原文里的否定句），并在报告里说明。

**二、逐词核对（`insight/keyword_fit.py`）：程序挡硬冲突，AI 判其余，程序兜底。**
- 程序：词里含「没有」的说法 → 属性冲突；前面带 no / non / without / free → 反而是本品的卖点（non cellular trail camera 加权）。
  含「别的产品」的说法 → 别的产品；Listing 自己也写了这个用途的只观察不否。
- AI 分批（60 个一批、并发 2）判 fit / conflict / other_product / audience / accessory / rival_brand / unclear；
  指名的竞品型号先想它主打什么（Tactacam Reveal 本身是蜂窝相机 → conflict）。
- 合并：程序判的冲突 / 否定说法以程序为准；Listing 写了的用途 AI 说别的产品也只观察；主词、核心词、店铺 ≥3 单的词不否。
- **否定匹配方式**：同一冲突说法挡的词，能否定词组就否定词组（用词里实际出现的写法，复数照搬）；
  要投的词里也含它（要投 non cellular trail camera 就不能否定词组 cellular）时改成逐个否定精准。AI 单独判的一律否定精准。

**三、数据源走协议（`insight/keyword_sources.py`）。** `KeywordSource.ready / estimate / open` + 一次任务一个 `KeywordSession`
（product / own_terms / keyword / rival_terms / extends）。注册表 `SOURCES`，`/insight/options` 列出主数据源、补充词源、可选智能体，
没就绪的也列出来并写明缺什么。目前只有 Sorftime 能当主数据源（要能反查 ASIN 流量词和读 Listing），卖家精灵 / 自定义源作补充词源。

**四、分析用哪个智能体可选**：`insight/ai.py` 的 `interpret / structured` 收 `agent`，空 = 跟随全局。

**五、出价表里表外一致**：表里显示的就是批量表里的出价；压线了标出来，并写「按推荐出价投主词需要的目标 ACoS」。

**六、拆文件**：`keywords.py`（定方案）/ `keywords_report.py`（写报告）/ `keyword_spec.py`（分组、阶段、配额，两者共用，免成环）/
`keyword_text.py`（纯文本工具）/ `keyword_fit.py` / `keyword_sources.py` / `product_profile.py`。

**七、Listing 采集**：Sorftime 兜底改读 `product_detail`（标题 / 品牌）+ `product_content`（主图组 / 五点），只补亚马逊没拿到的；
返回的 ASIN 对不上就不用；三层都没拿到任何东西时**任务失败**并逐层写明原因（被拦 / 没装浏览器 / Sorftime 无数据），
页面按实际图数提示并列出每层经过（`scrape_notes`）。

## 验证
生产配置真跑 B0CB3Y1C5J（US，售价 31.99，目标 ACoS 15%）：画像认出「没有 Wi-Fi & App（Listing 明说）/ 没有蜂窝 / 不含 SD 卡 / 没有太阳能 / 不是 940nm 无光 / 不是 4K」；
86 个候选词判不该投 44 个，37 个入组，43 个否定词（wifi、app 否定词组；cellular 系列因要投 non cellular 改否定精准；Tactacam Reveal / Moultrie Edge 3 / Spypoint Flex 等蜂窝型号否定精准）；
入组词里没有任何 wifi / cellular / security camera 词；表里出价与批量表一致。

## 后果
- 每次多 3 次 Sorftime 调用（detail / content / customers_say，约 3 点）和两轮 AI（画像一次 + 逐词 2~5 批）。
- AI 判词有随机性，两次跑「判不该投」的数量会差几个；程序挡的硬冲突是确定的。
- 新加数据源 = 实现 `KeywordSource` + 登记进 `SOURCES`，不改 keywords.py。
