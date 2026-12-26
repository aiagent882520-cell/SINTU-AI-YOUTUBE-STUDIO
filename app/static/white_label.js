(() => {
  "use strict";
  const vendorPattern = /(?:Google\s+AI\s+Studio|Google\s+Flow|edge[- ]tts|e[- ]?speak(?:\s+NG)?|Cloudflare(?:\s+Workers\s+AI)?|FLUX(?:\s+Schnell)?|Groq|Piper|FFmpeg|Gemini(?:[- ][A-Za-z0-9_.-]+|\s+Free(?:\s+Vision)?)?|ComfyUI|Ollama|Wikimedia(?:\s+Commons)?|OpenAI|ChatGPT|Veo(?:\s+3(?:\.1)?)?|Kling|Runway|HeyGen|D[- ]?ID)/gi;
  const clean = value => String(value || "").replace(vendorPattern, "SINTU AI service");
  const scrub = node => {
    if (node.nodeType === Node.TEXT_NODE) {
      if (node.parentElement?.closest("[data-owner-diagnostics],#ownerDiagnostics,[data-white-label-skip]")) return;
      const next = clean(node.nodeValue);
      if (next !== node.nodeValue) node.nodeValue = next;
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches("script,style,textarea,[data-white-label-skip]") || node.closest("[data-owner-diagnostics],#ownerDiagnostics")) return;
    for (const attr of ["title","aria-label","placeholder","alt"]) {
      const value = node.getAttribute(attr);
      if (value && clean(value) !== value) node.setAttribute(attr, clean(value));
    }
    if (!node.matches("input")) node.childNodes.forEach(scrub);
  };
  const start = async () => {
    let role = "";
    try {
      const response = await fetch("/api/auth/session", {credentials:"same-origin",cache:"no-store"});
      if (response.ok) role = String((await response.json()).role || "").toLowerCase();
    } catch (_) {}
    if (role === "owner") return;
    scrub(document.body);
    new MutationObserver(records => records.forEach(record => {
      if (record.type === "characterData") scrub(record.target);
      else record.addedNodes.forEach(scrub);
    })).observe(document.body, {subtree:true,childList:true,characterData:true});
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once:true});
  else start();
})();
