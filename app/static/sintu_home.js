(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const state = { mode: "chat", busy: false, health: null, session: null, preferences: null, selectedFile: null, recognition: null };
  const log = (role, value) => {
    const node = document.createElement("div");
    node.className = "chat-message " + role;
    node.textContent = String(value || "");
    $("chatLog").append(node);
    node.scrollIntoView({block:"nearest",behavior:"smooth"});
  };
  async function request(url, options={}) {
    const response = await fetch(url, {credentials:"same-origin", ...options});
    const type = response.headers.get("content-type") || "";
    const data = type.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) throw new Error(data.detail || data.message || ("Request failed ("+response.status+")"));
    return data;
  }
  function setMode(mode) {
    state.mode = mode;
    $("chatMode").classList.toggle("selected", mode === "chat");
    $("taskMode").classList.toggle("selected", mode === "task");
    $("chatMode").setAttribute("aria-pressed", String(mode === "chat"));
    $("taskMode").setAttribute("aria-pressed", String(mode === "task"));
    $("messageInput").placeholder = mode === "task" ? "Describe video task..." : "Ask SINTU AI...";
  }
  async function sendMessage(text) {
    const message = String(text || $("messageInput").value).trim();
    if (!message || state.busy) return;
    state.busy = true;
    $("sendButton").disabled = true;
    $("chatStatus").textContent = "Thinking… · Free AI ₹0";
    $("hero").hidden = true;
    log("user", message + (state.selectedFile ? "\nAttachment selected: " + state.selectedFile.name : ""));
    $("messageInput").value = "";
    try {
      const result = await request("/api/studio-flow/guide/chat", {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({message, mode:state.mode})
      });
      log("assistant", result.output || "SINTU AI returned an empty response.");
      $("chatStatus").textContent = "Provider · " + (result.provider || "Free AI") + " · ₹0";
      if (result.plan_ready && result.plan) {
        const start = document.createElement("button");
        start.type = "button"; start.className = "primary-button";
        start.textContent = "शुरू करें · Start Video (₹0)";
        start.addEventListener("click", async () => {
          start.disabled = true;
          try {
            const approved = await request("/api/studio-flow/guide/chat", {
              method:"POST", headers:{"Content-Type":"application/json"},
              body:JSON.stringify({message:"OK START", mode:"task"})
            });
            log("assistant", approved.output || "Owner approval response received.");
            if (approved.action === "start_autofilm") {
              log("assistant", "Approval accepted. The current Auto Film start adapter must confirm job submission before claiming a render has started.");
            }
          } catch (error) { log("assistant", "Start approval failed: " + error.message); start.disabled = false; }
        });
        $("chatLog").append(start);
      }
      state.selectedFile = null; $("attachment").value = "";
    } catch (error) {
      log("assistant", "अभी free AI request पूरी नहीं हो सकी: " + error.message);
      $("chatStatus").textContent = "Free AI provider unavailable · ₹0 mode remains active";
    } finally {
      state.busy = false; $("sendButton").disabled = false;
    }
  }
  function showProfile() {
    $("profileBackdrop").hidden = false;
    loadProfile();
  }
  function readiness(label, ready, detail) {
    const row = document.createElement("div"); row.className = "readiness-item";
    const name = document.createElement("span"); name.textContent = label;
    const status = document.createElement("span"); status.style.display="flex"; status.style.alignItems="center"; status.style.gap="6px";
    const dot = document.createElement("i"); dot.className = "state-dot " + (ready === true ? "ready" : ready === false ? "off" : "");
    const text = document.createElement("span"); text.textContent = ready === true ? "Ready" : ready === false ? "Not ready" : "Unknown";
    status.append(dot,text); row.append(name,status);
    if(detail) row.title=detail;
    $("providerReadiness").append(row);
  }
  function paintReadiness(health) {
    $("providerReadiness").replaceChildren();
    const p = health && health.providers || {};
    const text = p.text || {}, image = p.image || {}, voice = p.voice || {}, renderer = p.renderer || {};
    readiness("Groq", !!text.groq_configured && text.groq_model_allowlisted !== false && text.ready !== false, text.provider || "");
    readiness("Cloudflare FLUX", !!image.cloudflare_configured && image.cloudflare_quota_verified === true, image.provider || "Quota verification is reported separately");
    readiness("edge-tts", !!voice.edge_tts_ready, voice.provider || "");
    readiness("eSpeak NG", !!voice.espeak_ng_ready, "Local voice fallback");
    readiness("FFmpeg", !!renderer.ready, renderer.provider || "");
  }
  async function loadProfile() {
    $("ownerName").textContent = "Loading account…";
    $("ownerRole").textContent = "Checking authenticated session";
    $("providerReadiness").textContent = "Loading live /api/health data…";
    $("profileStatus").textContent = "";
    try {
      const [health, session] = await Promise.all([
        request("/api/health"), request("/api/auth/session")
      ]);
      let prefsResult = {};
      try { prefsResult = await request("/api/guide/preferences"); }
      catch (preferencesError) { $("profileStatus").textContent = "Watermark preferences could not be loaded: " + preferencesError.message; }
      state.health = health; state.session = session; state.preferences = prefsResult.preferences || {};
      $("ownerName").textContent = session.is_owner ? "Sintu Kumar" : (session.username || "Signed-in user");
      $("ownerRole").textContent = (session.role || "Unknown role") + (session.authenticated ? " · Authenticated" : " · Local session");
      $("providerLabel").textContent = (health.providers?.text?.provider || "Free AI") + " ₹0";
      paintReadiness(health);
      $("watermarkText").value = state.preferences.watermark_text || "SINTU AI";
      $("watermarkCorner").value = state.preferences.watermark_corner || "bottom-right";
      $("watermarkOpacity").value = String(Math.round(Number(state.preferences.watermark_opacity ?? 0.8) * 100));
      $("opacityValue").textContent = $("watermarkOpacity").value + "%";
      $("watermarkPngStatus").textContent = state.preferences.watermark_png_path ? "Saved PNG watermark is configured." : "No custom PNG watermark uploaded.";
    } catch (error) {
      $("ownerName").textContent = "Profile data unavailable";
      $("ownerRole").textContent = "Session or API request failed";
      $("providerReadiness").textContent = "Live readiness could not be loaded: " + error.message;
      $("profileStatus").textContent = "Profile is not blank; live data error is shown above.";
    }
  }
  $("menuButton").addEventListener("click", () => {
    const menu=$("sideMenu"); menu.hidden=!menu.hidden;
    $("menuButton").setAttribute("aria-expanded",String(!menu.hidden));
  });
  $("menuNewChat").addEventListener("click", () => { $("sideMenu").hidden=true; resetChat(); });
  $("newChatButton").addEventListener("click", resetChat);
  $("profileButton").addEventListener("click", showProfile);
  $("menuProfile").addEventListener("click", () => { $("sideMenu").hidden=true; showProfile(); });
  $("closeProfile").addEventListener("click", () => $("profileBackdrop").hidden=true);
  $("profileBackdrop").addEventListener("click", e => { if(e.target === $("profileBackdrop")) $("profileBackdrop").hidden=true; });
  $("chatMode").addEventListener("click",()=>setMode("chat"));
  $("taskMode").addEventListener("click",()=>setMode("task"));
  $("composer").addEventListener("submit", e => { e.preventDefault(); sendMessage(); });
  $("suggestions").addEventListener("click", e => { const b=e.target.closest("[data-prompt]"); if(b) sendMessage(b.dataset.prompt); });
  document.querySelector(".more-ideas").addEventListener("click", e => { const b=e.target.closest("[data-prompt]"); if(b) sendMessage(b.dataset.prompt); });
  $("attachment").addEventListener("change", e => {
    state.selectedFile=e.target.files && e.target.files[0] || null;
    if(state.selectedFile) $("chatStatus").textContent="Selected attachment: "+state.selectedFile.name+" (attach inspection is not yet connected to this chat endpoint).";
  });
  $("watermarkOpacity").addEventListener("input", e => $("opacityValue").textContent=e.target.value+"%");
  $("watermarkForm").addEventListener("submit", async e => {
    e.preventDefault();
    const payload = {...(state.preferences||{}), watermark_text:$("watermarkText").value.trim() || "SINTU AI",
      watermark_corner:$("watermarkCorner").value, watermark_opacity:Number($("watermarkOpacity").value)/100};
    try {
      const saved=await request("/api/guide/preferences",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      state.preferences=saved.preferences;
      $("watermarkStatus").textContent="Watermark settings saved to your authenticated account.";
    } catch(error) {$("watermarkStatus").textContent="Could not save settings: "+error.message;}
  });
  $("watermarkPng").addEventListener("change", async e => {
    const file=e.target.files && e.target.files[0]; if(!file) return;
    if(file.type!=="image/png" || file.size>2*1024*1024){$("watermarkPngStatus").textContent="Choose a PNG file no larger than 2 MB.";e.target.value="";return;}
    try {
      const saved=await request("/api/guide/preferences/watermark-png?filename="+encodeURIComponent(file.name),{method:"POST",headers:{"Content-Type":"image/png"},body:file});
      state.preferences={...(state.preferences||{}),...(saved.preferences||{})};
      $("watermarkPngStatus").textContent="PNG watermark uploaded and saved.";
    } catch(error) {$("watermarkPngStatus").textContent="PNG upload unavailable: "+error.message;}
  });
  $("clearCacheButton").addEventListener("click", async () => {
    $("profileStatus").textContent="Clearing old app caches and refreshing…";
    try {
      if("caches" in window) await Promise.all((await caches.keys()).map(key=>caches.delete(key)));
      if("serviceWorker" in navigator) await Promise.all((await navigator.serviceWorker.getRegistrations()).map(reg=>reg.unregister()));
      location.replace("/?refresh="+Date.now());
    } catch(error) {$("profileStatus").textContent="Cache reset failed: "+error.message;}
  });
  $("logoutButton").addEventListener("click", async () => {
    try { await request("/api/auth/logout",{method:"POST"}); } finally { location.replace("/login"); }
  });
  $("providerButton").addEventListener("click",()=>{showProfile();});
  $("upgradeButton").addEventListener("click",()=>{$("chatStatus").textContent="Pro is locked. Paid APIs remain disabled until the Owner explicitly enables paid upgrades after revenue confirmation.";});
  $("micButton").addEventListener("click",()=>{
    const Speech=window.SpeechRecognition||window.webkitSpeechRecognition;
    if(!Speech){$("chatStatus").textContent="Voice input is not supported in this browser.";return;}
    if(state.recognition){state.recognition.stop();state.recognition=null;return;}
    const rec=new Speech();state.recognition=rec;rec.lang="hi-IN";rec.interimResults=false;
    rec.onresult=e=>{$("messageInput").value=e.results[0][0].transcript;};
    rec.onerror=e=>$("chatStatus").textContent="Voice input error: "+e.error;
    rec.onend=()=>state.recognition=null;rec.start();
  });
  function resetChat() {
    $("chatLog").replaceChildren(); $("hero").hidden=false; $("messageInput").value="";
    $("chatStatus").textContent="Free AI · ₹0 mode · Paid APIs locked"; state.selectedFile=null;
  }
  setMode("chat");
  request("/api/health").then(health=>{state.health=health;$("providerLabel").textContent=(health.providers?.text?.provider||"Groq")+" ₹0";}).catch(()=>{$("providerLabel").textContent="Free AI";});
})();