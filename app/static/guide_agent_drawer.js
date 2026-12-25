/* Dashboard Guide Agent drawer. Local-first chat; no paid API calls. */
(() => {
  const panel = document.createElement("aside");
  panel.id = "sintuGuideDrawer";
  panel.hidden = true;
  panel.setAttribute("aria-label", "SINTU Guide Agent");
  panel.innerHTML = `
    <header class="sgTopbar">
      <button type="button" id="sgMenu" aria-label="Open menu">=</button>
      <button type="button" id="sgProvider" aria-label="Provider and plan">SINTU AI ▾ <small>Groq ₹0</small></button><button type="button" id="sgNew" aria-label="New chat">✎</button><button type="button" id="sgUpgrade" class="sgFreePill">₹0 Free</button><span class="sgAvatar" aria-label="Owner">S</span>
    </header>
    <nav id="sgSidebar" hidden aria-label="SINTU navigation">
      <strong>SINTU AI · Workspace</strong><a href="/">New Chat</a><button type="button" id="sgHistory">Chat History</button><a href="/">Dashboard</a><a href="/phase1">Phase 1 · Research & Script</a><a href="/studio-flow">Studio Flow</a><a href="/photos">Photo Studio</a><button type="button" id="sgLibrary">My Video Library</button><a href="/phase2">Video Studio · Phase 2</a><button type="button" id="sgAgents">Agent 1 (21) / Agent 2 (61)</button><button type="button" id="sgOwnerSettings">Owner Settings</button>
      <p>₹0 mode active · Paid APIs locked</p>
    </nav>
    <section class="sgHero" id="sgHero">
      <div class="sgSpark" aria-hidden="true"><svg viewBox="0 0 64 64"><defs><linearGradient id="sgStarGradient"><stop stop-color="#42d9ff"/><stop offset=".55" stop-color="#638cff"/><stop offset="1" stop-color="#f5c96a"/></linearGradient></defs><path d="M32 3 38 25 61 32 38 39 32 61 25 39 3 32 25 25Z" fill="url(#sgStarGradient)"/><path d="M48 4 50 12 58 14 50 16 48 24 46 16 38 14 46 12Z" fill="#f5d98b"/></svg></div><h1>Hi Sintu, what's on your mind?</h1><div class="sgSuggestions"><button type="button" data-sg-suggest="Create a 3D Ship Documentary Short"><span>✧</span>Create a 3D Ship Documentary Short</button><button type="button" data-sg-suggest="Write a viral Hindi YouTube script"><span>✎</span>Write a viral Hindi YouTube script</button><button type="button" data-sg-suggest="Check latest video render status"><span>◷</span>Check latest video render status</button></div><details class="sgMoreIdeas"><summary>⌄ &nbsp; More ideas</summary><div><button type="button" data-sg-suggest="Create a YouTube thumbnail concept">Create a YouTube thumbnail concept</button><button type="button" data-sg-suggest="Improve my Photo Studio image">Improve a Photo Studio image</button><button type="button" data-sg-suggest="Add my SINTU AI watermark to a video">Add my SINTU AI watermark</button></div></details>
    </section>
    <div id="sgLog" role="log" aria-live="polite"></div>
    <p id="sgThinking" hidden aria-live="polite">Thinking… · Groq ₹0</p>
    <div class="sgModeSwitch" role="group" aria-label="Conversation mode">
      <button type="button" id="sgChatMode" aria-pressed="true">Chat</button>
      <button type="button" id="sgTaskMode" aria-pressed="false">Task</button>
    </div>
    <details id="sgPreferences" class="sgSettings"><summary>Task options · Voice, style & watermark</summary>
      <label>Language <select id="sgPrefLanguage"><option>Hindi</option><option>English</option><option>Bilingual</option></select></label>
      <label>Video format <select id="sgPrefFormat"><option value="youtube-long">YouTube Long</option><option value="youtube-short">YouTube Short</option><option value="instagram-reel">Instagram Reel</option><option value="facebook-video">Facebook Video</option></select></label>
      <label>Visual style <select id="sgPrefStyle"><option value="cinematic-documentary">Cinematic documentary</option><option value="educational">Educational</option><option value="storytelling">Storytelling</option><option value="devotional">Devotional</option><option value="comedy">Comedy</option><option value="minimal">Minimal</option></select></label>
      <label>Voice <select id="sgPrefVoice"><option>Pratham</option><option>Priyamvada</option><option value="none">No voice</option></select></label>
      <label>Watermark <select id="sgPrefWatermark"><option value="sintu-configured">Configured SINTU watermark</option><option value="text-fallback">Text fallback if asset missing</option></select></label>
      <label>Watermark text <input id="sgPrefWatermarkText" maxlength="60" value="SINTU AI"></label>
      <label>Watermark corner <select id="sgPrefWatermarkPosition"><option value="bottom_right">Bottom right</option><option value="bottom_left">Bottom left</option><option value="top_right">Top right</option><option value="top_left">Top left</option></select></label>
      <label>Watermark opacity <input id="sgPrefWatermarkOpacity" type="range" min="0.1" max="1" step="0.05" value="0.75"></label>
      <label>Custom transparent PNG <input id="sgPrefWatermarkPng" type="file" accept="image/png"></label>
      <label>Revenue priority <select id="sgPrefRevenue"><option value="high">High</option><option value="balanced">Balanced</option><option value="low">Low</option></select></label>
      <label><input id="sgPrefAutoPublish" type="checkbox"> Prefer automatic publishing (still requires separate Owner approval)</label>
      <p>₹0-cost mode · Paid APIs locked · Publishing separately gated.</p>
      <button id="sgPrefSave" type="button">Save preferences</button><p id="sgPrefStatus" role="status"></p>
    </details>
    <input id="sgFile" type="file" hidden accept="image/*,application/pdf,video/mp4,video/quicktime,video/x-matroska,video/webm,video/x-msvideo,.pdf,.mp4,.mov,.mkv,.webm,.avi">
    <p id="sgFileName"></p><div id="sgAttachmentPreview" hidden></div>
    <div class="sgComposer">
      <button type="button" id="sgAttach" aria-label="Attach image PDF or video">＋</button>
      <textarea id="sgInput" rows="1" placeholder="Ask SINTU AI..."></textarea>
      <button type="button" id="sgMic" aria-label="Voice input">🎙</button>
      <button type="button" id="sgSend" aria-label="Send">➤</button>
      <button type="button" id="sgStop" aria-label="Stop" disabled>■</button>
    </div>
    <p id="sgMicHint" role="status"></p>
    <input id="sgMode" type="hidden" value="content">
    <details class="sgHiddenLegacy"><summary>Advanced automation controls</summary>
      <label>Automation engine <select id="sgEngine"><option value="21">Agent 1 — 21 Automation</option><option value="61">Agent 2 — 61 Full Automation</option></select></label>
      <button type="button" id="sgAuto">Start selected automation</button><button type="button" id="sgCancel" disabled>Stop run</button>
      <progress id="sgProgress" max="100" value="0"></progress><p id="sgAutoStatus" role="status"></p>
    </details>
    <p id="sgStatus" role="status"></p>`;
  const style = document.createElement("style");
  style.textContent = `
#sintuGuideDrawer[hidden]{display:none!important}
#sintuGuideDrawer{position:fixed;inset:0;z-index:10000;width:100%;height:100dvh;max-width:100%;box-sizing:border-box;overflow:hidden;display:flex;flex-direction:column;gap:0;padding:env(safe-area-inset-top) 16px calc(12px + env(safe-area-inset-bottom));color:#f7f8fb;background:radial-gradient(ellipse 90% 48% at 50% 100%,#0a1a4f 0%,#09143d 32%,transparent 76%),linear-gradient(180deg,#000 0%,#000 55%,#030817 100%);border:0}
#sintuGuideDrawer *{box-sizing:border-box;min-width:0}
#sintuGuideDrawer .sgTopbar{height:56px;min-height:56px;display:flex;align-items:center;gap:9px;flex-shrink:0}
#sintuGuideDrawer button,#sintuGuideDrawer a{color:#eef1f8;background:transparent;border:0;border-radius:999px;padding:9px 10px;font:inherit;text-decoration:none;cursor:pointer}
#sintuGuideDrawer .sgTopbar #sgMenu{font-size:23px;width:28px;padding:0;text-align:left}
#sintuGuideDrawer .sgTopbar #sgProvider{flex:1;text-align:left;font-size:15px;font-weight:650;padding:5px 0}
#sintuGuideDrawer .sgTopbar small{display:inline;color:#9ca8bb;font-size:10px;margin-left:4px;font-weight:400}
#sintuGuideDrawer .sgTopbar #sgNew{font-size:20px;padding:7px}
#sintuGuideDrawer .sgFreePill{font-size:11px!important;font-weight:700;background:#1e3b8a!important;color:#fff!important;padding:7px 11px!important;white-space:nowrap}
#sintuGuideDrawer .sgAvatar{display:grid;place-items:center;width:30px;height:30px;flex:0 0 30px;border-radius:50%;background:#bd7954;color:#fff;font-weight:800}
#sintuGuideDrawer #sgSidebar{position:absolute;z-index:50;left:0;top:0;bottom:0;width:min(300px,86vw);padding:calc(18px + env(safe-area-inset-top)) 16px 20px;border:0;border-right:1px solid #252b3b;border-radius:0 20px 20px 0;background:#090d18;box-shadow:18px 0 48px #000b;display:grid;align-content:start;gap:7px;overflow:auto}
#sintuGuideDrawer #sgSidebar[hidden]{display:none}
#sintuGuideDrawer #sgSidebar strong{padding:8px 10px 14px}
#sintuGuideDrawer #sgSidebar a,#sintuGuideDrawer #sgSidebar button{text-align:left;background:transparent;border:0;border-radius:10px;padding:12px;color:#d5d9e3}
#sintuGuideDrawer #sgSidebar p{color:#9aa6ba;font-size:12px;padding:8px 10px}
#sintuGuideDrawer .sgHero{text-align:center;margin:auto 0 0;padding:10px 0 14px;flex:1;display:flex;flex-direction:column;justify-content:center;align-items:center;min-height:0}
#sintuGuideDrawer .sgSpark{height:76px;display:grid;place-items:center;margin-bottom:12px}
#sintuGuideDrawer .sgSpark svg{width:58px;height:58px;filter:drop-shadow(0 0 18px #2e8dff66)}
#sintuGuideDrawer .sgHero h1{font-size:clamp(27px,7vw,32px);font-weight:450;letter-spacing:-1.1px;line-height:1.16;margin:0 auto 28px;max-width:340px;color:#fff}
#sintuGuideDrawer .sgSuggestions{display:grid;gap:5px;width:100%;max-width:430px;margin:0 auto;text-align:left}
#sintuGuideDrawer .sgSuggestions button{display:flex;align-items:center;gap:15px;text-align:left;background:transparent;border:0;border-radius:10px;font-size:15px;padding:12px 4px;color:#e8ebf2;min-height:44px}
#sintuGuideDrawer .sgSuggestions button span{width:22px;flex:0 0 22px;text-align:center;color:#c5d0e3;font-size:19px}
#sintuGuideDrawer .sgMoreIdeas{width:100%;max-width:430px;text-align:left;font-size:13px;color:#b4b8c5;margin-top:8px}
#sintuGuideDrawer .sgMoreIdeas summary{padding:8px 4px;cursor:pointer;list-style:none}
#sintuGuideDrawer .sgMoreIdeas div{display:grid;gap:2px}
#sintuGuideDrawer .sgMoreIdeas button{text-align:left;color:#d4d9e4;padding:9px 5px;font-size:13px}
#sintuGuideDrawer #sgLog{flex:0 1 auto;min-height:0;max-height:45%;overflow:auto;overflow-x:hidden;white-space:pre-wrap;overflow-wrap:anywhere;padding:4px 0}
#sintuGuideDrawer #sgLog p{max-width:94%;padding:11px 13px;border-radius:16px;background:#17243a;margin:7px 0}
#sintuGuideDrawer #sgLog p:nth-child(even){margin-left:auto;background:#263348}
#sintuGuideDrawer #sgThinking{flex-shrink:0;color:#9ebcff;font-size:12px}
#sintuGuideDrawer .sgModeSwitch{display:flex;align-self:center;gap:2px;padding:3px;margin:0 auto 14px;border:0;border-radius:99px;background:transparent;flex-shrink:0}
#sintuGuideDrawer .sgModeSwitch button{min-width:78px;border:0;background:transparent;color:#b4b8c5;padding:9px 17px}
#sintuGuideDrawer .sgModeSwitch button[aria-pressed=true]{background:#1e1f24;color:#fff;font-weight:600}
#sintuGuideDrawer .sgComposer{display:flex;align-items:center;gap:8px;padding:8px 10px;border:0;border-radius:999px;background:#1b1d22;box-shadow:none;flex-shrink:0;min-height:60px;margin:0 auto;width:100%;max-width:640px}
#sintuGuideDrawer .sgComposer textarea{flex:1;resize:none;max-height:96px;min-height:40px;background:transparent;border:0;outline:0;color:#fff;padding:10px 2px;font:inherit;font-size:15px}
#sintuGuideDrawer .sgComposer textarea::placeholder{color:#9299a8}
#sintuGuideDrawer .sgComposer button{width:40px;height:40px;padding:0;display:grid;place-items:center;flex-shrink:0;color:#d7dce6;font-size:21px}
#sintuGuideDrawer #sgSend{width:44px;height:44px;background:linear-gradient(145deg,#2846a8,#1e3b8a);color:#fff;border:0;font-size:20px;font-weight:800}
#sintuGuideDrawer #sgStop{display:none}
#sintuGuideDrawer .sgSettings{max-height:35vh;overflow:auto;flex-shrink:0;border:1px solid #36465e;border-radius:12px;padding:8px;margin:8px auto;width:100%;max-width:640px}
#sintuGuideDrawer .sgSettings label{display:grid;gap:4px;margin:8px 0;font-size:12px}
#sintuGuideDrawer input,#sintuGuideDrawer select{max-width:100%;background:#17243a;color:white;border:1px solid #56657c;border-radius:8px;padding:8px}
#sintuGuideDrawer .sgPlanCard{border:1px solid #bd9447;border-radius:12px;padding:10px;background:#111d30}
#sintuGuideDrawer .sgStartVideo{display:block;width:100%;background:#1e3b8a!important;color:#fff!important;font-weight:800}
#sintuGuideDrawer .sgHiddenLegacy{display:none}
#sintuGuideDrawer .sgHiddenLegacy[open]{display:block;max-height:180px;overflow:auto}
#sintuGuideDrawer #sgStatus,#sintuGuideDrawer #sgAutoStatus,#sintuGuideDrawer #sgMicHint,#sintuGuideDrawer #sgFileName{font-size:11px;color:#aebbd0;flex-shrink:0;margin:4px auto;max-width:640px;width:100%}
#sintuGuideDrawer #sgAttachmentPreview{max-width:640px;width:100%;margin:4px auto}
#sintuGuideDrawer #sgAttachmentPreview img{max-width:110px;max-height:90px;border-radius:8px}
#sintuGuideDrawer .sgQuickActions{display:flex;flex-wrap:wrap;gap:5px}
#sintuGuideDrawer #sgThinking[hidden],#sintuGuideDrawer #sgStatus:empty,#sintuGuideDrawer #sgMicHint:empty,#sintuGuideDrawer #sgFileName:empty{display:none}
@media(max-width:430px){#sintuGuideDrawer{padding-left:14px;padding-right:14px}#sintuGuideDrawer .sgTopbar{gap:7px}#sintuGuideDrawer .sgTopbar small{display:none}#sintuGuideDrawer .sgHero h1{max-width:320px}}
  `;;
  const $ = id => document.getElementById(id);
  let controller = null, conversation = null, busy = false;
  let guideHistory = [], planReady = false, activePlan = {}, shouldRunConfirmedStart = false;
  const directorInstructions = `You are SINTU's conversational Film Director and Production Manager. Speak in the user's language, default Hindi/Hinglish. Do not start or claim to start any production until the user explicitly says OK START after seeing a complete production plan. First understand the request, then interview the user naturally like ChatGPT/Gemini: ask exactly ONE useful question per reply, never dump a questionnaire. Gather and confirm: subject/story and goal; format (2D documentary, 3D documentary, 3D long film, YouTube long, Short, Reel); platform and aspect ratio; target duration; audience; language and narration; visual treatment, characters and consistency; scene count/pacing; research depth, factual sources and uncertainty; voice; music/SFX; subtitles; SINTU watermark; source assets/attachments; copyright permissions; delivery quality and monetization objective. Reuse answers already given; infer safe defaults and state them for confirmation instead of asking again. For documentary claims require source-linked evidence and flag unverifiable claims. When essential details are complete, present a concise but complete Production Plan including format, duration, scene plan, story/script, visual pipeline, voice/audio, subtitles, rights checks, output and known provider limitations. End that reply with exactly PLAN_READY: YES. Until then end with PLAN_READY: NO. If user asks to change the plan, update it and ask for confirmation again. A request such as 'start' before PLAN_READY must not start anything. Never promise unavailable AI video, 3D rendering, quota, publishing, or earnings. Preserve zero-cost mode; paid services stay locked. Never publish or spend money; publishing always needs separate explicit Owner approval. Visual assets must be original or rights-cleared, text-free, with SINTU watermark added by renderer.`;
  const log = (who, message) => {
    const rendered=who+": "+message;
    const last=$("sgLog").lastElementChild;
    if((who==="Agent"||who==="Guide Director")&&last&&last.tagName==="P"&&last.textContent===rendered)return last;
    const p=document.createElement("p");p.textContent=rendered;$("sgLog").append(p);$("sgLog").scrollTop=$("sgLog").scrollHeight;return p;
  };
  const status = msg => $("sgStatus").textContent=msg;
  const welcome = () => { guideHistory=[]; planReady=false; $("sgLog").replaceChildren();log("Agent","Welcome to Sintu AI YouTube Studio Agent. बताइए, आज क्या बनाना चाहते हैं? मैं पहले आपकी जरूरत समझूँगा, एक-एक सवाल पूछूँगा और पूरा Production Plan दिखाने के बाद ही आपके OK START पर काम शुरू होगा."); };
  const open = () => {panel.hidden=false;document.body.style.overflow="hidden";if(!$("sgLog").children.length)welcome();loadPreferences();$("sgInput").focus();};
  async function loadPreferences(){
    try{
      const d=await request("/api/guide/preferences");
      const p=d.preferences||{};
      $("sgPrefLanguage").value=p.language||"Hindi";
      $("sgPrefFormat").value=p.format||"youtube-long";
      $("sgPrefStyle").value=p.visual_style||"cinematic-documentary";
      $("sgPrefVoice").value=p.voice||"Pratham";
      $("sgPrefWatermark").value=p.watermark||"sintu-configured";
      $("sgPrefRevenue").value=p.revenue_priority||"high";
      $("sgPrefAutoPublish").checked=Boolean(p.auto_publish);
      $("sgPrefStatus").textContent="Preferences loaded.";
    }catch(e){$("sgPrefStatus").textContent="Preferences load नहीं हुए: "+e.message;}
  }
  $("sgPrefSave").onclick=async()=>{
    $("sgPrefSave").disabled=true;$("sgPrefStatus").textContent="Saving…";
    try{
      await request("/api/guide/preferences",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({
        language:$("sgPrefLanguage").value,format:$("sgPrefFormat").value,
        visual_style:$("sgPrefStyle").value,voice:$("sgPrefVoice").value,
        watermark:$("sgPrefWatermark").value,copyright_mode:"original-and-rights-cleared",
        cost_mode:"zero-cost",revenue_priority:$("sgPrefRevenue").value,
        auto_publish:$("sgPrefAutoPublish").checked
      })});
      $("sgPrefStatus").textContent="Saved. Guide Agent will use these preferences.";
    }catch(e){$("sgPrefStatus").textContent="Save failed: "+e.message;}
    finally{$("sgPrefSave").disabled=false;}
  };

  let guideMode = "chat";
  $("sgMenu").onclick=()=>{$("sgSidebar").hidden=!$("sgSidebar").hidden;};
  $("sgChatMode").onclick=()=>{guideMode="chat";$("sgMode").value="content";$("sgChatMode").setAttribute("aria-pressed","true");$("sgTaskMode").setAttribute("aria-pressed","false");$("sgInput").placeholder="Ask SINTU AI...";$("sgPreferences").open=false;};
  $("sgTaskMode").onclick=()=>{guideMode="task";$("sgMode").value="long-video";$("sgChatMode").setAttribute("aria-pressed","false");$("sgTaskMode").setAttribute("aria-pressed","true");$("sgInput").placeholder="Describe video task...";};
  $("sgAttach").onclick=()=>$("sgFile").click();
  $("sgProvider").onclick=()=>status("Active provider: Groq ₹0 · Gemini Free fallback · Pro 🔒 Locked. Paid APIs are disabled.");$("sgUpgrade").onclick=()=>status("Free ₹0 is active. Pro is Paid Locked; no charge or paid API request can be made here.");
  $("sgOwnerSettings").onclick=()=>{$("sgSidebar").hidden=true;$("sgPreferences").open=true;};
  $("sgAgents").onclick=()=>{$("sgSidebar").hidden=true;$("sgEngine").closest("details").open=true;};
  $("sgHistory").onclick=async()=>{ $("sgSidebar").hidden=true; try{const saved=await request("/api/studio-flow/guide/history");$("sgLog").replaceChildren();(saved.messages||[]).forEach(item=>log(item.role==="user"?"आप":"SINTU",item.content||""));if(!(saved.messages||[]).length)log("SINTU","अभी कोई saved chat history नहीं है।");status("SQLite Owner chat history loaded.");}catch(error){status("Chat history load नहीं हुई: "+error.message);}};
  document.querySelectorAll("[data-sg-suggest]").forEach(button=>button.onclick=()=>{$("sgTaskMode").click();$("sgInput").value=button.dataset.sgSuggest;send();});
  const SpeechAPI=window.SpeechRecognition||window.webkitSpeechRecognition;
  $("sgMic").onclick=()=>{
    if(!SpeechAPI){$("sgMicHint").textContent="इस browser में voice input supported नहीं है। Chrome में microphone permission दें।";return;}
    const rec=new SpeechAPI();rec.lang="hi-IN";rec.interimResults=true;
    rec.onresult=event=>{$("sgInput").value=Array.from(event.results).map(row=>row[0].transcript).join(" ");};
    rec.onerror=event=>{$("sgMicHint").textContent=event.error==="not-allowed"?"Chrome site settings में Microphone → Allow करें, फिर page reload करें.":"Voice input: "+event.error;};
    rec.start();$("sgMicHint").textContent="सुन रहा हूँ… Hindi voice input active.";
  };
  $("sgFile").onchange=()=>{
    const file=$("sgFile").files[0];$("sgFileName").textContent=file?file.name:"";
    const preview=$("sgAttachmentPreview");preview.replaceChildren();preview.hidden=!file;
    if(file&&file.type.startsWith("image/")){const image=document.createElement("img");image.alt="Attached image preview";image.src=URL.createObjectURL(file);preview.append(image);const note=document.createElement("small");note.textContent="Image attached. Visual AI inspection is not yet exposed by the current free-provider API; describe what you want SINTU to examine.";preview.append(note);}
  };

  $("sgClose").onclick=()=>{panel.hidden=true;};
  $("sgNew").onclick=async()=>{if(busy||autoBusy)return;try{await request("/api/studio-flow/guide/reset",{method:"POST"});}catch(error){status("New chat reset failed: "+error.message);return;}conversation=null;guideHistory=[];planReady=false;activePlan={};$("sgInput").value="";$("sgFile").value="";$("sgFileName").textContent="";status("");welcome();};

  const request = async (url, options={}) => {const r=await fetch(url,{credentials:"same-origin",...options});const data=await r.json().catch(()=>({}));if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:"Request failed ("+r.status+")");return data;};
  const post = (data, signal) => ({method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data),signal});
  const fileAsDataUrl = file => new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result||""));reader.onerror=()=>reject(new Error("Watermark PNG पढ़ा नहीं जा सका।"));reader.readAsDataURL(file);});
  const startConfirmations = new Set(["बनाएं","बनाएँ","बनाओ","banao","banaye","banado","start","start ok","ok","ok start","approve ok start","yes","ha","haan","shuru","shuru karo","chalao","go","create"]);
  const isStartConfirmation = value => startConfirmations.has(String(value||"").normalize("NFKC").toLocaleLowerCase("hi-IN").trim().replace(/[.!?।]+$/u,"").replace(/\s+/g," "));
  const isProductionPlanReady = value => {
    const text = String(value || "");
    const hasCompleteFields = /^TOPIC\s*:\s*.+$/im.test(text)
      && /^FORMAT_ID\s*:\s*[a-z0-9-]+\s*$/im.test(text)
      && /^VISUAL_STYLE\s*:\s*(?:2d|3d)\s*$/im.test(text)
      && /^DURATION_MINUTES\s*:\s*\d+\s*$/im.test(text);
    return hasCompleteFields || /PLAN_READY\s*:\s*YES/i.test(text)
      || /Production Plan तैयार है/i.test(text);
  };
  const latestApprovedPlan = () => guideHistory.slice().reverse().find(
    item => item.role === "assistant" && isProductionPlanReady(item.text)
  );
  $("sgStop").onclick=()=>{if(controller){controller.abort();status("Request stopped locally; server may still finish.");}};
  async function send(){
    if(busy)return;
    const input=$("sgInput").value.trim(), file=$("sgFile").files[0];
    if(!input&&!file){status("पहले message लिखें।");return;}
    if(guideMode==="task"&&!input&&file){status("Task के लिए बताएं कि attachment पर क्या action चाहिए।");return;}
    const explicitStart=isStartConfirmation(input);
    if(explicitStart&&planReady&&!file){
      if(autoBusy){status("Production run पहले से चल रहा है।");return;}
      const approvedPlan=latestApprovedPlan();
      const formatMatch=approvedPlan&&approvedPlan.text.match(/^FORMAT_ID\s*:\s*([a-z0-9-]+)\s*$/im);
      const styleMatch=approvedPlan&&approvedPlan.text.match(/^VISUAL_STYLE\s*:\s*(2d|3d)\s*$/im);
      const durationMatch=approvedPlan&&approvedPlan.text.match(/^DURATION_MINUTES\s*:\s*(\d+)\s*$/im);
      const aspectMatch=approvedPlan&&approvedPlan.text.match(/^ASPECT_RATIO\s*:\s*(9:16|16:9|1:1)\s*$/im);
      const voiceMatch=approvedPlan&&approvedPlan.text.match(/^VOICE\s*:\s*(pratham|priyamvada)\s*$/im);
      const preferredFormat = $("sgPrefFormat").value;
      const fallbackFormat = preferredFormat === "youtube-short" ? "youtube-shorts"
        : preferredFormat === "instagram-reel" ? "instagram-reels"
        : preferredFormat === "youtube-long" ? "youtube-long" : "youtube-long";
      const approvedFormat=formatMatch?formatMatch[1]:fallbackFormat;
      const topicMatch=approvedPlan&&approvedPlan.text.match(/^TOPIC\s*:\s*(.+?)\s*$/im);
      const latestUserMessage=guideHistory.slice().reverse().find(item=>item.role==="user");
      const topic=String(topicMatch&&topicMatch[1]||latestUserMessage&&latestUserMessage.text||"").trim().slice(0,4000);
      const supportedFormats=["youtube-long","youtube-shorts","instagram-reels","documentary","nature-documentary","investigative-documentary","science-documentary","biography","mystery-documentary","travel-documentary","crime-documentary","cinematic-movie","short-film","historical-film"];
      const videoFormat=approvedFormat==="youtube-shorts"||approvedFormat==="instagram-reels"?"short":approvedFormat==="youtube-long"?"long":["cinematic-movie","short-film"].includes(approvedFormat)?"film":"documentary";
      const visualStyle=styleMatch?styleMatch[1]:(/\b3d\b/i.test(approvedPlan&&approvedPlan.text||"")?"3d":"2d");
      const durationMinutes=Math.max(1,Math.min(180,Number(durationMatch&&durationMatch[1]||5)));
      const aspectValue=aspectMatch?aspectMatch[1]:(videoFormat==="short"?"9:16":"16:9");
      const aspect=aspectValue==="9:16"?"portrait":"landscape";
      if(!supportedFormats.includes(approvedFormat)||topic.length<3){status("यह format अभी verified Auto Film pipeline में supported नहीं है, या topic missing है। Plan में supported format चुनें; कोई run शुरू नहीं हुआ।");return;}
      autoBusy=true;$("sgAuto").disabled=true;$("sgCancel").disabled=false;$("sgCancel").textContent="Stop tracking";
      $("sgProgress").max=100;$("sgProgress").value=0;autoStatus("आपकी मंजूरी मिली · Research → Hindi script → scene visuals → voice/SRT → FFmpeg MP4 pipeline queue हो रही है…");
      log("आप","OK START");$("sgInput").value="";
      try{
        const selectedVoice=(voiceMatch?voiceMatch[1]:$("sgPrefVoice").value).toLowerCase();
        const selectedLanguage=$("sgPrefLanguage").value.toLowerCase();
        if(selectedVoice==="none"){throw new Error("इस Auto Film pipeline में voice आवश्यक है। Pratham या Priyamvada चुनें।");}
        if(selectedLanguage==="bilingual"){throw new Error("Auto Film अभी Hindi या English में से एक भाषा स्वीकार करता है; Bilingual mode अभी उपलब्ध नहीं है।");}
        const voice=selectedVoice==="priyamvada"?"priyamvada":"pratham";
        const language=selectedLanguage==="english"?"english":"hindi";
        const logoFile=$("sgPrefWatermarkPng").files[0];
        if(logoFile&&(logoFile.type!=="image/png"||logoFile.size>5*1024*1024)){throw new Error("Watermark केवल PNG और अधिकतम 5 MB हो सकती है।");}
        const logoData=logoFile?await fileAsDataUrl(logoFile):"";
        const startOptions=post({topic,video_format:videoFormat,target_duration_minutes:durationMinutes,language,tone:"cinematic documentary",provider:"auto",visual_style:visualStyle,voice,rate:"+0%",aspect,watermark_text:$("sgPrefWatermarkText").value.trim()||"SINTU AI",watermark_position:$("sgPrefWatermarkPosition").value,watermark_opacity:Number($("sgPrefWatermarkOpacity").value),watermark_logo_data:logoData});
        startOptions.headers["X-SINTU-Owner-Zero-Cost-Confirm"]="yes";
        const started=await request("/api/phase2/auto-film",startOptions);
        autoRun=started.job_id;autoKind="auto-film";await request("/api/studio-flow/guide/job",post({job_id:autoRun}));log("Guide Director","Real Auto Film job queue हुआ। Job ID: "+autoRun+" · "+videoFormat+" · "+visualStyle.toUpperCase()+" · "+aspect+". Existing Phase 1/2 pipeline चलाएगा; fake MP4 नहीं बनेगा और verified MP4 से पहले completion claim नहीं होगा। Publishing अलग Owner approval के बिना बंद है।");
        planReady=false;pollAutoFilm(autoRun);status("Approved Auto Film pipeline running · "+autoRun);
      }catch(error){autoBusy=false;$("sgAuto").disabled=false;$("sgCancel").disabled=true;$("sgCancel").textContent="Stop run";autoStatus("Start failed: "+error.message);status("Production शुरू नहीं हुई।");}
      return;
    }
    if(explicitStart&&!planReady){status("पहले Production Plan पूरा करें; अभी production शुरू नहीं होगी।");}
    const isImage=Boolean(file && file.type.startsWith("image/"));
    const isVideo=Boolean(file && (file.type.startsWith("video/") || /\.(mp4|mov|mkv|webm|avi)$/i.test(file.name)));
    if(file && file.size>(isVideo?256:15)*1024*1024){status(isVideo?"Video 256 MB से छोटी रखें।":"Attachment 15 MB से छोटी रखें।");return;}
    busy=true;controller=new AbortController();const signal=controller.signal;
    $("sgThinking").hidden=false;$("sgThinking").style.animation="";$("sgThinking").textContent="Thinking… · Groq ₹0 (Gemini Free fallback)";
    $("sgSend").disabled=true;$("sgStop").disabled=false;$("sgNew").disabled=true;
    try{
      let message=input||"इस PDF का सारांश बताएं।";
      if(file && isVideo){
        status("Video upload और technical inspection चल रही है…");
        const inspected=await request("/api/studio-flow/guide/video-inspect?filename="+encodeURIComponent(file.name),{
          method:"POST",headers:{"Content-Type":file.type||"application/octet-stream"},body:file,signal
        });
        message+="\nUploaded video technical metadata (untrusted user media):\n"+
          JSON.stringify(inspected.video);
        if(inspected.ai_review&&inspected.ai_review.available){
          message+="\nGemini Free sampled-frame review (six frames only; do not generalize to unseen frames):\n"+inspected.ai_review.review;
          const review=document.createElement("div");
          review.style.cssText="padding:10px;background:#20232d;border:1px solid #bd9447;border-radius:8px;white-space:pre-wrap";
          const heading=document.createElement("p");heading.textContent="Gemini Free · sampled-frame video review";
          const body=document.createElement("p");body.textContent=inspected.ai_review.review;
          review.append(heading,body);$("sgLog").append(review);$("sgLog").scrollTop=$("sgLog").scrollHeight;
        }else{
          message+="\nNo AI visual review was available. Do not claim visual understanding. Metadata and the owner-facing contact sheet are not a substitute for AI review.\nVision status: "+(inspected.ai_review?.reason||"not configured");
        }
        if(inspected.preview&&inspected.preview.available){
          const preview=document.createElement("div");
          preview.style.cssText="padding:8px;background:#20232d;border:1px solid #78653e;border-radius:8px";
          const heading=document.createElement("p");heading.textContent="Video preview · 6 sampled frames (owner view only)";
          const image=document.createElement("img");image.alt="Six sampled frames from uploaded video";image.src="data:"+inspected.preview.mime_type+";base64,"+inspected.preview.image_base64;
          image.style.cssText="display:block;width:100%;height:auto;border-radius:6px";
          const times=document.createElement("p");times.textContent="Sample timestamps: "+(inspected.preview.frame_timestamps_seconds||[]).map(t=>t+"s").join(", ");
          preview.append(heading,image,times);
          if(/\.mp4$/i.test(file.name)&&file.size<=100*1024*1024){
            const editButton=document.createElement("button");
            editButton.type="button";editButton.textContent="Apply safe SINTU edit · create MP4";
            editButton.onclick=async()=>{
              editButton.disabled=true;editButton.textContent="Rendering branded MP4…";status("FFmpeg safe edit चल रहा है; original file unchanged रहेगी…");
              try{
                const edited=await request("/api/studio-flow/guide/video-edit?filename="+encodeURIComponent(file.name),{
                  method:"POST",headers:{"Content-Type":file.type||"video/mp4"},body:file
                });
                const result=edited.edit;
                const link=document.createElement("a");link.href=result.url;link.download=result.filename||"sintu-edited-video.mp4";
                link.textContent="Open / download edited SINTU MP4";
                const detail=document.createElement("p");detail.textContent="Verified render: "+result.resolution+" · "+result.duration_seconds+" sec · "+result.video_codec+" · long dead-air removed: "+Number(result.silence_edit?.removed_seconds||0)+" sec · SINTU watermark · original preserved";
                preview.append(link,detail);status("Edited MP4 render complete. Publishing was not performed.");
                log("SINTU Edit",detail.textContent);
              }catch(error){status("Safe edit failed: "+error.message);editButton.disabled=false;editButton.textContent="Retry safe SINTU edit";}
            };
            preview.append(editButton);
          }else if(file.size>100*1024*1024){
            const limit=document.createElement("p");limit.textContent="Safe edit export limit: MP4 up to 100 MiB.";preview.append(limit);
          }
          $("sgLog").append(preview);$("sgLog").scrollTop=$("sgLog").scrollHeight;
        }else if(inspected.preview){
          status("Metadata read; frame preview unavailable: "+(inspected.preview.reason||"unknown error"));
        }
      }else if(isImage){
        message+="\\nImage attached: "+file.name+". Visual inspection is not available through the current configured free-provider route; do not infer image content. Ask the user for a description or open Photo Studio.";
      }else if(file && file.type!=="application/pdf"&&!/\.pdf$/i.test(file.name)){
        status("Unsupported attachment type.");return;
      }else if(file){
        const pdf=await request("/api/studio-flow/guide/pdf-text",{method:"POST",headers:{"Content-Type":"application/pdf"},body:file,signal});
        message+="\nPDF reference (untrusted document text):\n"+pdf.text.slice(0,3000);
      }
      log("आप",input||file.name);status("Guide Director आपकी जरूरत समझ रहा है…");
      const userMessage = message;
      const result=await request("/api/studio-flow/guide/chat",post({
        message:userMessage,
        mode:guideMode,
        history:guideHistory.slice(-12)
      },signal));
      guideHistory.push({role:"user",text:message},{role:"assistant",text:String(result.output||"")});
      activePlan=result.plan&&typeof result.plan==="object"?result.plan:activePlan;
      planReady=Boolean(result.plan_ready)||isProductionPlanReady(result.output);
      if(planReady&&activePlan){guideHistory.push({role:"assistant",text:"TOPIC: "+activePlan.topic+"\nFORMAT_ID: "+activePlan.format_id+"\nVISUAL_STYLE: "+activePlan.visual_style+"\nASPECT_RATIO: "+activePlan.aspect_ratio+"\nDURATION_MINUTES: "+activePlan.duration_minutes+"\nVOICE: "+activePlan.voice+"\nPLAN_READY: YES"});}
      const visibleReply=String(result.output||"")
        .replace(/^\s*(?:TOPIC|FORMAT_ID|VISUAL_STYLE|ASPECT_RATIO|DURATION_MINUTES|VOICE)\s*:\s*.*$/gim,"")
        .replace(/\s*PLAN_READY\s*:\s*(?:YES|NO)\s*$/i,"").trim();
      $("sgLog").querySelectorAll(".sgStartVideo,.sgPlanCard").forEach(node=>node.remove());
      const replyNode=log("Guide Director",visibleReply);
      if(planReady){
        const card=document.createElement("details");card.className="sgPlanCard";card.open=true;
        const summary=document.createElement("summary");summary.textContent="Production Plan · तैयार";card.append(summary);
        const fields=[["Topic",activePlan.topic],["Format",activePlan.format_id],["Visual style",activePlan.visual_style],["Aspect ratio",activePlan.aspect_ratio],["Duration",activePlan.duration_minutes?activePlan.duration_minutes+" min":""],["Voice",activePlan.voice]];
        fields.forEach(([label,value])=>{if(value){const line=document.createElement("p");line.textContent=label+": "+value;card.append(line);}});
        const chips=document.createElement("div");chips.className="sgQuickActions";
        [["Short 9:16","9:16 करो"],["Long 16:9","16:9 करो"],["3D","3D करो"],["2D","2D करो"],["Pratham","Pratham voice"],["Priyamvada","Priyamvada voice"]].forEach(([label,prompt])=>{const chip=document.createElement("button");chip.type="button";chip.textContent=label;chip.onclick=()=>{$("sgInput").value=prompt;send();};chips.append(chip);});
        card.append(chips);
        replyNode.after(card);
        const startButton=document.createElement("button");
        startButton.type="button";startButton.className="sgStartVideo";
        startButton.textContent="शुरू करें · Start Video (₹0)";
        startButton.addEventListener("click",()=>{if(autoBusy||busy)return;$("sgInput").value="OK START";send();});
        card.after(startButton);
      }
      if(result.action==="start_autofilm"){
        const p=result.plan||activePlan;activePlan=p;planReady=true;
        guideHistory.push({role:"assistant",text:"TOPIC: "+p.topic+"\nFORMAT_ID: "+p.format_id+"\nVISUAL_STYLE: "+p.visual_style+"\nASPECT_RATIO: "+p.aspect_ratio+"\nDURATION_MINUTES: "+p.duration_minutes+"\nVOICE: "+p.voice+"\nPLAN_READY: YES"});
        shouldRunConfirmedStart=true;
      }
      if(result.action==="cancel_autofilm"){
        const id=result.job&&result.job.last_job_id;
        if(id){try{const cancelled=await request("/api/phase2/auto-film/"+encodeURIComponent(id)+"/cancel",{method:"POST"});log("Guide Director","Cancel request · "+(cancelled.status||"sent")+" · "+id);}catch(error){log("Guide Director","Cancel request failed: "+error.message);}}
        else{log("Guide Director","कोई saved job ID उपलब्ध नहीं है; cancel नहीं किया गया।");}
      }
      if(result.provider){$("sgThinking").textContent="Provider · "+result.provider+" · ₹0";$("sgThinking").style.animation="none";$("sgThinking").hidden=false;}
      $("sgInput").value="";$("sgFile").value="";$("sgFileName").textContent="";
      status(planReady?"Plan ready · आपकी मंजूरी का इंतज़ार है":"Requirements interview · production अभी शुरू नहीं हुई");
    }catch(e){status(e.name==="AbortError"?"Request stopped locally; server may still finish.":e.message);$("sgThinking").textContent="Free AI request unavailable · "+e.message;$("sgThinking").style.animation="none";$("sgThinking").hidden=false;}
    finally{busy=false;controller=null;$("sgSend").disabled=false;$("sgStop").disabled=true;$("sgNew").disabled=false;}
    if(shouldRunConfirmedStart){shouldRunConfirmedStart=false;$("sgInput").value="OK START";send();}
  }

  let autoRun=null,autoBusy=false,autoKind="specialist";
  const autoStatus=msg=>$("sgAutoStatus").textContent=msg;
  async function pollAutoFilm(id){if(autoRun!==id)return;try{const d=await request("/api/phase2/auto-film/"+encodeURIComponent(id));const failed=d.status==="failed";const progress=Number(d.progress||0);$("sgProgress").max=100;$("sgProgress").value=failed?Math.min(99,progress):progress;const details=[d.message,d.error].map(value=>String(value||"").trim()).filter((value,index,all)=>value&&all.indexOf(value)===index).join(" · ");autoStatus(failed?"Auto Film · FAILED · "+(details||"Job failed"):"Auto Film · "+progress+"% · "+(details||d.status));if(d.status==="completed"){autoRun=null;autoBusy=false;$("sgAuto").disabled=false;$("sgCancel").disabled=true;$("sgCancel").textContent="Stop run";const video=d.result&&d.result.video||{};const voiceNotice=d.result&&d.result.auto_produce&&d.result.auto_produce.voice_fallback_notice;if(voiceNotice)log("Voice fallback",voiceNotice);if(video.url){const link=document.createElement("a");link.href=video.url;link.textContent="Open verified SINTU MP4";link.target="_blank";link.rel="noopener";link.style.cssText="display:inline-block;margin:8px 0";$("sgLog").append(link);log("Guide Director","MP4 render completed. Project: "+(d.result.project_url||"Phase 2")+" · Research sources: "+(d.result.research_source_count??"not reported")+". Publishing नहीं हुई।");}else{log("Guide Director","Job completed status मिला, लेकिन final MP4 URL उपलब्ध नहीं है; इसे delivered video नहीं माना जाएगा।");}return;}if(["failed","blocked","cancelled","interrupted"].includes(d.status)){autoRun=null;autoBusy=false;$("sgAuto").disabled=false;$("sgCancel").disabled=true;$("sgCancel").textContent="Stop run";log("Guide Director",d.status==="failed"?"Auto Film FAILED: "+(d.error||d.message||"Job failed"):"Auto Film रुक गया: "+(d.error||d.message||d.status));return;}setTimeout(()=>pollAutoFilm(id),2500);}catch(e){autoStatus("Auto Film status unavailable: "+e.message+" · Job ID: "+id);autoBusy=false;$("sgAuto").disabled=false;$("sgCancel").disabled=true;const retry=document.createElement("button");retry.type="button";retry.textContent="Retry Status";retry.onclick=async()=>{retry.disabled=true;try{const saved=await request("/api/studio-flow/guide/status");const job=saved.job;if(job&&job.job_id){autoRun=job.job_id;autoBusy=true;pollAutoFilm(job.job_id);}else{autoStatus(saved.message||"No saved job.");}}catch(error){autoStatus("Retry failed: "+error.message);retry.disabled=false;}};const last=$("sgLog").lastElementChild;if(last)last.after(retry);}}
  async function pollAuto(id,engine){if(autoRun!==id)return;try{const d=await request("/api/automation/engines/"+engine+"/runs/"+encodeURIComponent(id));const state=d.display_status||d.status;$("sgProgress").max=Number(d.total||(engine==="21"?21:61));$("sgProgress").value=Number(d.completed||0);autoStatus(engine+"-engine · "+d.completed+"/"+d.total+" · "+state+(d.current_role?" · "+d.current_role:"")+(d.error?" · "+d.error:""));if(["completed","failed","blocked","awaiting_approval"].includes(state)){autoRun=null;autoBusy=false;$("sgAuto").disabled=false;$("sgCancel").disabled=true;return;}setTimeout(()=>pollAuto(id,engine),2500);}catch(e){autoStatus("Status unavailable: "+e.message+" · Run ID: "+id);autoBusy=false;$("sgAuto").disabled=false;}}
  $("sgAuto").onclick=async()=>{if(autoBusy)return;const topic=$("sgInput").value.trim();if(!topic){autoStatus("पहले topic लिखें।");return;}const engine=$("sgEngine").value;autoKind="specialist";$("sgCancel").textContent="Stop run";autoBusy=true;$("sgAuto").disabled=true;$("sgProgress").max=engine==="21"?21:61;$("sgProgress").value=0;autoStatus("Automation queue हो रही है…");try{const d=await request("/api/automation/engines/"+engine+"/start",post({topic,format_id:"youtube-long"}));autoRun=d.run_id;$("sgCancel").disabled=false;log("Agent","Engine "+engine+" run: "+autoRun);pollAuto(autoRun,engine);}catch(e){autoBusy=false;$("sgAuto").disabled=false;autoStatus("Start failed: "+e.message);}};
  $("sgCancel").onclick=async()=>{if(!autoRun)return;$("sgCancel").disabled=true;if(autoKind==="auto-film"){try{const result=await request("/api/phase2/auto-film/"+encodeURIComponent(autoRun)+"/cancel",{method:"POST"});autoStatus(result.status==="cancelled"?"Auto Film पहले ही समाप्त हो चुका है।":"Cancellation request server को भेज दी गई। मौजूदा processing step सुरक्षित रूप से रुकते ही job cancelled दिखेगा।");if(result.status==="cancelled"){autoRun=null;autoBusy=false;$("sgAuto").disabled=false;}}catch(e){autoStatus("Cancel failed: "+e.message);$("sgCancel").disabled=false;}return;}try{const result=await request("/api/production/runs/"+encodeURIComponent(autoRun)+"/cancel",{method:"POST"});autoStatus(result.detail||result.status||"Cancellation requested");}catch(e){autoStatus("Stop failed: "+e.message);$("sgCancel").disabled=false;}};
  document.querySelectorAll("[data-guide-chip]").forEach(button=>button.addEventListener("click",()=>{
    const value=button.getAttribute("data-guide-chip");
    if(value==="New Chat"){$("sgNew").click();return;}
    if(value==="शुरू करें · Start Video (₹0)"){$("sgInput").value="OK START";send();return;}
    if(value==="Status Check"){$("sgInput").value="Status Check";send();return;}
    const prompts={"Short 9:16":"9:16 करो","Long 16:9":"16:9 करो","3D":"3D करो","2D":"2D करो","Pratham":"Pratham voice","Priyamvada":"Priyamvada voice"};
    $("sgInput").value=prompts[value]||value;send();
  }));
  $("sgLibrary").onclick=async()=>{try{const data=await request("/api/phase2/library/videos");log("My Video Library",data.videos&&data.videos.length?data.videos.map(v=>v.topic+" · "+v.duration_seconds+" sec · "+v.url).join("\n"):"अभी कोई saved video नहीं है।");}catch(e){status("Library unavailable: "+e.message);}};
  $("sgSend").onclick=send;$("sgInput").addEventListener("input",()=>{$("sgSend").textContent=$("sgInput").value.trim()?"➤":"〰";});
  $("sgInput").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();send();}});
  const trigger=document.createElement("button");trigger.type="button";trigger.textContent="🤖 Guide Agent";trigger.id="sintuGuideOpen";trigger.onclick=open;
  const host=document.querySelector(".premium-top .actions")||document.querySelector("header")||document.body;host.append(trigger);
  document.querySelectorAll('[data-open-guide-agent]').forEach(el=>el.addEventListener("click",open));
  if(location.pathname==="/"||location.pathname==="/index.html"){trigger.hidden=true;open();}
})();
