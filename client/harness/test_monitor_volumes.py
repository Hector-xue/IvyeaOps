"""Verify the real server-monitor component with synthetic volume snapshots."""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_volume_layout_and_refresh(page, width):
    page.goto("/servmon", width)
    page.wait("document.querySelectorAll('.smx-volume').length === 3")
    rows = page.js("[...document.querySelectorAll('.smx-volume')].map(e=>e.innerText)")
    assert "ext4" in rows[0] and "59.6%" in rows[0] and "可用" in rows[0]
    assert "/data" in rows[1] and "94.0%" in rows[1] and "空间不足" in rows[1]
    assert "/media/archive" in rows[2] and "未挂载" in rows[2] and "GiB" not in rows[2]
    columns = page.js("new Set([...document.querySelectorAll('.smx-volume')].map(e=>e.offsetLeft)).size")
    assert columns == 1 if width < 800 else columns > 1
    page.capture(f"volumes-{width}", ".smx-volumes")
    if width == 390:
        page.js("""window.__metricSnapshot = async path => {
          if (path === '/monitor/snapshot') throw new Error('synthetic offline');
        }; true""")
        page.wait("document.querySelector('.smx')?.innerText.includes('显示上次快照')")
        assert page.js("document.querySelectorAll('.smx-volume').length") == 3
        page.js("""window.__metricSnapshot = async path => {
          if (path !== '/monitor/snapshot') return;
          const disk = {mount:'/', status:'inaccessible', fstype:'overlay', total:null,
                        free:null,used:null,percent:null,total_hardware:null,percent_hardware:null};
          return {cpu:{percent:2,count:2,load_1m:0},memory:{used:30,total:100,percent:30,percent_used_raw:30},
            disk,disks:[disk],disk_scope:'container',disk_scan_failed:true,
            network:{bytes_recv_rate:1,bytes_sent_rate:1,interface:'eth0'},uptime_seconds:1};
        }; true""")
        page.wait("document.querySelector('.smx-volumes')?.innerText.includes('仅容器内可见卷')")
        message = page.js("document.querySelector('.smx-volumes').innerText")
        assert "不可访问" in message and "采集失败" in message and "/data" not in message
        assert not page.js("document.querySelector('.smx-volume .gauge-row') !== null")
    assert not page.errors, page.errors
