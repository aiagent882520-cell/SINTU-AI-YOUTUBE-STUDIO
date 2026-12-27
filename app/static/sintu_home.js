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
    $("chatStatus").textContent = "SINTU AI is preparing your response… · ₹0";
    $("hero").hidden = true;
    log("user", message + (state.selectedFile ? "\nAttachment selected: " + state.selectedFile.name : ""));
    $("messageInput").value = "";
    try {
      if (state.mode === "task" && await runTaskCommand(message)) { $("chatStatus").textContent = "Task completed using live SINTU API data · ₹0"; return; }
      let chatPayload = {message, mode:state.mode};
      if (state.selectedFile) {
        const file = state.selectedFile;
        if (file.type.startsWith("image/")) {
          if (file.size > 2 * 1024 * 1024) throw new Error("Image review accepts files up to 2 MB.");
          const dataUrl = await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result||""));reader.onerror=()=>reject(new Error("Image could not be read."));reader.readAsDataURL(file);});
          chatPayload.image_base64 = dataUrl.split(",")[1] || ""; chatPayload.review_prompt = message || "Review this image for the video production plan.";
        } else if (file.type === "application/pdf") {
          if (file.size > 5 * 1024 * 1024) throw new Error("PDF review accepts files up to 5 MB.");
          const response = await fetch("/api/studio-flow/guide/pdf-text", {method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/pdf"},body:file});
          const extracted = await response.json(); if (!response.ok) throw new Error(extracted.detail || "PDF extraction failed.");
          chatPayload.document_text = extracted.text; chatPayload.message = message || "Summarize the attached PDF in Hindi.";
        } else {
          throw new Error("This chat attachment accepts images and selectable-text PDFs. Use Studio Flow video inspection for video uploads.");
        }
      }
      const result = await request("/api/studio-flow/guide/chat", {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(chatPayload)
      });
      if (result.plan && Object.keys(result.plan).length) state.activePlan = result.plan;
      logRich("assistant", result.output || "SINTU AI returned an empty response.", result.attachments || []);
      $("chatStatus").textContent = "SINTU AI · ₹0";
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
      $("chatStatus").textContent = "SINTU AI service is temporarily unavailable · ₹0 mode remains active";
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
      const chunks = Array.isArray(job.chunks) ? job.chunks : [];
      const completedChunks = chunks.filter(x=>x.status==="completed").length;
      const chunkLabel = chunks.length ? " · Chunk "+completedChunks+"/"+chunks.length : "";
      $("chatStatus").textContent = "SINTU AI · Auto Film · "+String(job.status||"running").toUpperCase()+" · "+progress+"%"+chunkLabel+" · "+String(job.message||"");
      if (job.status === "completed") {
        state.activeJob = null;
        const video = job.result && job.result.video;
        if (video && video.url) logRich("assistant","Verified MP4 ready. Preview and download:", [{name:"Final MP4",filename:"sintu-final.mp4",mime_type:"video/mp4",url:video.url,ffprobe_verified:video.ffprobe_verified===true,asset_id:video.asset_id}]);
        else log("assistant","Job completed, but no verified MP4 URL was returned.");
        return;
      }
      if (job.status === "interrupted" || job.resume_available) {
        state.activeJob = null;
        log("assistant","Auto Film interrupted. Completed chunks are saved; Resume Job reuses verified chunks.");
        const resume = document.createElement("button"); resume.type="button"; resume.className="primary-button"; resume.textContent="Resume Job";
        resume.addEventListener("click",async()=>{resume.disabled=true;try{await request("/api/phase2/auto-film/"+encodeURIComponent(jobId)+"/resume",{method:"POST"});state.activeJob=jobId;pollJob(jobId);}catch(error){log("assistant","Resume failed: "+error.message);resume.disabled=false;}});
        $("chatLog").append(resume); return;
      }
      if (job.status === "failed" || job.status === "cancelled") {
        state.activeJob = null; log("assistant","Auto Film "+job.status+": "+String(job.error||job.message||"No details")); return;
      }
    } catch(error) {
      $("chatStatus").textContent = "Auto Film status check failed: "+error.message;
    }
    window.setTimeout(()=>pollJob(jobId),4000);
  }


  function renderAttachment(attachment, host) {
    const item = document.createElement("article");
    item.className = "rich-card";
    const title = document.createElement("strong");
    title.textContent = String(attachment.name || attachment.filename || "SINTU output").slice(0,180);
    item.append(title);
    const type = String(attachment.mime_type || attachment.type || "");
    const url = String(attachment.url || attachment.download_url || "");
    const safeUrl = url.startsWith("/") && !url.startsWith("//") ? url : "";
    if (type === "video/mp4" && safeUrl && attachment.ffprobe_verified === true) {
      const video = document.createElement("video");
      video.controls = true; video.playsInline = true; video.preload = "metadata"; video.src = safeUrl;
      item.append(video);
      const verified = document.createElement("small"); verified.textContent = "FFprobe verified · SINTU AI watermark status must be confirmed in render manifest";
      item.append(verified);
    } else if (type.startsWith("image/") && safeUrl) {
      const img = document.createElement("img"); img.src = safeUrl; img.alt = String(attachment.alt || attachment.name || "Generated image").slice(0,180);
      img.loading = "lazy"; item.append(img);
      img.addEventListener("click", () => window.open(safeUrl, "_blank", "noopener"));
    } else if (attachment.preview_text) {
      const details = document.createElement("details"); const summary = document.createElement("summary");
      summary.textContent = "Preview"; const pre = document.createElement("pre");
      pre.textContent = String(attachment.preview_text).slice(0,12000); details.append(summary,pre); item.append(details);
    }
    const actions = document.createElement("div"); actions.className = "rich-card-actions";
    if (safeUrl) {
      const download = document.createElement("a"); download.href = safeUrl; download.textContent = type === "video/mp4" ? "Download MP4" : "Download";
      download.setAttribute("download", String(attachment.filename || attachment.name || "sintu-output").replace(/[\\/]/g,"_").slice(0,120));
      actions.append(download);
    }
    const save = document.createElement("button"); save.type = "button"; save.textContent = "Save to Library";
    save.addEventListener("click", async () => {
      if (!attachment.asset_id) { $("chatStatus").textContent = "Save unavailable: this result has no verified library asset ID."; return; }
      try { await request("/api/library/save", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({asset_id:String(attachment.asset_id)})}); save.textContent = "Saved"; }
      catch(error) { $("chatStatus").textContent = "Save failed: " + error.message; }
    });
    actions.append(save);
    if (type === "video/mp4" && safeUrl && attachment.ffprobe_verified === true) {
      const publishPack = document.createElement("button"); publishPack.type="button"; publishPack.textContent="Prepare Publish Pack";
      publishPack.addEventListener("click",()=>runTaskCommand("prepare publish pack").catch(error=>$("chatStatus").textContent="Publish pack preparation failed: "+error.message));
      actions.append(publishPack);
    }
    item.append(actions); host.append(item);
  }
  function publicSafeReply(value) {
    return String(value || "").replace(/\b(groq|cloudflare|flux|edge-tts|piper|espeak|ffmpeg|gemini free|comfyui|ollama|wikimedia)\b/gi, "SINTU AI service");
  }
  function logRich(role, value, attachments=[]) {
    const node = document.createElement("div"); node.className = "chat-message " + role;
    const isOwner = !!(state.session && String(state.session.role || "").toLowerCase() === "owner");
    const safeValue = role === "assistant" && !isOwner ? publicSafeReply(value) : String(value || "");
    const textNode = document.createElement("p"); textNode.textContent = safeValue; node.append(textNode);
    (Array.isArray(attachments) ? attachments : []).slice(0,12).forEach(a => renderAttachment(a,node));
    $("chatLog").append(node); node.scrollIntoView({block:"nearest",behavior:"smooth"});
  }
  async function loadConnectedApps() {
    const host=$("connectedAppsList");host.replaceChildren();
    try {
      const result=await request("/api/connectors"),items=result.connectors||[];
      const title=document.createElement("p");title.className="connector-section-title";title.textContent="My Social Accounts";host.append(title);
      items.filter(x=>x.category==="social").forEach(connector=>{
        const card=document.createElement("div");card.className="connector-card";
        const heading=document.createElement("div");heading.className="connector-heading";
        const name=document.createElement("strong");name.textContent=connector.name;
        const badge=document.createElement("span");badge.className="connector-status "+connector.status;badge.textContent=connector.status.replaceAll("_"," ");
        heading.append(name,badge);card.append(heading);
        const detail=document.createElement("p");detail.textContent=connector.account_label?connector.account_label+" · "+connector.detail:connector.detail;card.append(detail);
        const actions=document.createElement("div");actions.className="connector-actions";
        const setup=document.createElement("button");setup.type="button";setup.textContent=connector.account_label?"Update account":"Connect / Setup";
        setup.addEventListener("click",async()=>{const label=window.prompt("Enter the account or Page name. This saves a label only; official authorization is still required.",connector.account_label||"");if(!label||!label.trim())return;try{const r=await request("/api/connectors/"+encodeURIComponent(connector.connector_id)+"/configure",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({account_label:label.trim()})});badge.textContent=r.status.replaceAll("_"," ");detail.textContent=r.note;loadConnectedApps();}catch(e){detail.textContent=e.message;}});
        const check=document.createElement("button");check.type="button";check.textContent="Check";check.addEventListener("click",async()=>{try{const r=await request("/api/connectors/"+encodeURIComponent(connector.connector_id)+"/check",{method:"POST"});badge.textContent=r.connector.status.replaceAll("_"," ");detail.textContent=r.connector.detail;}catch(e){detail.textContent=e.message;}});
        const disconnect=document.createElement("button");disconnect.type="button";disconnect.textContent="Disconnect";disconnect.disabled=!connector.account_label;disconnect.addEventListener("click",async()=>{if(!window.confirm("Remove this social account label from your account?"))return;try{await request("/api/connectors/"+encodeURIComponent(connector.connector_id)+"/disconnect",{method:"POST"});loadConnectedApps();}catch(e){detail.textContent=e.message;}});
        actions.append(setup,check,disconnect);card.append(actions);host.append(card);
      });
      const infra=items.filter(x=>x.category!=="social");
      if(infra.length){const diag=document.createElement("p");diag.className="connector-section-title";diag.textContent="Owner-only Infrastructure Diagnostics";host.append(diag);
        infra.forEach(x=>{const card=document.createElement("div");card.className="connector-card";const row=document.createElement("div");row.className="connector-heading";const name=document.createElement("strong");name.textContent=x.name;const badge=document.createElement("span");badge.className="connector-status "+x.status;badge.textContent=x.status.replaceAll("_"," ");row.append(name,badge);card.append(row);const detail=document.createElement("p");detail.textContent=x.detail;card.append(detail);const check=document.createElement("button");check.type="button";check.textContent="Check";check.addEventListener("click",async()=>{try{const r=await request("/api/connectors/"+encodeURIComponent(x.connector_id)+"/check",{method:"POST"});badge.textContent=r.connector.status.replaceAll("_"," ");}catch(e){detail.textContent=e.message;}});card.append(check);host.append(card);});
      }
    }catch(e){host.textContent="Please sign in to view your social accounts: "+e.message;}
  }
  async function saveTaskTurn(message, output, attachments=[]) {
    try { await request("/api/studio-flow/guide/attachments",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({message,output,attachments})}); }
    catch(error) { $("chatStatus").textContent = "Result shown, but chat history save failed: " + error.message; }
  }
  function renderApprovalCard(item) {
    const card=document.createElement("article"); card.className="rich-card approval-card";
    const heading=document.createElement("strong"); heading.textContent="Publish approval · "+String(item.status||"draft");
    card.append(heading);
    if(item.ffprobe_verified && item.media_url) renderAttachment({name:item.media_name,mime_type:"video/mp4",url:item.media_url,ffprobe_verified:true},card);
    else {const warning=document.createElement("p");warning.textContent="Preview blocked: MP4 is missing, changed, or failed FFprobe verification. Approval is disabled.";card.append(warning);}
    const platforms=(item.platforms||[]).filter(x=>["youtube","instagram","facebook","tiktok"].includes(x));
    const platform=document.createElement("select"); platforms.forEach(x=>{const o=document.createElement("option");o.value=x;o.textContent=x;platform.append(o);});
    const account=document.createElement("input");account.placeholder="Account / channel name";account.maxLength=160;
    const payload=item.payload||{};
    const title=document.createElement("input");title.value=String(payload.title||"").slice(0,100);title.maxLength=100;title.setAttribute("aria-label","Publish title");
    const caption=document.createElement("textarea");caption.value=String(payload.topic||payload.description||payload.title||"").slice(0,5000);caption.maxLength=5000;caption.setAttribute("aria-label","Publish caption");
    const tags=document.createElement("input");tags.placeholder="Tags, comma separated";tags.maxLength=500;
    const privacy=document.createElement("select");["private","unlisted","public"].forEach(x=>{const o=document.createElement("option");o.value=x;o.textContent=x;privacy.append(o);});privacy.value="private";
    [["Platform",platform],["Account",account],["Title",title],["Caption",caption],["Tags",tags],["Privacy",privacy]].forEach(([label,field])=>{const wrap=document.createElement("label");wrap.className="approval-field";const text=document.createElement("span");text.textContent=label;wrap.append(text,field);card.append(wrap);});
    const approve=document.createElement("button");approve.type="button";approve.className="primary-button";approve.textContent="Approve & Queue";
    approve.disabled=!item.ffprobe_verified || item.status!=="awaiting_approval" || !platforms.length;
    approve.addEventListener("click",async()=>{
      if(!account.value.trim()){account.focus();return;}
      const summary=[platform.value,account.value,title.value,caption.value,"Tags: "+tags.value,privacy.value].join("\n");
      if(!window.confirm("Review this exact publish approval:\n\n"+summary+"\n\nThis records approval only; it does not publish."))return;
      approve.disabled=true;
      try{
        const result=await request("/api/publish/approve-and-queue",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
          queue_id:item.id,platform:platform.value,account:account.value.trim(),title:title.value.trim(),
          caption:caption.value,tags:tags.value.split(",").map(x=>x.trim()).filter(Boolean).slice(0,30),
          privacy:privacy.value,confirmation:"I APPROVE THIS PUBLISH QUEUE"
        })});
        heading.textContent="Approval recorded · "+result.status+" · Not published";
        approve.textContent="Queued (not published)";
      }catch(error){$("chatStatus").textContent="Approval failed: "+error.message;approve.disabled=false;}
    });
    card.append(approve); $("chatLog").append(card);
  }
  async function runTaskCommand(message) {
    const text = message.toLowerCase();
    if (/(prepare publish pack|publish pack banao|publish pack तैयार)/.test(text)) {
      const media=await request("/api/media/latest?kind=video");
      const verified=(media.attachments||[]).find(x=>x.ffprobe_verified===true && x.asset_id);
      if(!verified){const output="No FFprobe-verified MP4 is available. Publish pack was not created.";await saveTaskTurn(message,output,[]);logRich("assistant",output);return true;}
      const title=String(verified.name||"SINTU video").replace(/\.mp4$/i,"").slice(0,100);
      const prepared=await request("/api/publish/prepare-from-library",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({asset_id:verified.asset_id,title,topic:"",platforms:["youtube","instagram","facebook"]})});
      const output="Publish pack prepared for Owner review. Separate approval is required; nothing has been uploaded or published.";
      await saveTaskTurn(message,output,[]);logRich("assistant",output);
      const queue=await request("/api/publish/queue");(queue.items||[]).filter(x=>x.id===prepared.queue_id).forEach(renderApprovalCard);
      return true;
    }
    if (/(pdf|launch pack|script|srt|subtitle).*(show|dikhao|दिखाओ|open)|(?:show|dikhao|दिखाओ).*(pdf|launch pack|script|srt)/.test(text)) {
      const data=await request("/api/media/latest?kind=document");
      const output=data.count ? "Latest saved documents, scripts and subtitles:" : "No generated document or launch-pack file was found.";
      await saveTaskTurn(message,output,data.attachments||[]);
      logRich("assistant",output,data.attachments||[]);
      return true;
    }
    if (/(latest video|last video|वीडियो दिखाओ|latest mp4)/.test(text)) {
      const data = await request("/api/media/latest?kind=video");
      const output = data.count ? "Latest generated media · FFprobe status is shown per file:" : "No generated MP4 file was found.";
      await saveTaskTurn(message,output,data.attachments||[]);
      logRich("assistant",output,data.attachments||[]);
      return true;
    }
    if (/(latest image|thumbnail dikhao|image dikhao|तस्वीर दिखाओ)/.test(text)) {
      const data = await request("/api/media/latest?kind=image");
      const output = data.count ? "Latest generated images:" : "No generated image files found.";
      await saveTaskTurn(message,output,data.attachments||[]);
      logRich("assistant",output,data.attachments||[]);
      return true;
    }
    if (/(connected|connect|जुड़ा|जुड़ा|कनेक्ट)/.test(text)) {
      const data = await request("/api/connectors");
      const items = data.connectors || [];
      const output=items.map(x => x.name + ": " + x.status.replaceAll("_"," ")).join("\\n");
      await saveTaskTurn(message,output,[]); logRich("assistant",output);
      loadConnectedApps(); return true;
    }
    if (/(upload queue|publish queue|queue dikhao|queue दिखाओ)/.test(text)) {
      const data = await request("/api/publish/queue");
      const items=data.items||[];
      const output="Publish approval queue · " + items.length + " item(s). Nothing is published automatically.";
      await saveTaskTurn(message,output,[]); logRich("assistant",output);
      items.forEach(renderApprovalCard);
      return true;
    }
    return false;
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
    $("providerReadiness").replaceChildren();const p=health&&health.providers||{},t=p.text||{},i=p.image||{},v=p.voice||{},r=p.renderer||{};
    readiness("Text generation",!!t.groq_configured&&t.groq_model_allowlisted!==false&&t.ready!==false,t.provider||"");
    readiness("Image generation",!!i.cloudflare_configured&&i.cloudflare_quota_verified===true,i.provider||"Quota verification is reported separately");
    readiness("Voice generation",!!v.edge_tts_ready,v.provider||"");readiness("Local voice fallback",!!v.espeak_ng_ready,"Local voice fallback");readiness("Video rendering",!!r.ready,r.provider||"");
  }
  async function loadProfile() {
    $("ownerName").textContent = "Loading account…";
    $("ownerRole").textContent = "Checking authenticated session";
    $("providerReadiness").textContent = "Loading live /api/health data…";
    $("profileStatus").textContent = "";
    try {
      const session = await request("/api/auth/session");
      const isOwner = String(session.role || "").toLowerCase() === "owner";
      $("ownerDiagnostics").hidden = !isOwner;
      const health = isOwner ? await request("/api/health") : {};
      let prefsResult = {};
      try { prefsResult = await request("/api/guide/preferences"); }
      catch (preferencesError) { $("profileStatus").textContent = "Watermark preferences could not be loaded: " + preferencesError.message; }
      state.health = health; state.session = session; state.preferences = prefsResult.preferences || {};
      $("ownerName").textContent = session.is_owner ? "Sintu Kumar" : (session.username || "Signed-in user");
      $("ownerRole").textContent = (session.role || "Unknown role") + (session.authenticated ? " · Authenticated" : " · Local session");
      if (isOwner) paintReadiness(health);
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
  $("menuConnectedApps").addEventListener("click", () => { $("sideMenu").hidden=true; showProfile(); loadConnectedApps(); });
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
  request("/api/studio-flow/guide/history").then(history=>{
    (history.messages || []).forEach(item=>logRich(item.role==="user"?"user":"assistant",item.content,item.attachments||[]));
    if ((history.messages || []).length) $("hero").hidden=true;
  }).catch(()=>{});
  request("/api/health").then(health=>{state.health=health;}).catch(()=>{});
})();