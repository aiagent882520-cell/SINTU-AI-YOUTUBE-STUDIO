"""Browser regression test for the local thumbnail composer (no paid APIs)."""
from pathlib import Path
import sys
import subprocess

# Android/Termux has no bundled Playwright Chromium. Exercise the actual
# thumbnail handler with Node and a simulated DOM there; CI runs Chromium.
ANDROID = sys.platform == "android" or hasattr(sys, "getandroidapilevel")

ROOT = Path(__file__).resolve().parents[1]


def test_thumbnail_browser():
    """Use real Chromium in the dedicated browser job, with a Node harness fallback."""
    source = (ROOT / "app/static/studio_flow.js").read_text(encoding="utf-8")
    html = (ROOT / "app/static/studio_flow.html").read_text(encoding="utf-8")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        start = source.index('  let thumbUrl = "";')
        end = source.index("\n\n})();", start)
        subprocess.run(
            ["node", "-e", NODE_HARNESS],
            input=source[start:end],
            text=True,
            check=True,
            timeout=30,
        )
        return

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
        start = source.index('  let thumbUrl = "";')
        end = source.index("\n\n})();", start)
        page.add_script_tag(content=source[start:end])
        page.locator("#thumbMake").dispatch_event("click")
        assert "Select a JPG" in page.evaluate("window.thumbErrors[0]")
        png = page.evaluate("""() => {
          const c = document.createElement('canvas'); c.width=640; c.height=480;
          const ctx=c.getContext('2d'); ctx.fillStyle='#567890'; ctx.fillRect(0,0,640,480);
          return c.toDataURL('image/png').split(',')[1];
        }""")
        import base64
        page.locator("#thumbImage").set_input_files({
            "name": "test.png", "mimeType": "image/png", "buffer": base64.b64decode(png)
        })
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


# This is a handler regression test, not a real browser/canvas rendering test.
NODE_HARNESS = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(0, 'utf8');
let click, drawn = [], revoked = [], serial = 0;
const ctx = {
  clearRect(){}, drawImage(...a){drawn.push(a)}, fillRect(){},
  createLinearGradient(){return {addColorStop(){}}},
  measureText(s){return {width:s.length*30}},
  strokeText(){}, fillText(s){drawn.push(s)}
};
const elements = {
  thumbImage:{files:[]}, thumbTitle:{value:''},
  thumbCanvas:{hidden:true,getContext(){return ctx},
    toBlob(cb,type){cb({type})}},
  thumbDownload:{hidden:true}, thumbStatus:{textContent:''}
};
const sandbox = {
  $:id=>elements[id], run:(id,fn)=>{assert.equal(id,'thumbMake');click=fn},
  URL:{createObjectURL(){return 'blob:test-'+(++serial)},revokeObjectURL(u){revoked.push(u)}},
  Image:class {constructor(){this.width=640;this.height=480} async decode(){}}
};
vm.runInNewContext(source,sandbox);
(async()=>{
  await assert.rejects(click(),/Select a JPG/);
  elements.thumbImage.files=[{type:'image/png',size:16*1024*1024}];
  await assert.rejects(click(),/15 MB/);
  elements.thumbImage.files=[{type:'image/png',size:100}];
  await assert.rejects(click(),/headline/);
  elements.thumbTitle.value='Ancient temples';
  await click();
  assert.equal(elements.thumbCanvas.hidden,false);
  assert.equal(elements.thumbDownload.hidden,false);
  assert.match(elements.thumbDownload.href,/^blob:/);
  assert.match(elements.thumbStatus.textContent,/Thumbnail ready/);
  assert.ok(drawn.includes('Ancient temples'));
  assert.ok(revoked.length>=1);
  const previous=elements.thumbDownload.href;
  await click();
  assert.ok(revoked.includes(previous));
  elements.thumbTitle.value='x'.repeat(100);
  await assert.rejects(click(),/Headline too long/);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
