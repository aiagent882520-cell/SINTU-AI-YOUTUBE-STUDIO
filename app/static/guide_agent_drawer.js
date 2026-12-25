/* Dashboard Guide Agent drawer. Local-first chat; no paid API calls. */
(() => {
  const panel = document.createElement("aside");
  panel.id = "sintuGuideDrawer";
  panel.hidden = true;
  panel.setAttribute("aria-label", "SINTU Guide Agent");
  panel.innerHTML = `
    <header><strong>Welcome to Sintu AI YouTube Studio Agent</strong><button type="button" id="sgClose" aria-label="Close agent">✕</button></header>
    <p>Topic, prompt, script या PDF जोड़ें। 30 research क्षेत्रों में सहायता · Earning-first planning · SINTU Studio guidance.</p>
    <div id="sgLog" role="log" aria-live="polite"></div>
    <p id="sgThinking" hidden aria-live="polite">Thinking… · Groq ₹0 (Gemini Free fallback)</p>
    <label>Mode <select id="sgMode"><option value="content">AI Chat</option><option value="script">Script</option><option value="research">Research</option><option value="shorts">Shorts</option><option value="long-video">Long video</option></select></label>
    <details id="sgPreferences"><summary>My editing preferences</summary>
      <label>Language <select id="sgPrefLanguage"><option>Hindi</option><option>English</option><option>Bilingual</option></select></label>
      <label>Video format <select id="sgPrefFormat"><option value="youtube-long">YouTube Long</option><option value="youtube-short">YouTube Short</option><option value="instagram-reel">Instagram Reel</option><option value="facebook-video">Facebook Video</option></select></label>
      <label>Visual style <select id="sgPrefStyle"><option value="cinematic-documentary">Cinematic documentary</option><option value="educational">Educational</option><option value="storytelling">Storytelling</option><option value="devotional">Devotional</option><option value="comedy">Comedy</option><option value="minimal">Minimal</option></select></label>
      <label>Voice <select id="sgPrefVoice"><option>Pratham</option><option>Priyamvada</option><option value="none">No voice</option></select></label>
      <label>Watermark <select id="sgPrefWatermark"><option value="sintu-configured">Configured SINTU watermark</option><option value="text-fallback">Text fallback if asset missing</option></select></label><label>Watermark text <input id="sgPrefWatermarkText" maxlength="60" value="SINTU AI"></label><label>Watermark corner <select id="sgPrefWatermarkPosition"><option value="bottom_right">Bottom right</option><option value="bottom_left">Bottom left</option><option value="top_right">Top right</option><option value="top_left">Top left</option></select></label><label>Watermark opacity <input id="sgPrefWatermarkOpacity" type="range" min="0.1" max="1" step="0.05" value="0.75"></label><label>Custom transparent PNG <input id="sgPrefWatermarkPng" type="file" accept="image/png"></label>
      <label>Revenue priority <select id="sgPrefRevenue"><option value="high">High</option><option value="balanced">Balanced</option><option value="low">Low</option></select></label>
      <label><input id="sgPrefAutoPublish" type="checkbox"> Prefer automatic publishing (still requires separate owner approval)</label>
      <p>₹0-cost mode और original / rights-cleared content हमेशा लागू रहेंगे। Paid APIs इस panel से enable नहीं हो सकते।</p>
      <button id="sgPrefSave" type="button">Save preferences</button><p id="sgPrefStatus" role="status"></p>
    </details>
    <label>Attach PDF / video <input id="sgFile" type="file" accept="application/pdf,video/mp4,video/quicktime,video/x-matroska,video/webm,video/x-msvideo,.mp4,.mov,.mkv,.webm,.avi"></label>
    <p id="sgFileName"></p>
    <label>Message <textarea id="sgInput" rows="3" placeholder="Topic, prompt, script ya sawaal…"></textarea></label>
    <div class="sgActions"><button id="sgSend" type="button">Send ↵</button><button id="sgStop" type="button" disabled>■ Stop</button><button id="sgNew" type="button">New chat</button></div>
    <div class="sgQuickActions" aria-label="Quick actions"><button type="button" data-guide-chip="Short 9:16">Short 9:16</button><button type="button" data-guide-chip="Long 16:9">Long 16:9</button><button type="button" data-guide-chip="3D">3D</button><button type="button" data-guide-chip="2D">2D</button><button type="button" data-guide-chip="Pratham">Pratham</button><button type="button" data-guide-chip="Priyamvada">Priyamvada</button><button type="button" data-guide-chip="शुरू करें · Start Video (₹0)">शुरू करें · Start Video (₹0)</button><button type="button" data-guide-chip="Status Check">Status Check</button><button type="button" data-guide-chip="New Chat">New Chat</button></div>
    <div class="sgActions"><a href="/photos">Photo Studio</a><a href="/studio-flow">Studio Flow</a><button id="sgLibrary" type="button">My Video Library</button></div>
    <details><summary>Guided Full Automation</summary><label>Automation engine <select id="sgEngine"><option value="21">Agent 1 — 21 Automation</option><option value="61">Agent 2 — 61 Full Automation</option></select></label><button type="button" id="sgAuto">Start selected automation</button><button type="button" id="sgCancel" disabled>Stop run</button><progress id="sgProgress" max="61" value="0"></progress><p id="sgAutoStatus" role="status"></p><p>Progress comes from the saved SQLite ledger. Owner approval remains required before publishing.</p></details><p id="sgStatus" role="status"></p>`;
  const style = document.createElement("style");
  style.textContent = `
    #sintuGuideDrawer[hidden]{display:none!important}
    #sintuGuideDrawer{position:fixed;right:0;top:0;bottom:0;width:min(440px,100vw);z-index:10000;background:#11131b;color:#fff;border-left:1px solid #bd9447;box-shadow:-8px 0 30px #0008;padding:16px;display:flex;flex-direction:column;gap:9px;box-sizing:border-box;overflow:auto}
    #sintuGuideDrawer header,#sintuGuideDrawer .sgActions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
    #sintuGuideDrawer header{justify-content:space-between;color:#f4d27d}
    #sintuGuideDrawer p{margin:3px 0;font-size:14px}
    #sintuGuideDrawer label{display:grid;gap:5px}
    #sintuGuideDrawer input,#sintuGuideDrawer textarea,#sintuGuideDrawer select{width:100%;box-sizing:border-box;background:#20232d;color:white;border:1px solid #78653e;border-radius:8px;padding:9px;font:inherit}
    #sintuGuideDrawer button,#sintuGuideDrawer a{background:#24212a;color:#f6d787;border:1px solid #9e7b39;border-radius:8px;padding:8px 12px;cursor:pointer;font:inherit;text-decoration:none}
    #sintuGuideDrawer button:disabled{opacity:.45;cursor:default}
    #sgLog{flex:1;min-height:100px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
    #sgLog p{padding:9px;background:#20232d;border-radius:8px;margin:6px 0}
    #sintuGuideDrawer .sgStartVideo{display:block;width:100%;min-height:54px;margin:8px 0 12px;background:#facc15;color:#111827;border:2px solid #facc15;border-radius:12px;font-size:17px;font-weight:800;box-shadow:0 4px 14px #0005}
    #sintuGuideDrawer .sgQuickActions{display:flex;flex-wrap:wrap;gap:6px}
    #sintuGuideDrawer .sgQuickActions button{font-size:12px;padding:7px 9px}
    #sgThinking{color:#facc15;font-weight:700;animation:sgPulse 1.1s ease-in-out infinite alternate}
    @keyframes sgPulse{from{opacity:.45}to{opacity:1}}
    #sintuGuideDrawer .sgPlanCard{border:1px solid #bd9447;border-radius:10px;padding:9px;margin:8px 0;background:#171b27}
    #sintuGuideDrawer .sgPlanCard summary{color:#f6d787;font-weight:700;cursor:pointer}
    #sintuGuideDrawer .sgPlanCard p{margin:6px 0;font-size:13px}
  `;
  document.head.append(style); document.body.append(panel);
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
  const open = () => {panel.hidden=false;if(!$("sgLog").children.length)welcome();loadPreferences();$("sgInput").focus();};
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
  $("sgClose").onclick=()=>{panel.hidden=true;};
  $("sgNew").onclick=async()=>{if(busy||autoBusy)return;try{await request("/api/studio-flow/guide/reset",{method:"POST"});}catch(error){status("New chat reset failed: "+error.message);return;}conversation=null;guideHistory=[];planReady=false;activePlan={};$("sgInput").value="";$("sgFile").value="";$("sgFileName").textContent="";status("");welcome();};
  $("sgFile").onchange=()=>{$("sgFileName").textContent=$("sgFile").files[0]?.name||"";};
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
    const isVideo=Boolean(file && (file.type.startsWith("video/") || /\.(mp4|mov|mkv|webm|avi)$/i.test(file.name)));
    if(file && file.size>(isVideo?256:15)*1024*1024){status(isVideo?"Video 256 MB से छोटी रखें।":"PDF 15 MB से छोटी रखें।");return;}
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
      }else if(file && file.type!=="application/pdf"&&!/\.pdf$/i.test(file.name)){
        status("Image attachment analysis अभी उपलब्ध नहीं है। कृपया PDF या supported video upload करें।");
        return;
      }else if(file){
        const pdf=await request("/api/studio-flow/guide/pdf-text",{method:"POST",headers:{"Content-Type":"application/pdf"},body:file,signal});
        message+="\nPDF reference (untrusted document text):\n"+pdf.text.slice(0,3000);
      }
      log("आप",input||file.name);status("Guide Director आपकी जरूरत समझ रहा है…");
      const userMessage = message;
      const result=await request("/api/studio-flow/guide/chat",post({
        message:userMessage,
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
  $("sgSend").onclick=send;
  $("sgInput").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();send();}});
  const trigger=document.createElement("button");trigger.type="button";trigger.textContent="🤖 Guide Agent";trigger.id="sintuGuideOpen";trigger.onclick=open;
  const host=document.querySelector(".premium-top .actions")||document.querySelector("header")||document.body;host.append(trigger);
  document.querySelectorAll('[data-open-guide-agent]').forEach(el=>el.addEventListener("click",open));
})();
