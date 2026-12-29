"""经营分析（BI）：本地数据仓 + 同步 + 查询。

* :mod:`warehouse` —— SQLite 表结构与读写（``data_dir/bi-scoped.sqlite3``，旧库离线只读核对）
* :mod:`source`    —— 数据源：把领星「产品表现」的一天一店拉下来、规整成行
* :mod:`sync`      —— 后台同步：回填、近几天重拉、连不上就暂停
* :mod:`query`     —— 总览 / 明细 / 导出的聚合查询

设计见 ADR-0039。
"""
