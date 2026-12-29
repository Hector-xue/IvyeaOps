"""An incomplete runner reply must not discard an uploaded preview."""
import pytest
import test_digital_employee as digital
from test_ad_formats import _check_report_preview

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_ad_report_missing_runners(page, width):
    _check_report_preview(page, width, "missing")
