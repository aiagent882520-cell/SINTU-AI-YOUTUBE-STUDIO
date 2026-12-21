"""Browser regression test for the local thumbnail composer (no paid APIs)."""
from pathlib import Path
import sys
import pytest

# Playwright does not ship an Android browser/driver for Termux.
# Run this real-browser regression in the dedicated Chromium CI workflow.
if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
    pytest.skip("Playwright Chromium is unsupported on Android/Termux; run thumbnail browser CI", allow_module_level=True)

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_thumbnail_browser():
    source = (ROOT / "app/static/studio_flow.js").read_text()
    html = (ROOT / "app/static/studio_flow.html").read_text()
    start = source.index('  let thumbUrl = "";')
    end = source.index('\n\n})();', start)
    handler = source[start:end]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html)
        page.evaluate("""() => {
          window.thumbErrors = [];
          window.$ = id => document.getElementById(id);
          window.run = (id, fn) => $(id).addEventListener('click', async () => {
            try { await fn(); } catch(e) { window.thumbErrors.push(e.message); }
          });
        }""")
        page.add_script_tag(content=handler)
        page.locator("#thumbMake").dispatch_event("click")
        assert "Select a JPG" in page.evaluate("window.thumbErrors[0]")
        png = page.evaluate("""() => {
          const c = document.createElement('canvas'); c.width=640; c.height=480;
          const ctx=c.getContext('2d'); ctx.fillStyle='#567890'; ctx.fillRect(0,0,640,480);
          return c.toDataURL('image/png').split(',')[1];
        }""")
        import base64
        page.locator("#thumbImage").set_input_files({"name":"test.png","mimeType":"image/png","buffer":base64.b64decode(png)})
        page.locator("#thumbTitle").fill("Ancient temples")
        page.locator("#thumbMake").dispatch_event("click")
        page.wait_for_function("document.getElementById('thumbStatus').textContent.includes('Thumbnail ready')")
        assert page.locator("#thumbCanvas").evaluate("(c) => c.width === 1280 && c.height === 720 && !c.hidden")
        assert page.locator("#thumbDownload").get_attribute("href").startswith("blob:")
        assert page.locator("#thumbDownload").get_attribute("download") == "sintu-thumbnail.jpg"
        assert page.evaluate("""async () => {
          const blob=await (await fetch(document.getElementById('thumbDownload').href)).blob();
          const img=await createImageBitmap(blob);
          return blob.type === 'image/jpeg' && img.width === 1280 && img.height === 720;
        }""")
        browser.close()
