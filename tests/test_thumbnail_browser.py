"""Browser regression test for the local thumbnail composer (no paid APIs)."""
from pathlib import Path
import sys
import subprocess

# Android/Termux has no bundled Playwright Chromium. Exercise the actual
# thumbnail handler with Node and a simulated DOM there; CI runs Chromium.
ANDROID = sys.platform == "android" or hasattr(sys, "getandroidapilevel")

ROOT = Path(__file__).resolve().parents[1]


def test_thumbnail_browser_handler_with_node():
    """Run the real thumbnail handler in a deterministic DOM harness on every OS."""
    source = (ROOT / "app/static/studio_flow.js").read_text(encoding="utf-8")
    start = source.index('  let thumbUrl = "";')
    end = source.index("\n\n})();", start)
    handler = source[start:end]
    subprocess.run(
        ["node", "-e", NODE_HARNESS],
        input=handler,
        text=True,
        check=True,
        timeout=30,
    )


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
