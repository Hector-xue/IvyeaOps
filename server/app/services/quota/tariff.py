"""分时计价表：数据形状 + 「现在是哪一段、几点切换」的纯函数（前端 components/quota/format.ts 有同一份算法，
用来实时显示；这里的给测试和以后要按时段调度的后台任务用）。

表的形状（适配器给出，界面不认是哪一家）::

    {"tz_offset_h": 8, "tz_label": "北京时间",
     "weekdays": [0, 1, 2, 3, 4],            # 周一 = 0；只有这几天有高峰
     "peak": [[540, 720], [840, 1080]],      # 当天的分钟区间 [开始, 结束)
     "peak_label": "高峰", "off_label": "空闲", "off_note": "半价",
     "note": "法定节假日全天也是空闲价（这里不认节假日）"}
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple


def period_at(t: Dict[str, Any], ts: Optional[float] = None) -> Tuple[bool, float]:
    """(现在是不是高峰, 下一次切换的时刻)。"""
    ts = time.time() if ts is None else ts
    off = float(t.get("tz_offset_h") or 0) * 3600
    days = set(t.get("weekdays") or [])
    spans = sorted((int(a), int(b)) for a, b in t.get("peak") or [])
    local = ts + off
    day0 = local - (local % 86400)
    for d in range(0, 8):                                   # 最多往后看一周
        start = day0 + d * 86400
        wd = int((start // 86400 + 3) % 7)                  # 1970-01-01 是周四（=3）
        if wd not in days:
            continue
        for a, b in spans:
            s, e = start + a * 60, start + b * 60
            if s <= local < e:
                return True, e - off
            if local < s:
                return False, s - off
    return False, ts + 7 * 86400
