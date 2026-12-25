(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const state = { mode: "chat", busy: false, health: null, session: null, preferences: null, selectedFile: null, recognition: null, activePlan: null, activeJob: null };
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
      if (result.plan && Object.keys(result.plan).length) state.activePlan = result.plan;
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
            if (approved.action !== "start_autofilm") throw new Error("Owner approval was not accepted by the server.");
            await startApprovedFilm(approved.plan || state.activePlan || result.plan);
          } catch (error) { log("assistant", "Auto Film start failed: " + error.message); start.disabled = false; }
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

  async function startApprovedFilm(plan) {
    const p = plan || {};
    const supported = ["youtube-long","youtube-shorts","instagram-reels","documentary","nature-documentary","investigative-documentary","science-documentary","biography","mystery-documentary","travel-documentary","crime-documentary","cinematic-movie","short-film","historical-film"];
    const pref = state.preferences || {};
    const formatId = p.format_id || (pref.format === "youtube-short" ? "youtube-shorts" : pref.format === "instagram-reel" ? "instagram-reels" : "youtube-long");
    if (!supported.includes(formatId)) throw new Error("This format is not enabled in the verified Auto Film pipeline: " + formatId);
    const topic = String(p.topic || "").trim();
    if (topic.length < 3) throw new Error("A valid topic is required before starting.");
    const voiceValue = String(p.voice || pref.voice || "Pratham").toLowerCase();
    if (voiceValue === "none") throw new Error("Choose Pratham or Priyamvada for this Auto Film pipeline.");
    const languageValue = String(pref.language || "Hindi").toLowerCase();
    if (languageValue === "bilingual") throw new Error("Auto Film currently accepts Hindi or English separately, not Bilingual.");
    const videoFormat = ["youtube-shorts","instagram-reels"].includes(formatId) ? "short" : formatId === "youtube-long" ? "long" : ["cinematic-movie","short-film"].includes(formatId) ? "film" : "documentary";
    const aspectValue = p.aspect_ratio || (videoFormat === "short" ? "9:16" : "16:9");
    const aspect = aspectValue === "9:16" ? "portrait" : "landscape";
    const logoFile = $("watermarkPng").files && $("watermarkPng").files[0];
    let logoData = "";
    if (logoFile) {
      if (logoFile.type !== "image/png" || logoFile.size > 5 * 1024 * 1024) throw new Error("Watermark PNG must be 5 MB or smaller.");
      logoData = await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result||""));reader.onerror=()=>reject(new Error("Could not read watermark PNG."));reader.readAsDataURL(logoFile);});
    } else if (pref.watermark_png_path) {
      const savedLogo = await fetch(pref.watermark_png_path, {credentials:"same-origin"});
      if (!savedLogo.ok) throw new Error("Saved PNG watermark could not be loaded.");
      const blob = await savedLogo.blob();
      logoData = await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result||""));reader.onerror=()=>reject(new Error("Could not read saved PNG watermark."));reader.readAsDataURL(blob);});
    }
    $("chatStatus").textContent = "Owner approval accepted · queueing the real Auto Film pipeline…";
    const response = await request("/api/phase2/auto-film", {
      method:"POST",
      headers:{"Content-Type":"application/json","X-SINTU-Owner-Zero-Cost-Confirm":"yes"},
      body:JSON.stringify({
        topic, video_format:videoFormat, target_duration_minutes:Math.max(1,Math.min(180,Number(p.duration_minutes||5))),
        language:languageValue==="english"?"english":"hindi", tone:"cinematic documentary", provider:"auto",
        visual_style:String(p.visual_style||"2d").toLowerCase(), voice:voiceValue==="priyamvada"?"priyamvada":"pratham",
        rate:"+0%", aspect, watermark_text:$("watermarkText").value.trim()||"SINTU AI",
        watermark_position:$("watermarkCorner").value, watermark_opacity:Number($("watermarkOpacity").value)/100,
        watermark_logo_data:logoData
      })
    });
    if (!response.job_id) throw new Error("Server did not return an Auto Film job ID.");
    state.activeJob = response.job_id;
    await request("/api/studio-flow/guide/job",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_id:response.job_id})});
    log("assistant","Real Auto Film job queued. Job ID: "+response.job_id+". Paid APIs remain locked; no MP4 is claimed until the server reports a verified render.");
    pollJob(response.job_id);
  }
  async function pollJob(jobId) {
    if (state.activeJob !== jobId) return;
    try {
      const job = await request("/api/phase2/auto-film/"+encodeURIComponent(jobId));
      const progress = Math.max(0,Math.min(100,Number(job.progress||0)));
      $("chatStatus").textContent = "Auto Film · "+String(job.status||"running").toUpperCase()+" · "+progress+"% · "+String(job.message||"");
      if (job.status === "completed") {
        state.activeJob = null;
        const video = job.result && job.result.video;
        if (video && video.url) log("assistant","Verified MP4 ready: "+video.url);
        else log("assistant","Job completed, but no verified MP4 URL was returned.");
        return;
      }
      if (job.status === "failed" || job.status === "cancelled") {
        state.activeJob = null; log("assistant","Auto Film "+job.status+": "+String(job.error||job.message||"No details")); return;
      }
    } catch(error) {
      $("chatStatus").textContent = "Auto Film status check failed: "+error.message;
    }
    window.setTimeout(()=>pollJob(jobId),4000);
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
      $("watermarkCorner").value = String(state.preferences.watermark_corner || "bottom_right").replaceAll("-", "_");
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
  $("providerButton").addEventListener("click",()=>{
    const menu=$("providerMenu"); menu.hidden=!menu.hidden;
    $("providerButton").setAttribute("aria-expanded",String(!menu.hidden));
  });
  $("providerMenu").addEventListener("click",e=>{
    const choice=e.target.closest("[data-provider-choice]"); if(!choice)return;
    $("providerMenu").hidden=true; $("providerButton").setAttribute("aria-expanded","false");
    if(choice.dataset.providerChoice==="pro") $("chatStatus").textContent="Pro is locked. Paid APIs remain disabled until the Owner explicitly enables paid upgrades after revenue confirmation.";
    else $("chatStatus").textContent="Free provider route selected for display: "+choice.textContent+". The server controls the actual configured provider and fallback.";
  });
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