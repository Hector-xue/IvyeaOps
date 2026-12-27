"""Check both ad report selectors and drag/drop rejection. No real files or analysis."""
import pytest
import test_digital_employee as digital


capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_ad_report_input_formats(page, width):
    _check_report_preview(page, width, "full")


def _check_report_preview(page, width, reply):
    page.goto("/tools", width, "&qaAdPreview=" + reply)
    page.wait("document.querySelector('.ad-audit-drop input[type=file]')")
    formats = [".xlsx", ".xlsm", ".csv"]
    assert page.js("document.querySelector('.ad-audit-drop input').accept.split(',')") == formats
    hint = page.js("document.querySelector('.ad-audit-drop .tlx-drop-sub').innerText")
    assert " / ".join(formats) in hint and ".tsv" not in hint and ".xls " not in hint
    # Observe multipart assembly before the harness returns the preview.
    page.js(r"""
        window.__ad = document.querySelector('.ad-audit-drop').closest('section');
        window.__messages = [];
        window.alert = message => window.__messages.push(message);
        window.__files = [];
        const append = FormData.prototype.append;
        FormData.prototype.append = function(...args) {
            if (args[0] === 'file') window.__files.push(args[1].name);
            return append.apply(this, args);
        };
        window.__pick = (name, drop) => {
            const data = new DataTransfer();
            data.items.add(new File(["Date,Clicks\n2026-05-02,4\n"], name));
            if (drop) {
                window.__ad.querySelector('.ad-audit-drop').dispatchEvent(
                    new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: data}));
                return;
            }
            const input = window.__ad.querySelector('input[type=file]');
            input.files = data.files;
            input.dispatchEvent(new Event('change', {bubbles: true}));
        };
        window.__pick('unsupported.tsv', true)
    """)
    assert page.js("window.__files") == []
    page.js("window.__pick('input.CSV', false)")
    page.wait("window.__ad.querySelector('[title^=\"上传同一 ASIN\"]')")
    assert page.js("window.__ad.querySelector('input[type=file]').accept.split(',')") == formats
    assert page.js("window.__ad.querySelector('tbody').innerText.includes('input.CSV')")
    runner = "window.__ad.querySelector('.xsel-wrap[aria-haspopup=listbox]')"
    assert page.js(runner + ".getAttribute('aria-disabled')") == ("true" if reply == "missing" else None)
    assert ("自动" if reply == "missing" else "跟随全局") in page.js(runner + ".innerText")
    page.js("window.__pick('unsupported.xls', false)")
    assert page.js("window.__files") == ["input.CSV"]
    messages = page.js("window.__messages")
    assert len(messages) == 2 and all(" / ".join(formats) in text for text in messages)
    assert not page.errors
