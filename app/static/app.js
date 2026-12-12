const $ = (id) => document.getElementById(id);
$("logout")?.addEventListener("click",async()=>{try{await fetch("/api/auth/logout",{method:"POST"});}finally{location.replace("/login");}});
let latestTaskId = null;
let taskHistoryItems = [];
function renderTaskHistory() {
 const query = $("taskSearch").value.trim().toLowerCase();
 const status = $("taskStatusFilter").value;
 const workflow = $("taskWorkflowFilter").value;
 const filtered = taskHistoryItems.filter(t =>
   (!query || String(t.id).includes(query) || t.prompt.toLowerCase().includes(query)) &&
   (!status || t.status === status) && (!workflow || t.workflow === workflow)
 );
 $("taskFilterSummary").textContent = filtered.length + " of " + taskHistoryItems.length + " recent tasks";
 $("tasks").innerHTML = filtered.length ? filtered.map(t =>
   '<div class="task"><div><b>#'+t.id+' · '+escapeHtml(t.workflow)+'</b><span class="task-status">'+escapeHtml(t.status)+'</span></div>'+
   '<small>'+escapeHtml(t.prompt)+'</small>'+
   (t.output ? '<button class="task-open secondary" data-id="'+t.id+'">View / Download output</button>' : '')+
   (["Failed","Blocked"].includes(t.status) ? ' <button class="task-open secondary" data-retry="'+t.id+'">Retry generation</button>' : '')+
   '</div>'
 ).join("") : '<p class="muted">No tasks match these filters.</p>';
}
$("taskSearch")?.addEventListener("input", renderTaskHistory);
$("taskStatusFilter")?.addEventListener("change", renderTaskHistory);
$("taskWorkflowFilter")?.addEventListener("change", renderTaskHistory);

function parseTimelineEntry(entry) {
 const p=entry.trim().split(":");
 if(p[0]==="image"&&p.length===4&&/^[a-f0-9]{32}$/i.test(p[1]))return {kind:"image",id:p[1].toLowerCase(),duration:Number(p[2]),transition:p[3]};
 if(p[0]==="video"&&p.length===6&&/^[a-f0-9]{32}$/i.test(p[1]))return {kind:"video",id:p[1].toLowerCase(),trimStart:Number(p[2]),trimEnd:p[3]===""?null:Number(p[3]),audioVolume:Number(p[4]),transition:p[5]};
 if(p[0]==="video"&&p.length===5&&/^[a-f0-9]{32}$/i.test(p[1]))return {kind:"video",id:p[1].toLowerCase(),trimStart:Number(p[2]),trimEnd:p[3]===""?null:Number(p[3]),audioVolume:.25,transition:p[4]};
 const legacy=/^(image|video):([a-f0-9]{32}):(\d{1,2}):(cut|fade)$/i.exec(entry.trim());if(!legacy)return null;
 return {kind:legacy[1].toLowerCase(),id:legacy[2].toLowerCase(),duration:legacy[1].toLowerCase()==="image"?Number(legacy[3]):0,trimStart:0,trimEnd:null,audioVolume:.25,transition:legacy[4]};
}
function subtitleLines(){const raw=$("renderSubtitles").value.replace(/\r/g,"");if(!raw.trim())return [];const lines=raw.split("\n").map(line=>line.trim());while(lines.length&&!lines[lines.length-1])lines.pop();return lines;}
function timelineRows(){const entries=$("renderTimeline").value.split("\n").map(parseTimelineEntry).filter(Boolean),scenes=$("renderScenes").value.split("\n");return entries.map((x,i)=>({...x,scene:scenes[i]||""}));}
function structuredTimelineItems(rows=timelineRows()){
 return rows.map(x=>x.kind==="image"
  ?{kind:"image",asset_id:x.id,duration:x.duration,transition:x.transition}
  :{kind:"video",asset_id:x.id,trim_start:x.trimStart||0,trim_end:x.trimEnd??null,audio_volume:x.audioVolume??.25,transition:x.transition});
}
function syncTimelineFields(rows){
 $("renderTimeline").value=rows.map(x=>x.kind==="image"?"image:"+x.id+":"+x.duration+":"+x.transition:"video:"+x.id+":"+(x.trimStart||0)+":"+(x.trimEnd??"")+":"+(x.audioVolume??.25)+":"+x.transition).join("\n");
 $("renderScenes").value=rows.map(x=>x.scene||"").join("\n");
 $("renderImageIds").value=rows.filter(x=>x.kind==="image").map(x=>x.id).join(", ");$("renderVideoIds").value=rows.filter(x=>x.kind==="video").map(x=>x.id).join(", ");renderTimelineEditor(rows);
 // Notify editor draft recovery when timeline edits are made programmatically (move/remove/trim).
 $("renderTimeline").dispatchEvent(new Event("input", {bubbles:true}));
}
function renderTimelineEditor(rows=timelineRows()){
 const e=$("timelineEditor");if(!rows.length){e.innerHTML='<p class="muted">Abhi timeline khaali hai. AI image ya AI video generate karein.</p>';return;}
 e.innerHTML=rows.map((x,i)=>{
  const preview=x.kind==="image"?'<img src="/api/images/'+x.id+'" alt="Scene '+(i+1)+' preview" loading="lazy" style="width:100%;max-height:170px;object-fit:contain;background:#111;border-radius:8px">':'<video src="/api/ai-videos/'+x.id+'" controls playsinline preload="metadata" style="width:100%;max-height:170px;background:#111"></video>';
  const edit=x.kind==="image"?'<label>Duration (seconds, 2–12)</label><input type="number" min="2" max="12" data-field="duration" data-index="'+i+'" value="'+x.duration+'">':'<div class="actions"><label>Start (sec)<input type="number" min="0" max="600" step="0.1" data-field="trimStart" data-index="'+i+'" value="'+(x.trimStart||0)+'"></label><label>End (sec; blank = full end)<input type="number" min="0.1" max="600" step="0.1" data-field="trimEnd" data-index="'+i+'" value="'+(x.trimEnd??"")+'"></label></div><label>Original clip audio: <span data-volume-label="'+i+'">'+Math.round((x.audioVolume??.25)*100)+'%</span></label><input type="range" min="0" max="200" step="5" data-field="audioVolume" data-index="'+i+'" value="'+Math.round((x.audioVolume??.25)*100)+'"><p class="muted">0% = mute, 100% = normal, 200% = double gain. Voiceover/music separately mix honge.</p>';
  return '<article class="panel timeline-row" style="margin:10px 0;padding:12px"><div class="actions"><strong>Scene '+(i+1)+' · '+x.kind.toUpperCase()+'</strong><button type="button" data-action="up" data-index="'+i+'" '+(i===0?'disabled':'')+'>↑</button><button type="button" data-action="down" data-index="'+i+'" '+(i===rows.length-1?'disabled':'')+'>↓</button><button type="button" data-action="remove" data-index="'+i+'">Remove</button></div>'+preview+'<label>Scene description</label><input data-field="scene" data-index="'+i+'" maxlength="500" value="'+escapeHtml(x.scene||"")+'">'+edit+'<label>Transition after this scene</label><select data-field="transition" data-index="'+i+'"><option value="cut" '+(x.transition==="cut"?"selected":"")+'>Cut</option><option value="fade" '+(x.transition==="fade"?"selected":"")+'>Fade to/from black</option></select></article>';
 }).join("");
}
$("flowClipImportButton")?.addEventListener("click", async () => {
 const picker=$("flowClipFiles"),notice=$("flowClipImportNotice"),button=$("flowClipImportButton");
 const files=Array.from(picker?.files||[]);
 if(!files.length){notice.textContent="Pehle Google Flow se download ki hui MP4 clips select karein.";return;}
 if(files.some(file=>!file.name.toLowerCase().endsWith(".mp4")||file.size<=0||file.size>512*1024*1024)){notice.textContent="Har file .mp4 honi chahiye aur 512 MB se chhoti honi chahiye.";return;}
 button.disabled=true;let imported=0;const failures=[];
 try{
  for(const file of files){
   notice.textContent="Importing "+(imported+1)+" / "+files.length+": "+file.name;
   try{
    const response=await fetch("/api/flow/import?filename="+encodeURIComponent(file.name),{method:"POST",headers:{"Content-Type":"video/mp4"},body:file});
    const result=await response.json();if(!response.ok)throw new Error(result.detail||"Import failed");
    queueTimelineAsset("video",result.video_id,"Google Flow: "+file.name);imported++;
   }catch(error){failures.push(file.name+": "+error.message);}
  }
  notice.textContent=imported+" Flow clip(s) imported and added to timeline."+ (failures.length?" Failed: "+failures.join(" | "):"");
  picker.value="";
 }finally{button.disabled=false;}
});
function queueTimelineAsset(kind,id,sceneText){const rows=timelineRows();if(rows.some(x=>x.kind===kind&&x.id===id))return;rows.push({kind,id,duration:kind==="image"?Number($("sceneSeconds").value||4):0,trimStart:0,trimEnd:null,audioVolume:.25,transition:$("renderTransition").value||"fade",scene:sceneText||"Generated "+kind+" scene"});syncTimelineFields(rows);}
$("timelineEditor").addEventListener("click",event=>{
 const b=event.target.closest("button[data-action]");if(!b)return;
 const rows=timelineRows(),i=Number(b.dataset.index),action=b.dataset.action;
 const subtitleField=$("renderSubtitles"),subtitleText=subtitleField.value.replace(/\r/g,"");
 const subtitleRows=subtitleText.trim()?subtitleText.split("\n"):[];
 while(subtitleRows.length&&!subtitleRows[subtitleRows.length-1].trim())subtitleRows.pop();
 const subtitlesAligned=subtitleRows.length===rows.length;
 if(action==="remove"){rows.splice(i,1);if(subtitlesAligned)subtitleRows.splice(i,1);}
 if(action==="up"&&i>0){[rows[i-1],rows[i]]=[rows[i],rows[i-1]];if(subtitlesAligned)[subtitleRows[i-1],subtitleRows[i]]=[subtitleRows[i],subtitleRows[i-1]];}
 if(action==="down"&&i<rows.length-1){[rows[i+1],rows[i]]=[rows[i],rows[i+1]];if(subtitlesAligned)[subtitleRows[i+1],subtitleRows[i]]=[subtitleRows[i],subtitleRows[i+1]];}
 if(subtitlesAligned)subtitleField.value=subtitleRows.join("\n");
 syncTimelineFields(rows);
});
$("timelineEditor").addEventListener("input",event=>{
 if(event.target.dataset.field!=="audioVolume")return;
 const i=Number(event.target.dataset.index),label=$("timelineEditor").querySelector('[data-volume-label="'+i+'"]');
 if(label)label.textContent=event.target.value+"%";
 const video=event.target.closest(".timeline-row")?.querySelector("video");if(video)video.volume=Math.min(1,Number(event.target.value)/100);
});
function updateTimelineTrim(item,field,rawValue){
 const previous=item[field];
 const next=rawValue===""&&field==="trimEnd"?null:Number(rawValue);
 if((field!=="trimStart"&&field!=="trimEnd")||(next!==null&&(!Number.isFinite(next)||next<0||next>600)))return {valid:false,value:previous};
 if(field==="trimStart"&&item.trimEnd!==null&&item.trimEnd<=next)return {valid:false,value:previous??0};
 if(field==="trimEnd"&&next!==null&&next<=item.trimStart)return {valid:false,value:previous??""};
 item[field]=next;
 return {valid:true,value:next};
}
$("timelineEditor").addEventListener("change",event=>{
 const field=event.target.dataset.field;if(!field)return;const rows=timelineRows(),x=rows[Number(event.target.dataset.index)];if(!x)return;
 if(field==="duration"){const n=Number(event.target.value);if(!Number.isInteger(n)||n<2||n>12){event.target.value=x.duration;return;}x.duration=n;}
 else if(field==="trimStart"||field==="trimEnd"){const result=updateTimelineTrim(x,field,event.target.value);if(!result.valid){event.target.value=result.value;return;}}
 else if(field==="audioVolume")x.audioVolume=Number(event.target.value)/100;
 else x[field]=event.target.value;syncTimelineFields(rows);
});
let activeTimelinePreview = null;
function stopActiveTimelinePreview(message="Preview stopped."){
 if(!activeTimelinePreview)return;
 const current=activeTimelinePreview;
 activeTimelinePreview=null;
 current.stop();
 const notice=$("timelinePreviewNotice");
 if(notice)notice.textContent=message;
}
async function playTimelinePreview(){
 stopActiveTimelinePreview("Restarting timeline preview…");
 const rows=timelineRows(),stage=$("timelinePreviewStage"),notice=$("timelinePreviewNotice");
 if(!rows.length){notice.textContent="Preview ke liye scenes add karein.";return;}
 let cancelled=false,finishCurrent=null;
 const session={stop:()=>{cancelled=true;if(finishCurrent)finishCurrent(false);}};
 activeTimelinePreview=session;
 $("timelinePreviewStop").onclick=()=>stopActiveTimelinePreview();
 const waitForImage=(item,durationMs)=>{
  stage.innerHTML='<img alt="Timeline scene" style="width:100%;max-height:420px;object-fit:contain" src="/api/images/'+item.id+'">';
  const image=stage.querySelector("img");
  return new Promise((resolve,reject)=>{
   let settled=false,timer=null,loadTimer=setTimeout(()=>onError(),30000);
   const cleanup=()=>{
    if(timer!==null)clearTimeout(timer);
    if(loadTimer!==null)clearTimeout(loadTimer);
    image.removeEventListener("load",onLoad);
    image.removeEventListener("error",onError);
   };
   const finish=keepGoing=>{if(settled)return;settled=true;cleanup();finishCurrent=null;resolve(keepGoing);};
   const onLoad=()=>{
    if(settled)return;
    if(loadTimer!==null){clearTimeout(loadTimer);loadTimer=null;}
    timer=setTimeout(()=>finish(true),durationMs);
   };
   const onError=()=>{
    if(settled)return;
    settled=true;cleanup();finishCurrent=null;
    reject(new Error("Timeline image preview load failed."));
   };
   image.addEventListener("load",onLoad,{once:true});
   image.addEventListener("error",onError,{once:true});
   finishCurrent=keepGoing=>finish(keepGoing);
   if(image.complete){if(image.naturalWidth>0)onLoad();else onError();}
  });
 };
 const waitForVideo=(item)=>{
  stage.innerHTML='<video controls playsinline style="width:100%;max-height:420px" src="/api/ai-videos/'+item.id+'"></video>';
  const video=stage.querySelector("video");
  const requestedVolume=Number(item.audioVolume??.25);
  video.volume=Number.isFinite(requestedVolume)?Math.max(0,Math.min(1,requestedVolume)):.25;
  return new Promise((resolve,reject)=>{
   let settled=false,metadataHandled=false,playbackStarted=false,seekTimer=null,loadTimer=setTimeout(()=>onError(),30000);
   const cleanup=()=>{
    if(seekTimer!==null)clearTimeout(seekTimer);
    if(loadTimer!==null)clearTimeout(loadTimer);
    video.removeEventListener("loadedmetadata",onMetadata);
    video.removeEventListener("seeked",onSeeked);
    video.removeEventListener("timeupdate",onTimeUpdate);
    video.removeEventListener("ended",onEnded);
    video.removeEventListener("error",onError);
    video.pause();
   };
   const finish=(keepGoing)=>{if(settled)return;settled=true;cleanup();finishCurrent=null;resolve(keepGoing);};
   const fail=message=>{if(settled)return;settled=true;cleanup();finishCurrent=null;reject(new Error(message));};
   const startPlayback=()=>{
    if(settled||playbackStarted)return;
    playbackStarted=true;
    try{
     const playback=video.play();
     if(playback&&typeof playback.catch==="function")playback.catch(error=>{if(!cancelled){settled=true;cleanup();finishCurrent=null;reject(error);}});
    }catch(error){onError();}
   };
   const onSeeked=()=>{if(seekTimer!==null){clearTimeout(seekTimer);seekTimer=null;}startPlayback();};
   const onMetadata=()=>{
    if(metadataHandled||settled)return;
    metadataHandled=true;
    if(loadTimer!==null){clearTimeout(loadTimer);loadTimer=null;}
    const trimStart=Number(item.trimStart)||0;
    const trimEnd=item.trimEnd==null?null:Number(item.trimEnd);
    if(!Number.isFinite(video.duration)||!Number.isFinite(trimStart)||trimStart<0||trimStart>600||trimStart>=video.duration||(trimEnd!==null&&(!Number.isFinite(trimEnd)||trimEnd<=trimStart||trimEnd>600||trimEnd>video.duration+0.05||trimEnd-trimStart<0.25))){fail("Video trim range source clip ki duration ke andar aur kam se kam 0.25 seconds hona chahiye.");return;}
    try{
     if(trimStart>0.05&&Math.abs(video.currentTime-trimStart)>0.05){
      video.addEventListener("seeked",onSeeked,{once:true});
      seekTimer=setTimeout(()=>onError(),30000);
      video.currentTime=trimStart;
      return;
     }
    }catch(error){onError();return;}
    startPlayback();
   };
   const onTimeUpdate=()=>{if(item.trimEnd!=null&&video.currentTime>=item.trimEnd)finish(true);};
   const onEnded=()=>finish(true);
   const onError=()=>{if(settled)return;settled=true;cleanup();finishCurrent=null;reject(new Error("Timeline video preview load/playback failed."));};
   video.addEventListener("loadedmetadata",onMetadata,{once:true});
   video.addEventListener("timeupdate",onTimeUpdate);
   video.addEventListener("ended",onEnded,{once:true});
   video.addEventListener("error",onError,{once:true});
   finishCurrent=keepGoing=>finish(keepGoing);
   if(video.readyState>=1)onMetadata();
  });
 };
 try{
  for(let index=0;index<rows.length&&!cancelled;index++){
   const item=rows[index];
   notice.textContent="Preview scene "+(index+1)+" / "+rows.length;
   const keepGoing=item.kind==="image"
    ?await waitForImage(item,item.duration*1000)
    :await waitForVideo(item);
   if(!keepGoing||cancelled)break;
  }
  if(activeTimelinePreview===session){activeTimelinePreview=null;notice.textContent=cancelled?"Preview stopped.":"Sequence preview complete.";}
 }catch(error){
  if(activeTimelinePreview===session){activeTimelinePreview=null;notice.textContent=error.message||"Timeline preview failed.";}
 }
}
$("timelinePreviewPlay").addEventListener("click",playTimelinePreview);

async function request(path, options={}) {
  const response = await fetch(path, {...options, headers:{"Content-Type":"application/json", ...(options.headers || {})}});
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "Request failed");
  return data;
}
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function renderLocalAiRuntime(providers) {
  const target = $("localAiRuntimeStatus");
  if (!target) return;
  const local = providers?.local || {};
  const compatible = local.openai_compatible || {};
  const state = local.model_available ? "READY" : local.service_running ? "SERVER RUNNING · MODEL MISSING" : "SERVER NOT RUNNING";
  const compatibleState = compatible.model_available ? "READY" : compatible.service_running ? "SERVER RUNNING · MODEL MISSING" : "NOT RUNNING";
  const rows = [
    ["Selected local engine", local.backend || "none", "Preference: " + (local.backend_preference || "auto")],
    ["Ollama", local.service_running && local.backend === "ollama" ? "ACTIVE" : (local.service_running ? "SERVICE DETECTED" : "NOT DETECTED"), (local.base_url || "http://127.0.0.1:11434") + " · model: " + (local.model || "qwen2.5:3b")],
    ["Local model readiness", state, local.model_available ? "Local model is available for inference." : "A running server alone is not enough; its model must also be loaded."],
    ["llama.cpp / OpenAI-compatible", compatibleState, (compatible.base_url || "http://127.0.0.1:8080/v1") + " · model: " + (compatible.model || "auto")],
    ["Paid fallback", providers?.paid_upgrades_allowed ? "OWNER POLICY ENABLED" : "LOCKED", "No automatic paid-provider fallback."]
  ];
  target.innerHTML = rows.map(([label, value, detail]) =>
    '<div><b>' + escapeHtml(label) + '</b><span><strong>' + escapeHtml(value) + '</strong><br>' + escapeHtml(detail) + '</span></div>'
  ).join("");
}
function renderProductionReadiness(capabilities) {
  const target = $("productionReadinessStatus");
  if (!target) return;
  const local = capabilities?.providers || {};
  const image = capabilities?.image_generation || {};
  const video = capabilities?.ai_video_generation || {};
  const voice = capabilities?.voiceover || {};
  const music = capabilities?.ai_music_generation || {};
  const renderer = capabilities?.storyboard_renderer || {};
  const blender = capabilities?.blender_3d || {};
  const status = (ready, fallback) => ready ? "READY · LOCAL" : fallback;
  const rows = [
    ["Master text AI", local.local ? "READY · LOCAL MODEL" : "BLOCKED · LOCAL MODEL NOT READY", "Paid upgrades " + (capabilities?.paid_upgrades_allowed ? "owner-enabled" : "locked") + "; automatic paid fallback is disabled."],
    ["Image generation", status(image.comfyui_available, image.local_available ? "PROCEDURAL FALLBACK · NOT AI" : "BLOCKED"), image.provider || "No image provider detected."],
    ["AI video generation", status(video.local_available, "BLOCKED · LOCAL VIDEO WORKFLOW MISSING"), video.provider || "ComfyUI/video workflow needs a compatible host and model."],
    ["Hindi voiceover", voice.local_available ? ((voice.local_engine || "").toLowerCase().includes("espeak") ? "READY · BASIC SYNTHETIC" : "READY · " + (voice.local_engine || "LOCAL TTS")) : "BLOCKED · PIPER / HINDI TTS MODEL MISSING", voice.local_engine || "No local Hindi TTS engine detected."],
    ["Music generation", music.local_available ? "READY · LOCAL" : "BLOCKED · LOCAL MUSIC ENGINE MISSING", music.provider || "Music generation unavailable."],
    ["MP4 renderer", renderer.available ? "READY · FFMPEG" : "BLOCKED · FFMPEG MISSING", renderer.output || "FFmpeg renderer not available."],
    ["3D / Blender", blender.available ? "READY · BLENDER" : "OPTIONAL · BLENDER MISSING", blender.engine || "3D rendering requires Blender."]
  ];
  target.innerHTML = rows.map(([label, value, detail]) =>
    '<div><b>' + escapeHtml(label) + '</b><span><strong>' + escapeHtml(value) + '</strong><br>' + escapeHtml(detail) + '</span></div>'
  ).join("");
}
async function refreshProductionReadiness() {
  const button = $("productionReadinessRefresh");
  if (button) button.disabled = true;
  try {
    renderProductionReadiness(await request("/api/capabilities"));
  } catch (error) {
    const target = $("productionReadinessStatus");
    if (target) target.textContent = "Production readiness check unavailable: " + error.message;
  } finally {
    if (button) button.disabled = false;
  }
}
$("productionReadinessRefresh")?.addEventListener("click", refreshProductionReadiness);

async function refreshLocalAiRuntime() {
  const button = $("localAiRefresh");
  if (button) button.disabled = true;
  try {
    const providers = await request("/api/providers");
    renderLocalAiRuntime(providers);
  } catch (error) {
    const target = $("localAiRuntimeStatus");
    if (target) target.textContent = "Local AI diagnostics unavailable: " + error.message;
  } finally {
    if (button) button.disabled = false;
  }
}
$("localAiRefresh")?.addEventListener("click", refreshLocalAiRuntime);

async function refresh() {
  try {
    const [status,agents,studioAgents,tasks,providers,workflows,capabilities] = await Promise.all([
      request("/api/status"), request("/api/agents"), request("/api/studio/agents"), request("/api/tasks"),
      request("/api/providers"), request("/api/workflows"), request("/api/capabilities")
    ]);
    $("health").textContent = "API online";
    renderProductionReadiness(capabilities);
    $("agentCount").textContent = studioAgents.total_role_instances;
    $("workflowCount").textContent = workflows.total;
    $("taskCount").textContent = status.tasks_saved;
    $("doneCount").textContent = status.tasks_completed;
    const available = [];
    const local = providers.local || {};
    renderLocalAiRuntime(providers);
    if (local.configured) available.push("Free local " + (local.backend || "AI") + " · " + (local.model || "model ready"));
    if (providers.paid_upgrades_allowed && providers.openai.configured) available.push("OpenAI (optional)");
    if (providers.paid_upgrades_allowed && providers.gemini.configured) available.push("Gemini (optional)");
    if (providers.paid_upgrades_allowed && providers.deepseek.configured) available.push("DeepSeek (optional)");
    if (providers.paid_upgrades_allowed && providers.claude.configured) available.push("Claude (optional)");
    const localState = local.configured
      ? "Local engine READY"
      : (local.service_running ? "Local server RUNNING, model NOT READY" : "Local AI server NOT RUNNING");
    const compatible = local.openai_compatible || {};
    const localHint = local.configured ? "" :
      " · Ollama: " + (local.base_url || "127.0.0.1:11434") +
      " · llama.cpp/OpenAI-compatible: " + (compatible.base_url || "127.0.0.1:8080/v1") +
      " · Start a local server and load a GGUF/model before generation.";
    $("providerStatus").textContent = localState + " · backend: " + (local.backend || "none") +
      " · selected: " + providers.selected + (available.length ? " · " + available.join(" + ") : "") +
      localHint + " · Paid fallback stays disabled without Owner approval.";
    $("agents").innerHTML = agents.agents.map(a =>
      '<div class="agent"><span>'+a.id+'. '+escapeHtml(a.name)+'</span><small>'+escapeHtml(a.status)+'</small></div>'
    ).join("");
    taskHistoryItems = tasks.tasks;
    renderTaskHistory();
    refreshAgentSystem();
  } catch (error) { $("health").textContent = "API unavailable"; }
}

async function refreshAgentSystem() {
  const summary = $("agentSystemSummary");
  const runs = $("agentSystemRuns");
  if (!summary || !runs) return;
  try {
    const data = await request("/api/admin/agent-system/status");
    const counts = data.recent_run_counts || {};
    summary.innerHTML = [
      ["Specialist roles", data.specialist_role_instances],
      ["Independent checker roles", data.independent_checker_role_instances],
      ["Independent background agents running", data.independent_background_agents_running],
      ["Local model", data.local_model_configured ? "Configured" : "Not configured"],
      ["Recent runs", data.recent_runs_limit],
      ["Completed", counts.completed || 0],
      ["Paused / failed", (counts.paused || 0) + (counts.failed || 0)]
    ].map(([label, value]) => '<article class="integration-card"><b>'+escapeHtml(label)+'</b><strong>'+escapeHtml(value)+'</strong></article>').join("");
    runs.innerHTML = (data.recent_runs || []).map(run =>
      '<div class="admin-row"><b>'+escapeHtml(run.topic || run.id)+'</b><span>'+escapeHtml(run.status)+'</span>'+
      '<small>Role: '+escapeHtml(run.current_role || "—")+' · Steps: '+escapeHtml(run.steps_completed)+
      ' · Checker PASS: '+escapeHtml(run.checker_passes)+' · FAIL: '+escapeHtml(run.checker_failures)+
      (run.error ? ' · '+escapeHtml(run.error) : '')+'</small></div>'
    ).join("") || '<p class="muted">No production runs recorded yet.</p>';
  } catch (error) {
    summary.textContent = "Agent operations status unavailable: " + error.message;
    runs.textContent = "Run history unavailable.";
  }
}
$("agentSystemRefresh")?.addEventListener("click", refreshAgentSystem);

async function loadTeam() {
  try {
    const workflow = $("workflow").value;
    const data = await request("/api/workflows/" + encodeURIComponent(workflow) + "/team");
    const names = data.team.map(role => role.name).join(" · ");
    $("teamStatus").textContent = "Assigned role team (" + data.team.length + "): " + names +
      " — each specialist has a separate checker role. The production run executes worker and checker as separate local-model requests.";
  } catch (error) {
    $("teamStatus").textContent = "Workflow team details unavailable.";
  }
}
$("workflow").addEventListener("change", loadTeam);

async function generate() {
  const prompt = $("prompt").value.trim();
  if (!prompt) { $("notice").textContent = "Pehle apna topic ya prompt likhein."; $("prompt").focus(); return; }
  $("submit").disabled = true;
  $("resultWrap").hidden = true;
  $("notice").textContent = "AI production package generate kar raha hai…";
  try {
    const result = await request("/api/generate", {
      method:"POST",
      body:JSON.stringify({prompt,workflow:$("workflow").value})
    });
    latestTaskId = result.id;
    $("notice").textContent = "Task #"+result.id+" · "+result.provider+" · "+result.model+" · Completed";
    $("result").textContent = result.output;
    $("resultWrap").hidden = false;
    await refresh();
loadTeam();
  } catch (error) {
    $("notice").textContent = error.message;
    await refresh();
  } finally { $("submit").disabled = false; }
}
$("submit").addEventListener("click", generate);
$("clear").addEventListener("click", () => {
  $("prompt").value = "";
  $("notice").textContent = "";
  $("prompt").focus();
});
$("refresh").addEventListener("click", refresh);

function calendarEscape(value) {
 return String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}
function analyticsEscape(value){return String(value??"").replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));}
function formatAnalyticsDuration(seconds){const n=Math.max(0,Math.round(Number(seconds)||0));return Math.floor(n/60)+"m "+(n%60)+"s";}
async function loadYouTubeAnalytics(){
 const panel=$("youtubeAnalyticsPanel");if(!panel)return;
 const notice=$("youtubeAnalyticsNotice"),button=$("youtubeAnalyticsRefresh");
 button.disabled=true;notice.textContent="YouTube se official analytics load ho rahe hain…";
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const end=$("youtubeAnalyticsEnd").value,start=$("youtubeAnalyticsStart").value;
  const params=new URLSearchParams();if(start)params.set("start_date",start);if(end)params.set("end_date",end);
  const data=await request("/api/admin/youtube/analytics?"+params.toString());
  const t=data.totals||{};
  const cards=[["Views",Number(t.views||0).toLocaleString()],["Watch time",Number(t.estimatedMinutesWatched||0).toLocaleString()+" min"],["Average view",formatAnalyticsDuration(t.averageViewDuration)],["Subscribers gained",Number(t.subscribersGained||0).toLocaleString()],["Subscribers lost",Number(t.subscribersLost||0).toLocaleString()]];
  if(data.revenue?.available){cards.push(["Estimated revenue","₹"+Number(data.revenue.estimated_revenue||0).toFixed(2)]);cards.push(["Ad impressions",Number(data.revenue.ad_impressions||0).toLocaleString()]);cards.push(["Playback CPM","₹"+Number(data.revenue.playback_based_cpm||0).toFixed(2)]);}
  $("youtubeAnalyticsTotals").innerHTML=cards.map(([label,value])=>'<div class="integration-card"><strong>'+analyticsEscape(value)+'</strong><span>'+analyticsEscape(label)+'</span></div>').join("");
  $("youtubeAnalyticsDaily").innerHTML=(data.daily||[]).slice(-31).reverse().map(row=>'<div class="admin-row"><strong>'+analyticsEscape(row.date||"")+'</strong><span>'+Number(row.views||0).toLocaleString()+' views · '+Number(row.watch_minutes||0).toLocaleString()+' min · +'+Number(row.subscribers_gained||0)+' / -'+Number(row.subscribers_lost||0)+' subs</span></div>').join("")||'<p class="muted">Is date range mein daily data nahi mila.</p>';
  $("youtubeAnalyticsVideos").innerHTML=(data.top_videos||[]).map((video,i)=>'<div class="admin-row"><strong>#'+(i+1)+' · '+analyticsEscape(video.video_id)+'</strong><span>'+Number(video.views||0).toLocaleString()+' views · '+Number(video.watch_minutes||0).toLocaleString()+' min · <a href="'+analyticsEscape(video.url)+'" target="_blank" rel="noopener noreferrer">Open video</a></span></div>').join("")||'<p class="muted">Is range mein video report nahi mili.</p>';
  notice.textContent=data.channel+" · "+data.start_date+" to "+data.end_date+" · "+data.note+" · "+(data.revenue?.note||"");
 }catch(error){notice.textContent=error.message;}
 finally{button.disabled=false;}
}
$("youtubeAnalyticsRefresh")?.addEventListener("click",loadYouTubeAnalytics);
async function loadYouTubeReach(){
 const panel=$("youtubeReachPanel");if(!panel)return;
 const notice=$("youtubeReachNotice");
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const data=await request("/api/admin/youtube/reach");
  const setup=$("youtubeReachSetup");setup.hidden=!!data.configured;
  if(data.available){
   const totals=data.totals||{};
   $("youtubeReachTotals").innerHTML=[["Thumbnail impressions",Number(totals.thumbnail_impressions||0).toLocaleString()],["Thumbnail CTR",(Number(totals.thumbnail_ctr||0)*100).toFixed(2)+"%"]]
    .map(([label,value])=>'<div class="integration-card"><strong>'+analyticsEscape(value)+'</strong><span>'+analyticsEscape(label)+'</span></div>').join("");
   $("youtubeReachDaily").innerHTML=(data.daily||[]).slice().reverse().map(x=>'<div class="admin-row"><strong>'+analyticsEscape(x.date)+'</strong><span>'+Number(x.impressions).toLocaleString()+' impressions · '+(Number(x.ctr||0)*100).toFixed(2)+'% CTR</span></div>').join("");
   $("youtubeReachVideos").innerHTML=(data.top_videos||[]).map((x,i)=>'<div class="admin-row"><strong>#'+(i+1)+' · '+analyticsEscape(x.video_id)+'</strong><span>'+Number(x.impressions).toLocaleString()+' impressions · '+(Number(x.ctr||0)*100).toFixed(2)+'% CTR · <a href="'+analyticsEscape(x.url)+'" target="_blank" rel="noopener noreferrer">Open video</a></span></div>').join("");
  }else{
   $("youtubeReachTotals").innerHTML="";$("youtubeReachDaily").innerHTML="";$("youtubeReachVideos").innerHTML="";
  }
  notice.textContent=data.note;
 }catch(e){notice.textContent=e.message;}
}
$("youtubeReachRefresh")?.addEventListener("click",loadYouTubeReach);
$("youtubeReachSetup")?.addEventListener("click",async()=>{
 const button=$("youtubeReachSetup");button.disabled=true;
 try{const result=await request("/api/admin/youtube/reach/setup",{method:"POST"});$("youtubeReachNotice").textContent=result.note;await loadYouTubeReach();
loadYouTubeComments();
if($("youtubeRetentionPanel")){$("youtubeRetentionPanel").hidden=false;}}
 catch(e){$("youtubeReachNotice").textContent=e.message;}
 finally{button.disabled=false;}
});
let youtubeCommentsNextPageToken = "";
let youtubeCommentsCounts = {total:0,possible_spam:0,positive:0,negative:0,questions:0,other:0};
let youtubeCommentsItems = [];
async function loadYouTubeComments(loadMore=false){
 const panel=$("youtubeCommentsPanel");if(!panel)return;
 const button=$("youtubeCommentsRefresh"),more=$("youtubeCommentsMore"),notice=$("youtubeCommentsNotice");
 if(loadMore&&!youtubeCommentsNextPageToken)return;
 button.disabled=true;if(more)more.disabled=true;
 notice.textContent=loadMore?"Aur comments load ho rahe hain…":"Recent YouTube comments analyze ho rahe hain…";
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  if(!loadMore){youtubeCommentsNextPageToken="";youtubeCommentsCounts={total:0,possible_spam:0,positive:0,negative:0,questions:0,other:0};youtubeCommentsItems=[];}
  const query="/api/admin/youtube/comments?limit=50"+(loadMore?"&page_token="+encodeURIComponent(youtubeCommentsNextPageToken):"");
  const data=await request(query),c=data.counts||{};
  Object.keys(youtubeCommentsCounts).forEach(key=>youtubeCommentsCounts[key]+=(Number(c[key])||0));
  youtubeCommentsItems=youtubeCommentsItems.concat(data.comments||[]);
  youtubeCommentsNextPageToken=data.next_page_token||"";
  renderYouTubeCommentTotals();
  renderYouTubeComments();
  if(more)more.hidden=!youtubeCommentsNextPageToken;
  notice.textContent=data.note+" Loaded "+youtubeCommentsItems.length+" comments.";
  if(!loadMore)await loadYouTubeSavedReviews(false);
 }catch(e){notice.textContent=e.message;}
 finally{button.disabled=false;if(more)more.disabled=false;}
}
let youtubeSavedReviewsOffset=0;
let youtubeSavedReviewsTotal=0;
let youtubeSavedReviewsItems=[];
let youtubeSavedReviewSelectedIds=new Set();
async function loadYouTubeSavedReviews(loadMore=false){
 const list=$("youtubeSavedReviewsList"),notice=$("youtubeSavedReviewsNotice"),more=$("youtubeSavedReviewsMore");
 if(!list||!notice)return;
 const status=$("youtubeSavedReviewsFilter")?.value||"";
 const category=$("youtubeSavedReviewsCategory")?.value||"";
 const sort=$("youtubeSavedReviewsSort")?.value||"newest";
 const search=$("youtubeSavedReviewsSearch")?.value.trim()||"";
 const owner=$("youtubeSavedReviewsOwnerFilter")?.value.trim()||"";
 const due=$("youtubeSavedReviewsDueFilter")?.value||"";
 if(!loadMore){youtubeSavedReviewsOffset=0;youtubeSavedReviewsItems=[];youtubeSavedReviewSelectedIds.clear();}
 if(!loadMore&&typeof loadYouTubeFollowUpSummary==="function")loadYouTubeFollowUpSummary();
 notice.textContent="Saved review queue load ho rahi hai…";
 if(more)more.disabled=true;
 try{
  const params=new URLSearchParams({limit:"50",offset:String(youtubeSavedReviewsOffset),sort});
  if(status)params.set("review_status",status);
  if(category)params.set("classification",category);
  if(search)params.set("search",search);
  if(owner)params.set("assigned_to",owner);
  if(due)params.set("follow_up_filter",due);
  const data=await request("/api/admin/youtube/comments/reviews?"+params.toString());
  youtubeSavedReviewsTotal=Number(data.total)||0;
  youtubeSavedReviewsItems=youtubeSavedReviewsItems.concat(data.items||[]);
  youtubeSavedReviewsOffset+=((data.items||[]).length);
  list.innerHTML=youtubeSavedReviewsItems.map((item,index)=>{
   const status=item.review_status||"pending";
   const option=value=>'<option value="'+value+'"'+(status===value?" selected":"")+'>'+({pending:"Pending",reviewed:"Reviewed",follow_up:"Follow-up",resolved:"Resolved"}[value])+'</option>';
   return '<div class="admin-row" data-saved-review-index="'+index+'"><label><input type="checkbox" class="youtube-saved-review-select" data-comment-id="'+analyticsEscape(item.comment_id)+'"'+(youtubeSavedReviewSelectedIds.has(item.comment_id)?" checked":"")+'> Select for bulk review</label><strong>'+analyticsEscape(item.author||"Unknown author")+' · '+analyticsEscape(item.classification||"other")+'</strong><span>'+analyticsEscape(item.text||"Comment text not stored")+'</span><span>'+analyticsEscape(item.video_id)+' · '+Number(item.likes||0).toLocaleString()+' likes · '+analyticsEscape(item.published_at||"")+'</span><label>Assigned to<input class="youtube-saved-review-assignee" maxlength="120" value="'+analyticsEscape(item.assigned_to||"")+'" placeholder="Owner / team member"></label><label>Follow-up date<input class="youtube-saved-review-followup" type="date" value="'+analyticsEscape((item.follow_up_at||"").slice(0,10))+'"></label><label>Review status<select class="youtube-saved-review-status">'+["pending","reviewed","follow_up","resolved"].map(option).join("")+'</select></label><label>Internal review note<textarea class="youtube-saved-review-notes" rows="2" maxlength="1000">'+analyticsEscape(item.notes||"")+'</textarea></label><div class="button-row"><button class="secondary youtube-saved-review-save" type="button">Save changes</button><button class="secondary youtube-saved-review-history" type="button">View history</button></div><div class="muted youtube-saved-review-history-list" aria-live="polite"></div><span class="muted">Last reviewed: '+analyticsEscape(item.updated_at||"")+'</span></div>';
  }).join("")||'<p class="muted">Saved review queue empty hai.</p>';
  if(more)more.hidden=youtubeSavedReviewsOffset>=youtubeSavedReviewsTotal;
  updateYouTubeSavedReviewBulkControls();
  notice.textContent="Saved reviews: "+youtubeSavedReviewsItems.length+" / "+youtubeSavedReviewsTotal+".";
 }catch(e){notice.textContent=e.message;}
 finally{if(more)more.disabled=false;}
}
function renderYouTubeCommentTotals(){
 const totals=youtubeCommentsCounts;
 const reviewTotals={pending:0,reviewed:0,follow_up:0,resolved:0};
 youtubeCommentsItems.forEach(item=>{const status=item.review_status||"pending";if(Object.prototype.hasOwnProperty.call(reviewTotals,status))reviewTotals[status]++;});
 $("youtubeCommentsTotals").innerHTML=[["Total",totals.total],["Possible spam",totals.possible_spam],["Positive",totals.positive],["Negative",totals.negative],["Questions",totals.questions],["Pending review",reviewTotals.pending],["Reviewed",reviewTotals.reviewed],["Follow-up",reviewTotals.follow_up],["Resolved",reviewTotals.resolved]]
  .map(([label,value])=>'<div class="integration-card"><strong>'+analyticsEscape(value)+'</strong><span>'+analyticsEscape(label)+'</span></div>').join("");
}
function getFilteredYouTubeComments(){
 const query=($("youtubeCommentsSearch")?.value||"").trim().toLowerCase();
 const category=$("youtubeCommentsFilter")?.value||"";
 const reviewStatus=$("youtubeCommentsReviewFilter")?.value||"";
 const sort=$("youtubeCommentsSort")?.value||"newest";
 const visible=youtubeCommentsItems.filter(item=>
  (!category||item.classification===category)&&
  (!reviewStatus||(item.review_status||"pending")===reviewStatus)&&
  (!query||(item.text+" "+item.author+" "+(item.review_notes||"")).toLowerCase().includes(query))
 );
 visible.sort((a,b)=>{
  if(sort==="likes")return Number(b.likes||0)-Number(a.likes||0);
  if(sort==="spam")return Number(b.classification==="possible_spam")-Number(a.classification==="possible_spam")||Date.parse(b.published_at||"")-Date.parse(a.published_at||"");
  return Date.parse(b.published_at||"")-Date.parse(a.published_at||"");
 });
 return visible;
}
function renderYouTubeComments(){
 const visible=getFilteredYouTubeComments();
 $("youtubeCommentsList").innerHTML=visible.map((item,index)=>{
  const originalIndex=youtubeCommentsItems.indexOf(item);
  const reviewStatus=item.review_status||"pending";
  const statusOption=value=>'<option value="'+value+'"'+(reviewStatus===value?" selected":"")+'>'+({pending:"Pending",reviewed:"Reviewed",follow_up:"Follow-up",resolved:"Resolved"}[value])+'</option>';
  return '<div class="admin-row" data-comment-index="'+originalIndex+'"><strong>'+analyticsEscape(item.author)+' · '+analyticsEscape(item.classification.replace("_"," "))+'</strong><span>'+analyticsEscape(item.text)+'</span><span>'+Number(item.likes||0).toLocaleString()+' likes · '+analyticsEscape(item.published_at||"")+(item.video_id?' · <a href="https://www.youtube.com/watch?v='+encodeURIComponent(item.video_id)+'" target="_blank" rel="noopener noreferrer">Open video</a>':'')+'</span><label>Review status<select class="youtube-review-status">'+["pending","reviewed","follow_up","resolved"].map(statusOption).join("")+'</select></label><label>Internal review note<textarea class="youtube-review-notes" rows="2" maxlength="1000" placeholder="Optional review note">'+analyticsEscape(item.review_notes||'')+'</textarea></label><button class="secondary youtube-save-review" type="button">Save review</button><span class="muted youtube-review-state">'+analyticsEscape(item.review_status||'pending')+(item.review_updated_at?' · '+analyticsEscape(new Date(item.review_updated_at).toLocaleString()):'')+'</span><label>Reply draft (edit before copying)<textarea class="youtube-reply-draft" rows="2">'+analyticsEscape(item.suggested_reply)+'</textarea></label><button class="secondary youtube-copy-reply" type="button">Copy reply draft</button></div>';
 }).join("")||'<p class="muted">Is filter mein comments nahi mile.</p>';
}
function exportYouTubeCommentsCsv(){
 const rows=getFilteredYouTubeComments();
 if(!rows.length){const n=$("youtubeCommentsNotice");if(n)n.textContent="Export karne ke liye comments nahi hain.";return;}
 const columns=["author","classification","review_status","review_notes","review_updated_at","text","published_at","likes","video_id","suggested_reply"];
 const quote=value=>'"'+String(value??"").replace(/"/g,'""')+'"';
 const csv="\uFEFF"+[columns.join(","),...rows.map(item=>columns.map(key=>quote(item[key])).join(","))].join("\r\n");
 const url=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
 const link=document.createElement("a");link.href=url;link.download="sintu-youtube-comments.csv";document.body.appendChild(link);link.click();link.remove();URL.revokeObjectURL(url);
}
$("youtubeCommentsExport")?.addEventListener("click",exportYouTubeCommentsCsv);
$("youtubeCommentsSearch")?.addEventListener("input",renderYouTubeComments);
$("youtubeCommentsFilter")?.addEventListener("change",renderYouTubeComments);
$("youtubeCommentsReviewFilter")?.addEventListener("change",renderYouTubeComments);
$("youtubeCommentsSort")?.addEventListener("change",renderYouTubeComments);
$("youtubeCommentsList")?.addEventListener("click",async event=>{
 const row=event.target.closest(".admin-row");if(!row)return;
 const reviewButton=event.target.closest(".youtube-save-review");
 if(reviewButton){
  const item=youtubeCommentsItems[Number(row.dataset.commentIndex)];if(!item)return;
  reviewButton.disabled=true;
  try{
   const result=await request("/api/admin/youtube/comments/review",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
    comment_id:item.comment_id,video_id:item.video_id,review_status:row.querySelector(".youtube-review-status").value,
    notes:row.querySelector(".youtube-review-notes").value,author:item.author,text:item.text,
    published_at:item.published_at,likes:item.likes,classification:item.classification
   })});
   item.review_status=result.review_status;item.review_notes=result.notes;item.review_updated_at=result.updated_at;
   renderYouTubeCommentTotals();
   $("youtubeCommentsNotice").textContent="Review status saved in SINTU. YouTube comment par koi action nahi hua.";
   renderYouTubeComments();
  }catch(e){row.querySelector(".youtube-review-state").textContent=e.message;}
  finally{reviewButton.disabled=false;}
  return;
 }
 const button=event.target.closest(".youtube-copy-reply");if(!button)return;
 const draft=row.querySelector(".youtube-reply-draft")?.value||"";
 try{await navigator.clipboard.writeText(draft);button.textContent="Copied";}catch(e){button.textContent="Copy unavailable";}
});
$("youtubeSavedReviewsExport")?.addEventListener("click",()=>{
 const params=new URLSearchParams({sort:$("youtubeSavedReviewsSort")?.value||"newest"});
 const status=$("youtubeSavedReviewsFilter")?.value||"",category=$("youtubeSavedReviewsCategory")?.value||"",search=$("youtubeSavedReviewsSearch")?.value.trim()||"";
 if(status)params.set("review_status",status);
 if(category)params.set("classification",category);
 if(search)params.set("search",search);
 window.location.href="/api/admin/youtube/comments/reviews/export?"+params.toString();
});
$("youtubeSavedReviewsRefresh")?.addEventListener("click",()=>loadYouTubeSavedReviews(false));
$("youtubeSavedReviewsFilter")?.addEventListener("change",()=>loadYouTubeSavedReviews(false));
$("youtubeSavedReviewsCategory")?.addEventListener("change",()=>loadYouTubeSavedReviews(false));
$("youtubeSavedReviewsSort")?.addEventListener("change",()=>loadYouTubeSavedReviews(false));
$("youtubeSavedReviewsSearchButton")?.addEventListener("click",()=>loadYouTubeSavedReviews(false));
$("youtubeSavedReviewsSearch")?.addEventListener("keydown",event=>{if(event.key==="Enter"){event.preventDefault();loadYouTubeSavedReviews(false);}});
$("youtubeSavedReviewsMore")?.addEventListener("click",()=>loadYouTubeSavedReviews(true));
function updateYouTubeSavedReviewBulkControls(){
 const visible=youtubeSavedReviewsItems.map(item=>item.comment_id);
 const selectVisible=$("youtubeSavedReviewsSelectVisible");
 if(selectVisible){
  selectVisible.checked=visible.length>0&&visible.every(id=>youtubeSavedReviewSelectedIds.has(id));
  selectVisible.indeterminate=visible.some(id=>youtubeSavedReviewSelectedIds.has(id))&&!selectVisible.checked;
 }
 const count=$("youtubeSavedReviewsSelectedCount");
 if(count)count.textContent=youtubeSavedReviewSelectedIds.size+" selected";
 const apply=$("youtubeSavedReviewsBulkApply");
 if(apply)apply.disabled=youtubeSavedReviewSelectedIds.size===0;
 const assign=$("youtubeSavedReviewsBulkAssign");if(assign)assign.disabled=youtubeSavedReviewSelectedIds.size===0;
}
$("youtubeSavedReviewsList")?.addEventListener("change",event=>{
 const checkbox=event.target.closest(".youtube-saved-review-select");
 if(!checkbox)return;
 if(checkbox.checked){
  if(youtubeSavedReviewSelectedIds.size>=100){checkbox.checked=false;const notice=$("youtubeSavedReviewsNotice");if(notice)notice.textContent="Ek bulk action mein maximum 100 comments select kar sakte hain.";return;}
  youtubeSavedReviewSelectedIds.add(checkbox.dataset.commentId);
 }else youtubeSavedReviewSelectedIds.delete(checkbox.dataset.commentId);
 updateYouTubeSavedReviewBulkControls();
});
$("youtubeSavedReviewsSelectVisible")?.addEventListener("change",event=>{
 if(event.target.checked){
  const available=100-youtubeSavedReviewSelectedIds.size;
  const remaining=youtubeSavedReviewsItems.filter(item=>!youtubeSavedReviewSelectedIds.has(item.comment_id));
  remaining.slice(0,Math.max(0,available)).forEach(item=>youtubeSavedReviewSelectedIds.add(item.comment_id));
  if(remaining.length>available){event.target.checked=false;const notice=$("youtubeSavedReviewsNotice");if(notice)notice.textContent="Ek bulk action mein maximum 100 comments select ho sakte hain. Baaki items alag batch mein select karein.";}
 }else{
  youtubeSavedReviewsItems.forEach(item=>youtubeSavedReviewSelectedIds.delete(item.comment_id));
 }
 document.querySelectorAll(".youtube-saved-review-select").forEach(box=>{box.checked=youtubeSavedReviewSelectedIds.has(box.dataset.commentId);});
 updateYouTubeSavedReviewBulkControls();
});
$("youtubeSavedReviewsBulkAssign")?.addEventListener("click",async()=>{
 const ids=Array.from(youtubeSavedReviewSelectedIds);if(!ids.length)return;
 const owner=$("youtubeSavedReviewsBulkAssignee").value.trim();
 const due=$("youtubeSavedReviewsBulkFollowUp").value;
 if(!owner&&!due){$("youtubeSavedReviewsNotice").textContent="Owner ya follow-up date mein se kam se kam ek bharein.";return;}
 if(!window.confirm(ids.length+" saved comments ke liye assignment / follow-up save karein? Sirf SINTU records badlenge."))return;
 const button=$("youtubeSavedReviewsBulkAssign"),notice=$("youtubeSavedReviewsNotice");button.disabled=true;
 try{
  const result=await request("/api/admin/youtube/comments/reviews/assign",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({comment_ids:ids,assigned_to:owner,follow_up_at:due})});
  youtubeSavedReviewSelectedIds.clear();await loadYouTubeSavedReviews(false);
  notice.textContent=result.updated+" comments assigned; follow-up details saved internally.";
 }catch(e){notice.textContent=e.message;}
 finally{button.disabled=youtubeSavedReviewSelectedIds.size===0;}
});
$("youtubeSavedReviewsBulkApply")?.addEventListener("click",async()=>{
 const ids=Array.from(youtubeSavedReviewSelectedIds);
 const status=$("youtubeSavedReviewsBulkStatus")?.value||"reviewed";
 if(!ids.length)return;
 const statusLabel={pending:"Pending",reviewed:"Reviewed",follow_up:"Follow-up",resolved:"Resolved"}[status];
 if(!window.confirm(ids.length+" saved comments ko "+statusLabel+" mark karein? Yeh sirf SINTU ke internal records update karega; YouTube par koi action nahi hoga."))return;
 const button=$("youtubeSavedReviewsBulkApply"),notice=$("youtubeSavedReviewsNotice");
 button.disabled=true;notice.textContent="Bulk review save ho raha hai…";
 try{
  const result=await request("/api/admin/youtube/comments/reviews/bulk",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({comment_ids:ids,review_status:status})});
  youtubeSavedReviewSelectedIds.clear();
  await loadYouTubeSavedReviews(false);
  notice.textContent=result.updated+" saved reviews updated to "+statusLabel+". YouTube par koi action nahi hua.";
 }catch(e){notice.textContent=e.message;}
 finally{button.disabled=youtubeSavedReviewSelectedIds.size===0;}
});
$("youtubeSavedReviewsList")?.addEventListener("click",async event=>{
 const row=event.target.closest(".admin-row");
 const historyButton=event.target.closest(".youtube-saved-review-history");
 if(historyButton){
  const item=youtubeSavedReviewsItems[Number(row?.dataset.savedReviewIndex)];
  const historyBox=row.querySelector(".youtube-saved-review-history-list");
  if(!item||!historyBox)return;
  historyButton.disabled=true;historyBox.textContent="History load ho rahi hai…";
  try{
   const data=await request("/api/admin/youtube/comments/reviews/"+encodeURIComponent(item.comment_id)+"/history");
   historyBox.innerHTML=(data.items||[]).map(entry=>'<div>'+analyticsEscape(({created:"Created",bulk_updated:"Bulk status update",assignment_updated:"Assignment update"}[entry.event_type]||"Updated"))+' · '+analyticsEscape(entry.previous_status||"—")+' → '+analyticsEscape(entry.new_status)+' · Owner: '+analyticsEscape(entry.previous_assigned_to||"—")+' → '+analyticsEscape(entry.new_assigned_to||"—")+' · Follow-up: '+analyticsEscape(entry.new_follow_up_at||"—")+' · Note changed: '+(entry.note_changed?"Yes":"No")+' · '+analyticsEscape(entry.changed_at)+'</div>').join("")||"No history available.";
  }catch(e){historyBox.textContent=e.message;}
  finally{historyButton.disabled=false;}
  return;
 }
 const button=event.target.closest(".youtube-saved-review-save");if(!button)return;
 const item=youtubeSavedReviewsItems[Number(row?.dataset.savedReviewIndex)];
 if(!item)return;
 button.disabled=true;
 try{
  const result=await request("/api/admin/youtube/comments/review",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
   comment_id:item.comment_id,video_id:item.video_id,review_status:row.querySelector(".youtube-saved-review-status").value,
   notes:row.querySelector(".youtube-saved-review-notes").value,assigned_to:row.querySelector(".youtube-saved-review-assignee").value,follow_up_at:row.querySelector(".youtube-saved-review-followup").value,author:item.author,text:item.text,
   published_at:item.published_at,likes:item.likes,classification:item.classification
  })});
  item.review_status=result.review_status;item.notes=result.notes;item.assigned_to=result.assigned_to;item.follow_up_at=result.follow_up_at;item.updated_at=result.updated_at;
  await loadYouTubeSavedReviews(false);
  notice.textContent="Saved comment review updated in SINTU. YouTube par koi action nahi hua.";
 }catch(e){notice.textContent=e.message;}
 finally{button.disabled=false;}
});
async function loadYouTubeFollowUpDueInbox(){
 const box=$("youtubeSavedReviewsDueInbox");if(!box)return;
 box.textContent="Due follow-ups load ho rahe hain…";
 try{
  const data=await request("/api/admin/youtube/comments/reviews/follow-ups/due?limit=50");
  const items=data.items||[];
  box.innerHTML='<strong>Action required · '+items.length+'</strong>'+items.map(item=>'<div class="admin-row"><strong>'+analyticsEscape(item.due_state==="overdue"?"OVERDUE":"DUE TODAY")+' · '+analyticsEscape(item.author||"Unknown author")+'</strong><span>'+analyticsEscape(item.text||"Comment text not stored")+'</span><span>Due: '+analyticsEscape(item.follow_up_at)+' · Owner: '+analyticsEscape(item.assigned_to||"Unassigned")+' · '+analyticsEscape(item.review_status)+'</span><button class="secondary youtube-followup-open" data-owner="'+analyticsEscape(item.assigned_to||"")+'" type="button">Open in saved queue</button></div>').join("")||'<p class="muted">Abhi koi overdue ya aaj due follow-up nahi hai.</p>';
 }catch(e){box.textContent=e.message;}
}
$("youtubeSavedReviewsDueInbox")?.addEventListener("click",event=>{
 const button=event.target.closest(".youtube-followup-open");if(!button)return;
 const due=$("youtubeSavedReviewsDueFilter");if(due)due.value=button.closest(".admin-row")?.querySelector("strong")?.textContent.includes("OVERDUE")?"overdue":"today";
 const owner=$("youtubeSavedReviewsOwnerFilter");if(owner)owner.value=button.dataset.owner||"";
 loadYouTubeSavedReviews(false);
});
async function loadYouTubeFollowUpSummary(){
 const box=$("youtubeSavedReviewsWorkload");if(!box)return;
 box.textContent="Workload summary load ho raha hai…";
 try{
  const data=await request("/api/admin/youtube/comments/reviews/follow-ups/summary");
  await loadYouTubeFollowUpDueInbox();
  const totals=data.totals||{};
  const owners=(data.owners||[]).map(row=>'<div class="admin-row"><strong>'+analyticsEscape(row.owner)+'</strong><span>'+Number(row.total||0)+' total · '+Number(row.open||0)+' open · '+Number(row.resolved||0)+' resolved · '+Number(row.overdue||0)+' overdue · '+Number(row.due_today||0)+' due today</span><span>Resolution rate: '+Number(row.resolution_rate||0)+'% · Follow-up coverage: '+Number(row.follow_up_coverage||0)+'%</span></div>').join("");
  box.innerHTML='<strong>Follow-up workload</strong><div>'+Number(totals.total||0)+' total · '+Number(totals.open||0)+' open · '+Number(totals.overdue||0)+' overdue · '+Number(totals.due_today||0)+' due today · '+Number(totals.upcoming||0)+' upcoming · '+Number(totals.unscheduled||0)+' unscheduled · '+Number(totals.resolved||0)+' resolved</div><div>Overall resolution rate: '+Number(totals.resolution_rate||0)+'%</div><strong>Team performance (internal queue)</strong>'+ (owners||'<div>No assigned reviews yet.</div>');
 }catch(e){box.textContent=e.message;}
}
$("youtubeSavedReviewsSummaryRefresh")?.addEventListener("click",loadYouTubeFollowUpSummary);
$("youtubeSavedReviewsWorkloadExport")?.addEventListener("click",()=>{
 const params=new URLSearchParams();
 window.location.href="/api/admin/youtube/comments/reviews/follow-ups/export"+(params.toString()?"?"+params.toString():"");
});
$("youtubeSavedReviewsOwnerFilter")?.addEventListener("change",()=>loadYouTubeSavedReviews(false));
$("youtubeSavedReviewsDueFilter")?.addEventListener("change",()=>loadYouTubeSavedReviews(false));
$("youtubeCommentsRefresh")?.addEventListener("click",async()=>{await loadYouTubeComments(false);await loadYouTubeSavedReviews(false);});
$("youtubeCommentsMore")?.addEventListener("click",()=>loadYouTubeComments(true));
async function loadYouTubeRetention(){
 const panel=$("youtubeRetentionPanel");if(!panel)return;
 const notice=$("youtubeRetentionNotice"),button=$("youtubeRetentionLoad");
 const videoId=$("youtubeRetentionVideoId").value.trim();
 if(!/^[A-Za-z0-9_-]{11,20}$/.test(videoId)){notice.textContent="Valid YouTube video ID daalein.";return;}
 button.disabled=true;notice.textContent="Audience retention load ho rahi hai…";
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const data=await request("/api/admin/youtube/retention?video_id="+encodeURIComponent(videoId));
  const points=data.points||[];
  const first=points[0]||{},last=points[points.length-1]||{};
  $("youtubeRetentionSummary").innerHTML=[["Segments",points.length],["Start watch ratio",(Number(first.audience_watch_ratio||0)*100).toFixed(1)+"%"],["Final watch ratio",(Number(last.audience_watch_ratio||0)*100).toFixed(1)+"%"]]
   .map(([label,value])=>'<div class="integration-card"><strong>'+analyticsEscape(value)+'</strong><span>'+analyticsEscape(label)+'</span></div>').join("");
  $("youtubeRetentionPoints").innerHTML=points.map(p=>{
   const pct=Math.max(0,Math.min(100,Number(p.audience_watch_ratio||0)*100));
   return '<div class="admin-row"><strong>'+(Number(p.elapsed_ratio)*100).toFixed(0)+'% video elapsed</strong><span>Watch ratio '+(Number(p.audience_watch_ratio)*100).toFixed(1)+'% · relative '+(Number(p.relative_retention_performance)*100).toFixed(0)+'% · stopped '+Number(p.stopped_watching||0).toLocaleString()+'</span><div style="height:7px;background:#263246;border-radius:8px;overflow:hidden;margin-top:6px"><div style="height:7px;width:'+pct+'%;background:#54b8ff"></div></div></div>';
  }).join("")||'<p class="muted">Retention data abhi available nahi.</p>';
  notice.textContent=data.note+' · <a href="'+analyticsEscape(data.video_url)+'" target="_blank" rel="noopener noreferrer">Open video</a>';
 }catch(e){notice.textContent=e.message;}
 finally{button.disabled=false;}
}
$("youtubeRetentionLoad")?.addEventListener("click",loadYouTubeRetention);
async function loadAnalyticsOverview(){
 const panel=$("analyticsOverviewPanel");if(!panel)return;
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const data=await request("/api/admin/publishing/history?limit=250");
  const items=data.items||[];
  const published=items.filter(x=>["Published","PUBLISH_COMPLETE"].includes(x.status)).length;
  const processing=items.filter(x=>["PROCESSING_UPLOAD","PROCESSING","PUBLISHING"].includes(x.status)).length;
  const failed=items.filter(x=>["FAILED","PUBLISH_FAILED","ERROR"].includes(x.status)).length;
  const cards=[["Recorded events",items.length],["Published",published],["Processing",processing],["Failed",failed]];
  $("analyticsTotals").innerHTML=cards.map(([name,value])=>'<div class="integration-card"><strong>'+adminEscape(name)+'</strong><span>'+value+'</span></div>').join("");
  const platforms={};items.forEach(x=>{platforms[x.platform]=(platforms[x.platform]||0)+1;});
  $("analyticsPlatforms").innerHTML=Object.entries(platforms).map(([name,count])=>'<div class="admin-row"><strong>'+adminEscape(name)+'</strong><span>'+count+' recorded events</span></div>').join("")||"No publishing events recorded yet.";
  $("analyticsNotice").textContent="Latest 250 recorded events. Views, impressions, CTR, watch time, subscribers and revenue are not yet available from platform analytics APIs.";
 }catch(error){$("analyticsNotice").textContent=error.message;}
}
$("analyticsRefresh")?.addEventListener("click",loadAnalyticsOverview);

async function loadSchedulerQueue(){
 const panel=$("schedulerQueuePanel");if(!panel)return;
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const data=await request("/api/admin/scheduler/queue?hours=24"),s=data.summary||{};
  $("schedulerQueueTotals").innerHTML=[["Awaiting approval",s.awaiting_approval||0],["Due — manual action",s.due_for_manual_action||0],["Next 24 hours",s.approved_next_window||0],["Later",s.approved_later||0]]
   .map(([label,value])=>'<div class="integration-card"><strong>'+calendarEscape(value)+'</strong><span>'+calendarEscape(label)+'</span></div>').join("");
  $("schedulerQueueItems").innerHTML=data.items.length?data.items.map(item=>{
   const when=new Date(item.scheduled_at_utc||item.scheduled_at).toLocaleString();
   const labels={awaiting_approval:"Approval needed",overdue_awaiting_manual_publish:"Due — publish manually",approved_upcoming:"Upcoming in 24 hours",scheduled_later:"Approved — later",not_approved:"Not approved",invalid_schedule:"Invalid schedule"};
   return '<article class="calendar-item"><div><strong>'+calendarEscape(item.title)+'</strong><span>'+calendarEscape(item.platform)+' · '+calendarEscape(labels[item.queue_state]||item.queue_state)+'</span><small>'+calendarEscape(when)+'</small></div></article>';
  }).join(""):'<p class="muted">Queue mein koi pending item nahi hai.</p>';
  $("schedulerQueueNotice").textContent=data.notice;
 }catch(error){$("schedulerQueueNotice").textContent=error.message;}
}
$("schedulerQueueRefresh")?.addEventListener("click",loadSchedulerQueue);

async function loadPublishingHistory(){
 const panel=$("publishingHistoryPanel");if(!panel)return;
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const params=new URLSearchParams(),platform=$("publishingPlatformFilter")?.value||"",status=$("publishingStatusFilter")?.value||"";
  if(platform)params.set("platform",platform);if(status)params.set("status",status);
  const data=await request("/api/admin/publishing/history?"+params.toString()),totals=data.totals||{};
  $("publishingTotals").innerHTML=[["Events",totals.events||0],["Published",totals.published||0],["Processing",totals.processing||0],["Failed",totals.failed||0]]
   .map(([label,value])=>'<div class="integration-card"><strong>'+calendarEscape(value)+'</strong><span>'+calendarEscape(label)+'</span></div>').join("");
  $("publishingHistoryItems").innerHTML=data.items.length?data.items.map(item=>{
   const when=new Date(item.created_at).toLocaleString(),link=item.post_url?'<a href="'+calendarEscape(item.post_url)+'" target="_blank" rel="noopener noreferrer">Open post</a>':"";
   return '<article class="calendar-item"><div><strong>'+calendarEscape(item.title||("Calendar item #"+item.calendar_id))+'</strong><span>'+calendarEscape(item.platform.replace("_"," "))+' · '+calendarEscape(item.status)+'</span><small>'+calendarEscape(when)+'</small><p>'+calendarEscape(item.detail||"")+'</p>'+link+'</div></article>';
  }).join(""):'<p class="muted">Abhi publishing history record nahi hai.</p>';
  $("publishingHistoryNotice").textContent=data.note;
 }catch(error){$("publishingHistoryNotice").textContent=error.message;}
}
$("publishingHistoryRefresh")?.addEventListener("click",loadPublishingHistory);
$("publishingPlatformFilter")?.addEventListener("change",loadPublishingHistory);
$("publishingStatusFilter")?.addEventListener("change",loadPublishingHistory);

async function loadCalendar() {
 try {
  const [data, session, yt, meta, tt] = await Promise.all([
   request("/api/calendar"), request("/api/auth/session"), request("/api/admin/youtube/status").catch(()=>({connected:false})), request("/api/admin/meta/status").catch(()=>({connected:false,instagram:null})), request("/api/admin/tiktok/status").catch(()=>({connected:false}))
  ]);
  const canPublish = session.authenticated && session.role === "admin" && yt.connected;
  $("calendarItems").innerHTML = data.items.length ? data.items.map(item => {
   const when = new Date(item.scheduled_at).toLocaleString();
   const actions = item.status === "Needs approval"
    ? '<button class="secondary" data-calendar-approve="'+item.id+'">Approve</button> <button class="secondary" data-calendar-cancel="'+item.id+'">Cancel</button>'
    : (item.status === "Approved" ? '<button class="secondary" data-calendar-cancel="'+item.id+'">Cancel</button>' +
       (canPublish && ["youtube","youtube_shorts"].includes(item.platform) ? ' <button data-youtube-publish="'+item.id+'">Upload rendered MP4</button>' : '') +
       (session.authenticated && session.role==="admin" && meta.connected && item.platform==="facebook" ? ' <button data-meta-facebook="'+item.id+'">Publish Facebook video</button>' : '') +
       (session.authenticated && session.role==="admin" && meta.connected && !!meta.instagram && item.platform==="instagram" ? ' <button data-meta-instagram="'+item.id+'">Publish Instagram Reel</button>' : '') +
       (session.authenticated && session.role==="admin" && tt.connected && item.platform==="tiktok" ? ' <button data-tiktok-publish="'+item.id+'">Publish TikTok</button>' : '') +
       (session.authenticated && session.role==="admin" && tt.connected && item.platform==="tiktok" ? ' <button class="secondary" data-tiktok-status="'+item.id+'">Check TikTok status</button>' : '') : "");
   return '<article class="calendar-item"><div><strong>'+calendarEscape(item.title)+'</strong><span>'+calendarEscape(item.platform.replace("_"," "))+' · '+calendarEscape(item.status)+'</span><small>'+calendarEscape(when)+'</small><p>'+calendarEscape(item.prompt)+'</p>'+actions+'</div></article>';
  }).join("") : '<p class="muted">Calendar abhi khaali hai. Pehla content schedule karein.</p>';
  $("calendarNotice").textContent = data.notice;
 } catch(error) { $("calendarNotice").textContent = error.message; }
}
$("calendarForm")?.addEventListener("submit", async event => {
 event.preventDefault();
 const button = event.submitter; button.disabled = true;
 try {
  const localDate = new Date($("calendarDate").value);
  if (!Number.isFinite(localDate.getTime())) throw new Error("Valid date and time choose karein.");
  const result = await request("/api/calendar", {method:"POST",body:JSON.stringify({
   title:$("calendarTitle").value.trim(), platform:$("calendarPlatform").value,
   prompt:$("calendarPrompt").value.trim(), scheduled_at:localDate.toISOString()
  })});
  $("calendarNotice").textContent = "Calendar item #"+result.id+" save ho gaya. Approval required.";
  $("calendarForm").reset(); await loadCalendar();
 } catch(error) { $("calendarNotice").textContent = error.message; }
 finally { button.disabled = false; }
});
$("calendarItems")?.addEventListener("click", async event => {
 const approve = event.target.closest("[data-calendar-approve]");
 const cancel = event.target.closest("[data-calendar-cancel]");
 const publish = event.target.closest("[data-youtube-publish]");
 const metaFacebook=event.target.closest("[data-meta-facebook]");
 const metaInstagram=event.target.closest("[data-meta-instagram]");
 const tiktokPublish=event.target.closest("[data-tiktok-publish]");
 const tiktokStatus=event.target.closest("[data-tiktok-status]");
 if(tiktokPublish){
  const id=Number(tiktokPublish.dataset.tiktokPublish);
  const videoId=window.prompt("Rendered MP4 Video ID (32-character ID):");if(!videoId)return;
  if(!/^[a-f0-9]{32}$/i.test(videoId)){$("calendarNotice").textContent="Video ID format invalid.";return;}
  let creator;
  try{creator=await request("/api/admin/tiktok/creator");}catch(e){$("calendarNotice").textContent=e.message;return;}
  const info=creator.creator||{};
  const options=info.privacy_level_options||[];
  if(!options.length){$("calendarNotice").textContent="TikTok privacy options unavailable.";return;}
  const privacy=window.prompt("TikTok privacy options: "+options.join(", "),options.includes("SELF_ONLY")?"SELF_ONLY":options[0]);
  if(!options.includes(privacy)){$("calendarNotice").textContent="Choose one of the available privacy options.";return;}
  const title=window.prompt("TikTok caption (max 2200 characters):","")||"";
  if(title.length>2200){$("calendarNotice").textContent="Caption is too long.";return;}
  const aigc=window.confirm("Kya yeh video AI-generated hai? OK = AI-generated label, Cancel = not AI-generated.");
  if(!window.confirm("TikTok account @"+(info.creator_username||"creator")+" par video "+privacy+" visibility ke saath bhejna hai?"))return;
  const params=new URLSearchParams({video_id:videoId.toLowerCase(),title,privacy_level:privacy,is_aigc:String(aigc)});
  tiktokPublish.disabled=true;
  try{const result=await request("/api/admin/tiktok/publish/"+id+"?"+params.toString(),{method:"POST"});
   $("calendarNotice").textContent="TikTok transfer complete; processing pending. Publish ID: "+result.publish_id+" · Status button se result check karein.";
   await loadCalendar();
  }catch(e){$("calendarNotice").textContent=e.message;tiktokPublish.disabled=false;}return;
 }
 if(tiktokStatus){
  const id=Number(tiktokStatus.dataset.tiktokStatus);tiktokStatus.disabled=true;
  try{const result=await request("/api/admin/tiktok/status/"+id,{method:"POST"});
   $("calendarNotice").textContent="TikTok status: "+result.status+(result.detail?" · "+result.detail:"");await loadCalendar();await loadPublishingHistory();}
  catch(e){$("calendarNotice").textContent=e.message;tiktokStatus.disabled=false;}return;
 }
 if(metaFacebook||metaInstagram){
  const id=Number((metaFacebook||metaInstagram).dataset[metaFacebook?"metaFacebook":"metaInstagram"]);
  const videoId=window.prompt("Rendered MP4 Video ID (32-character ID):");if(!videoId)return;
  if(!/^[a-f0-9]{32}$/i.test(videoId)){$("calendarNotice").textContent="Video ID format invalid.";return;}
  let url,params;
  if(metaFacebook){
   const title=window.prompt("Facebook video title:");if(!title)return;
   const description=window.prompt("Facebook description (optional):")||"";
   url="/api/admin/meta/facebook/publish/"+id;params=new URLSearchParams({video_id:videoId.toLowerCase(),title,description});
   if(!window.confirm("Approved MP4 connected Facebook Page par publish karein?"))return;
  }else{
   const videoUrl=window.prompt("Public HTTPS MP4 URL (Meta ko video fetch karna hoga):");if(!videoUrl)return;
   const caption=window.prompt("Instagram Reel caption (optional):")||"";
   url="/api/admin/meta/instagram/publish/"+id;params=new URLSearchParams({video_url:videoUrl,caption});
   if(!window.confirm("Public video URL connected Instagram account par Reel ke roop mein publish karein?"))return;
  }
  const b=metaFacebook||metaInstagram;b.disabled=true;
  try{const result=await request(url+"?"+params.toString(),{method:"POST"});
   $("calendarNotice").textContent=(metaFacebook?"Facebook":"Instagram")+" publish successful. "+(result.url||result.message||"");await loadCalendar();await loadPublishingHistory();}
  catch(e){$("calendarNotice").textContent=e.message;b.disabled=false;}return;
 }
 if (publish) {
  const calendarId = Number(publish.dataset.youtubePublish);
  const videoId = window.prompt("Rendered MP4 Video ID (32-character ID from SINTU render result):");
  if (!videoId) return;
  if (!/^[a-f0-9]{32}$/i.test(videoId)) { $("calendarNotice").textContent="Video ID format invalid."; return; }
  const title = window.prompt("YouTube video title (100 characters max):");
  if (!title || title.length > 100) { $("calendarNotice").textContent="Valid YouTube title required."; return; }
  const privacy = window.prompt("Privacy: private, unlisted, or public", "private");
  if (!["private","unlisted","public"].includes(privacy)) { $("calendarNotice").textContent="Privacy value invalid."; return; }
  if (privacy !== "private" && !window.confirm("Video "+privacy+" hoga. Kya aap confirm karte hain?")) return;
  const params = new URLSearchParams({video_id:videoId.toLowerCase(),title,privacy_status:privacy});
  publish.disabled=true;
  try {
   const result=await request("/api/admin/youtube/publish/"+calendarId+"?"+params.toString(),{method:"POST"});
   $("calendarNotice").textContent="YouTube par upload ho gaya: "+result.url;
   await loadCalendar();
  } catch(error) { $("calendarNotice").textContent=error.message; publish.disabled=false; }
  return;
 }
 if (!approve && !cancel) return;
 const id = Number((approve || cancel).dataset[approve ? "calendarApprove" : "calendarCancel"]);
 const action = approve ? "approve" : "cancel";
 try {
  const result = await request("/api/calendar/"+id+"/"+action,{method:"POST"});
  $("calendarNotice").textContent = "Calendar #"+id+": "+result.status;
  await loadCalendar();
 } catch(error) { $("calendarNotice").textContent = error.message; }
});
$("calendarRefresh")?.addEventListener("click", loadCalendar);
loadCalendar();
loadPublishingHistory();
loadSchedulerQueue();
loadAnalyticsOverview();
loadYouTubeAnalytics();
loadYouTubeReach();
function downloadPackage(format) {
  if (!latestTaskId) return;
  window.location.href = "/api/export/" + latestTaskId + "?format=" + format;
}
$("download").addEventListener("click", () => downloadPackage("txt"));
$("downloadMd").addEventListener("click", () => downloadPackage("md"));
$("downloadJson").addEventListener("click", () => downloadPackage("json"));
$("prompt").addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) generate();
});
document.querySelectorAll("[data-workflow]").forEach(button => button.addEventListener("click", () => {
  $("workflow").value = button.dataset.workflow;
  loadTeam();
  $("prompt").focus();
  document.querySelector("#create").scrollIntoView({behavior:"smooth"});
}));
$("tasks").addEventListener("click", async event => {
  const retryButton = event.target.closest("[data-retry]");
  if (retryButton) {
    const id = Number(retryButton.dataset.retry);
    retryButton.disabled = true;
    retryButton.textContent = "Retrying…";
    try {
      const result = await request("/api/tasks/" + id + "/retry", {method:"POST"});
      $("notice").textContent = "Task #" + id + " completed successfully.";
      $("result").textContent = result.output || "";
      $("resultWrap").hidden = !result.output;
      latestTaskId = id;
    } catch (error) {
      $("notice").textContent = error.message;
    } finally {
      await refresh();
    }
    return;
  }
  const button = event.target.closest("[data-id]");
  if (!button) return;
  latestTaskId = Number(button.dataset.id);
  try {
    const task = await request("/api/tasks/" + latestTaskId);
    $("workflow").value = task.workflow in Object.fromEntries([...$("workflow").options].map(o=>[o.value,true])) ? task.workflow : "content";
    $("prompt").value = task.prompt;
    $("result").textContent = task.output || "";
    $("resultWrap").hidden = !task.output;
    $("notice").textContent = "Task #" + task.id + " loaded.";
    $("create").scrollIntoView({behavior:"smooth"});
  } catch (error) { $("notice").textContent = error.message; }
});
refresh();

async function checkRenderer() {
  try {
    const info = await request("/api/render/capabilities");
    $("renderNotice").textContent = info.available
      ? "Ready: " + info.supported_output + " · AI clip assembly with original clip audio, optional narration/music, timed captions and cut/fade transitions; storyboard mode also supports scene images and slow zoom."
      : "Server par FFmpeg available nahi hai. Deployment par FFmpeg install hone ke baad MP4 rendering enable hogi.";
    $("renderButton").disabled = !info.available;
  } catch (error) {
    $("renderNotice").textContent = "Renderer status unavailable.";
    $("renderButton").disabled = true;
  }
}
$("renderButton").addEventListener("click", async () => {
  const title = $("renderTitle").value.trim();
  const rawSceneLines = $("renderScenes").value.replace(/\r/g,"").split("\n").map(x => x.trim());
  const rawTimelineLines = $("renderTimeline").value.split("\n").map(x => x.trim()).filter(Boolean);
  const rows = timelineRows();
  const scenes = rawSceneLines.filter(Boolean);
  const subtitles = subtitleLines();
  const seconds = Number($("sceneSeconds").value || 4);
  if (!title || !scenes.length) {
    $("renderNotice").textContent = "Title aur kam se kam ek scene likhein.";
    return;
  }
  if (rawTimelineLines.length && rows.length !== rawTimelineLines.length) {
    $("renderNotice").textContent = "Timeline mein invalid ya unsupported item hai. Har image/video row ko sahi format mein dobara add karein.";
    return;
  }
  if (rows.length && (rawSceneLines.length !== rows.length || rawSceneLines.some(line => !line))) {
    $("renderNotice").textContent = "Timeline ke har item ke liye alag, non-empty scene description zaroori hai. Blank lines bhi count hoti hain.";
    return;
  }
  if (rows.length && subtitles.length && subtitles.length !== rows.length) {
    $("renderNotice").textContent = "Subtitles ki lines timeline items ke barabar honi chahiye, ya subtitles field khaali rakhein.";
    return;
  }
  $("renderButton").disabled = true;
  $("renderNotice").textContent = "MP4 render ho raha hai…";
  $("renderResult").hidden = true;
  try {
    const result = await request("/api/render", {
      method: "POST",
      body: JSON.stringify({
        title, scenes, seconds_per_scene: seconds,
        timeline_items: structuredTimelineItems(rows),
        image_ids: rows.length ? [] : $("renderImageIds").value.split(",").map(x => x.trim()).filter(Boolean),
        video_ids: rows.length ? [] : $("renderVideoIds").value.split(",").map(x => x.trim()).filter(Boolean),
        audio_id: $("renderAudioId").value.trim() || null,
        music_id: $("renderMusicId").value.trim() || null,
        music_volume: Number($("musicVolume").value || 0.18),
        resolution: $("renderResolution").value,
        fps: Number($("renderFps").value),
        quality: $("renderQuality").value,
        transition: $("renderTransition").value,
        motion: $("renderTimeline").value.trim() || $("renderVideoIds").value.trim() ? "none" : $("renderMotion").value,
        subtitles,
        sound_effects_enabled: $("renderSoundEffects").checked,
        sound_effects_volume: Number($("renderSfxVolume").value)
      })
    });
    $("renderVideo").src = result.url;
    $("renderDownload").href = result.url;
    $("renderNotice").textContent = result.resolution + " · " + (result.fps || 30) + " FPS · " + (result.quality || "high") + " quality · " + result.duration_seconds + " sec · " + result.format + " · Audio: " + result.audio + " · Subtitles: " + (result.subtitles_burned_in ? "burned in" : "off") + " · SFX: " + (result.sound_effects ? result.sound_effect_cue_count + " cues" : "off") + " · Transition: " + result.transition + " · Motion: " + (result.motion || "none");
    $("renderResult").hidden = false;
  } catch (error) {
    $("renderNotice").textContent = error.message;
  } finally {
    $("renderButton").disabled = false;
  }
});

$("musicUploadButton").addEventListener("click", async () => {
  const file = $("musicFile").files[0];
  if (!file) { $("musicNotice").textContent = "Pehle music file select karein."; return; }
  if (file.size > 15 * 1024 * 1024) { $("musicNotice").textContent = "Music file 15 MB se chhoti honi chahiye."; return; }
  if (!$("mediaToken").value.trim()) { $("musicNotice").textContent = "Media access token enter karein."; return; }
  $("musicUploadButton").disabled = true;
  $("musicNotice").textContent = "Music upload aur validation ho rahi hai…";
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    const result = await request("/api/music/upload", {
      method: "POST",
      headers: {"X-Media-Token": $("mediaToken").value},
      body: JSON.stringify({filename: file.name, data_base64: btoa(binary)})
    });
    $("renderMusicId").value = result.music_id;
    $("musicNotice").textContent = result.format + " · " + Math.ceil(result.size_bytes / 1024) + " KB · Music ID saved. " + result.notice;
  } catch (error) { $("musicNotice").textContent = error.message; }
  finally { $("musicUploadButton").disabled = false; }
});
checkRenderer();



async function checkAIMusicService() {
  try {
    const info = await request("/api/music/capabilities");
    window.SINTU_MUSIC_PAID_SELECTED=!!info.paid_selected;
    $("aiMusicStatus").textContent = info.local_available
      ? "Ready: free local procedural soundtrack · WAV · no API key or media token."
      : info.paid_available ? "Ready: optional Stability AI · paid generation." : "Free local soundtrack unavailable; optional paid provider remains locked until revenue and approval.";
    $("aiMusicButton").disabled = !info.available;
  } catch (error) {
    $("aiMusicStatus").textContent = "AI music provider status unavailable.";
    $("aiMusicButton").disabled = true;
  }
}
$("aiMusicButton").addEventListener("click", async () => {
  const prompt = $("aiMusicPrompt").value.trim();
  const duration_seconds = Number($("aiMusicDuration").value || 30);
  if (!prompt) { $("aiMusicNotice").textContent = "Music prompt likhein."; return; }
  if (duration_seconds < 5 || duration_seconds > 360) {
    $("aiMusicNotice").textContent = "Duration 5 se 360 seconds honi chahiye."; return;
  }
  if (window.SINTU_MUSIC_PAID_SELECTED && !$("mediaToken").value.trim()) {
    $("aiMusicNotice").textContent = "Optional paid provider ke liye media access token enter karein."; return;
  }
  $("aiMusicButton").disabled = true;
  $("aiMusicNotice").textContent = "Stable Audio music generate kar raha hai. Ismein kuch minute lag sakte hain…";
  $("aiMusicResult").hidden = true;
  try {
    const result = await request("/api/music/generate", {
      method: "POST",
      headers: window.SINTU_MUSIC_PAID_SELECTED ? {"X-Media-Token": $("mediaToken").value} : {},
      body: JSON.stringify({prompt, duration_seconds})
    });
    $("renderMusicId").value = result.music_id;
    $("aiMusicPreview").src = result.url;
    $("aiMusicDownload").href = result.url;
    $("aiMusicAssetId").textContent = "Music ID: " + result.music_id + " · MP4 renderer ke liye automatically selected.";
    $("aiMusicNotice").textContent = result.provider + " · " + result.model + " · " + result.duration_seconds + " sec · " + Math.ceil(result.size_bytes / 1024) + " KB. " + result.notice;
    $("aiMusicResult").hidden = false;
  } catch (error) {
    $("aiMusicNotice").textContent = error.message;
  } finally {
    $("aiMusicButton").disabled = false;
  }
});
checkAIMusicService();

async function checkVoiceService() {
  try {
    const info = await request("/api/voice/capabilities");
    window.SINTU_VOICE_LOCAL_AVAILABLE=!!info.local_available;
    const localVoices = info.local_voices || {};
    for (const speaker of ["male", "female"]) {
      const option = $("voiceChoice").querySelector('option[value="' + speaker + '"]');
      if (option) option.disabled = !localVoices[speaker]?.available;
    }
    if (info.local_available) {
      const male = localVoices.male?.available ? "पुरुष Pratham" : "पुरुष neural voice अनुपलब्ध";
      const female = localVoices.female?.available ? "महिला Priyamvada" : "महिला neural voice अनुपलब्ध";
      const engine = info.local_engine || "Local TTS";
      $("voiceNotice").textContent = "स्थानीय आवाज़: " + engine + " · " + male + " · " + female + ". eSpeak NG केवल synthetic fallback है.";
    } else {
      $("voiceNotice").textContent = info.available
        ? "Ready: optional paid voice provider. Male/Female Piper models are not installed locally."
        : "Free voice needs Piper executable + Hindi voice models. Paid provider remains locked until revenue and approval.";
    }
    $("voiceButton").disabled = !info.available;
  } catch (error) {
    $("voiceNotice").textContent = "Voice service status unavailable.";
    $("voiceButton").disabled = true;
  }
}
$("voiceButton").addEventListener("click", async () => {
  const text = $("voiceText").value.trim();
  if (!text) { $("voiceNotice").textContent = "Pehle narration script likhein."; return; }
  $("voiceButton").disabled = true;
  $("voiceNotice").textContent = "AI voice generate ho rahi hai…";
  $("voiceResult").hidden = true;
  try {
    const result = await request("/api/voice", {
      method: "POST", headers: window.SINTU_VOICE_LOCAL_AVAILABLE ? {} : {"X-Media-Token": $("mediaToken").value}, body: JSON.stringify({text, voice: $("voiceChoice").value})
    });
    $("voiceAudio").src = result.url;
    $("voiceAssetId").textContent = "Audio ID: " + result.audio_id + " · Is ID ko final MP4 panel mein paste karein.";
    $("voiceDownload").href = result.url;
    $("voiceNotice").textContent = result.format + " · " + result.voice + " · " + Math.ceil(result.size_bytes / 1024) + " KB";
    $("voiceResult").hidden = false;
  } catch (error) { $("voiceNotice").textContent = error.message; }
  finally { $("voiceButton").disabled = false; }
});
$("subtitleButton").addEventListener("click", async () => {
  const scenes = $("subtitleScenes").value.split("\n").map(x => x.trim()).filter(Boolean);
  if (!scenes.length) { $("subtitleNotice").textContent = "Subtitle lines add karein."; return; }
  $("subtitleButton").disabled = true;
  $("subtitleNotice").textContent = "SRT subtitles prepare ho rahe hain…";
  try {
    const response = await fetch("/api/subtitles", {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({scenes, seconds_per_scene: Number($("subtitleSeconds").value || 4)})
    });
    if (!response.ok) { const error = await response.json(); throw new Error(error.detail || "Subtitle export failed"); }
    const blob = await response.blob(), url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = "sintu-subtitles.srt"; link.click();
    URL.revokeObjectURL(url);
    $("subtitleNotice").textContent = "SRT subtitle file ready.";
  } catch (error) { $("subtitleNotice").textContent = error.message; }
  finally { $("subtitleButton").disabled = false; }
});
checkVoiceService();


async function checkImageService() {
  try {
    const info = await request("/api/images/capabilities");
    window.SINTU_IMAGE_LOCAL_AVAILABLE=!!info.ai_available;
    window.SINTU_IMAGE_CONSISTENCY_AVAILABLE=!!info.image_consistency_available;
    const referenceDiagnostic = info.image_consistency_diagnostics || {};
    $("imageReferenceNotice").textContent = info.image_consistency_available
      ? "Ready: ComfyUI character-reference conditioning verified. Use a generated SINTU image ID."
      : "Unavailable: character-reference conditioning needs a connected IPAdapter/Redux workflow. " + (referenceDiagnostic.reason || "");
    const diagnostic = info.local_diagnostics || {};
    const issues = [
      ...(diagnostic.missing_nodes || []).map(node => "Missing node: " + node),
      ...(diagnostic.missing_models || []).map(item => "Missing model (" + item.node_type + "." + item.input + "): " + item.configured)
    ];
    const detail = issues.length ? issues.join(" · ") : (diagnostic.reason || "");
    $("imageNotice").textContent = info.ai_available
      ? "Ready: ComfyUI generative AI image workflow · no paid API."
      : "AI image engine not ready. Procedural illustration is a separate fallback, not generative AI; AI Image Studio is disabled until ComfyUI is ready. " + (detail || "Configure COMFYUI_IMAGE_WORKFLOW_PATH and start ComfyUI.");
    $("imageButton").disabled = !info.ai_available;
  } catch (error) {
    $("imageNotice").textContent = "Image service status unavailable.";
    $("imageButton").disabled = true;
  }
}
$("imageKind").addEventListener("change", () => {
  if ($("imageKind").value === "thumbnail") $("imageAspect").value = "landscape";
});
$("imageButton").addEventListener("click", async () => {
  const prompt = $("imagePrompt").value.trim();
  const kind = $("imageKind").value;
  const aspect = $("imageAspect").value;
  const referenceImageId = $("imageReferenceId").value.trim();
  if (!prompt) { $("imageNotice").textContent = "Pehle image prompt likhein."; return; }
  if (referenceImageId && !/^[a-f0-9]{32}$/.test(referenceImageId)) {
    $("imageReferenceNotice").textContent = "Reference image ID exactly 32 lowercase hexadecimal characters ka hona chahiye."; return;
  }
  if (referenceImageId && !window.SINTU_IMAGE_CONSISTENCY_AVAILABLE) {
    $("imageReferenceNotice").textContent = "Reference conditioning unavailable hai. Verified ComfyUI IPAdapter/Redux workflow configure karein."; return;
  }
  if (kind === "thumbnail" && aspect !== "landscape") {
    $("imageNotice").textContent = "YouTube thumbnail ke liye landscape aspect ratio chunein."; return;
  }
  $("imageButton").disabled = true;
  $("imageNotice").textContent = "AI image generate ho rahi hai. Ismein kuch samay lag sakta hai…";
  $("imageResult").hidden = true;
  try {
    const result = await request("/api/images", {
      method: "POST",
      headers: window.SINTU_IMAGE_LOCAL_AVAILABLE ? {} : {"X-Media-Token": $("mediaToken").value},
      body: JSON.stringify({prompt, kind, aspect, ...(referenceImageId ? {reference_image_id: referenceImageId} : {})})
    });
    $("generatedImage").src = result.url;
    $("imageAssetId").textContent = "Image ID: " + result.image_id + " · Har scene image ID ko comma-separated order mein paste karein.";
    if (kind !== "thumbnail") queueTimelineAsset("image", result.image_id, prompt);
    $("imageDownload").href = result.url;
    $("imageNotice").textContent = result.width + " × " + result.height + " · " + result.format + " · " + Math.ceil(result.size_bytes / 1024) + " KB";
    $("imageResult").hidden = false;
  } catch (error) { $("imageNotice").textContent = error.message; }
  finally { $("imageButton").disabled = false; }
});
checkImageService();


async function checkAIVideoService() {
  try {
    const info = await request("/api/video/capabilities");
    window.SINTU_VIDEO_LOCAL_AVAILABLE=!!info.local_available;
    const diagnostic = info.local_diagnostics || {};
    const issues = [
      ...(diagnostic.missing_nodes || []).map(node => "Missing node: " + node),
      ...(diagnostic.missing_models || []).map(item => "Missing model (" + item.node_type + "." + item.input + "): " + item.configured)
    ];
    const detail = issues.length ? issues.join(" · ") : (diagnostic.reason || "");
    $("aiVideoStatus").textContent = info.local_available
      ? "Ready: free local ComfyUI text-to-video workflow · no API key or media token."
      : info.available ? "Ready: optional paid Gemini video provider. Local ComfyUI: " + (detail || "not ready.")
      : "Free local video engine not ready. " + (detail || "Configure COMFYUI_VIDEO_WORKFLOW_PATH and start ComfyUI.");
    $("aiVideoButton").disabled = !info.available;
  } catch (error) {
    $("aiVideoStatus").textContent = "AI video provider status unavailable.";
    $("aiVideoButton").disabled = true;
  }
}
$("aiVideoButton").addEventListener("click", async () => {
  const prompt = $("aiVideoPrompt").value.trim();
  if (!prompt) { $("aiVideoNotice").textContent = "Video scene prompt likhein."; return; }
  if (!window.SINTU_VIDEO_LOCAL_AVAILABLE && !$("mediaToken").value.trim()) { $("aiVideoNotice").textContent = "Optional paid provider ke liye media access token enter karein."; return; }
  $("aiVideoButton").disabled = true;
  $("aiVideoNotice").textContent = window.SINTU_VIDEO_LOCAL_AVAILABLE ? "Local ComfyUI video workflow render kar raha hai…" : "Optional paid Gemini video clip generate kar raha hai…";
  $("aiVideoResult").hidden = true;
  try {
    const result = await request("/api/video/generate", {
      method: "POST",
      headers: window.SINTU_VIDEO_LOCAL_AVAILABLE ? {} : {"X-Media-Token": $("mediaToken").value},
      body: JSON.stringify({
        prompt,
        style: $("aiVideoStyle").value,
        aspect_ratio: $("aiVideoAspect").value,
        resolution: $("aiVideoResolution").value,
        duration_seconds: Number($("aiVideoDuration").value),
        reference_image_id: $("aiVideoReference").value.trim() || null
      })
    });
    $("aiVideoPreview").src = result.url;
    $("aiVideoDownload").href = result.url;
    $("aiVideoAssetId").textContent = "AI Video ID: " + result.video_id + " · " + result.style + " · " + result.aspect_ratio + " · " + result.resolution + " · " + result.requested_duration_seconds + "s target";
    queueTimelineAsset("video", result.video_id, prompt);
    const existingVideoIds = $("renderVideoIds").value.split(",").map(x => x.trim()).filter(Boolean);
    existingVideoIds.push(result.video_id);
    $("renderVideoIds").value = [...new Set(existingVideoIds)].join(", ");
    $("aiVideoNotice").textContent = result.provider + " · " + result.model + " · MP4 · " + Math.ceil(result.size_bytes / 1024) + " KB. " + result.notice;
    $("aiVideoResult").hidden = false;
  } catch (error) {
    $("aiVideoNotice").textContent = error.message;
  } finally {
    $("aiVideoButton").disabled = false;
  }
});
checkAIVideoService();


function integrationStatusLabel(status) {
  return ({ready:"Ready",needs_server_key:"Server API key required",paid_upgrade_locked:"Paid upgrade locked",needs_ffmpeg:"FFmpeg required",enabled:"Enabled (paid)",disabled:"Disabled",not_connected:"Not connected"})[status] || status;
}
async function loadProviderAdminPanel() {
  const panel = $("providerAdminPanel");
  if (!panel) return;
  try {
    const session = await request("/api/auth/session");
    if (!session.authenticated || (!session.is_owner && (!(session.features||[]).includes("ai_settings") || !(session.features||[]).includes("integrations")))) { panel.hidden = true; return; }
    panel.hidden = false;
    const [settings, integrations] = await Promise.all([
      request("/api/admin/provider-settings"), request("/api/admin/integrations")
    ]);
    $("selectedProvider").value = settings.selected_provider;
    const providerLabels = {openai:"OpenAI",gemini:"Google Gemini / AI Studio",deepseek:"DeepSeek",claude:"Anthropic Claude",local:"Free local model"};
    $("providerCards").innerHTML = Object.entries(settings.providers).map(([key,value]) => `
      <div class="integration-card"><strong>${providerLabels[key] || adminEscape(key)}</strong><span>${value.configured?"API key configured":"API key missing"}</span><small>Model: ${adminEscape(value.model)}</small></div>`).join("");
    const rows = [
      ["Text AI", integrations.text_ai.status, integrations.text_ai.selected],
      ["MP4 rendering", integrations.video_rendering.status, "FFmpeg server dependency"],
      ["Paid media generation", integrations.paid_media_generation.status, "Paid usage; requires server toggle and media token"],
      ["YouTube publishing", integrations.youtube_publishing.status, integrations.youtube_publishing.note],
      ["Social publishing", integrations.social_publishing.status, integrations.social_publishing.note],
      ["Channel analytics", integrations.analytics.status, integrations.analytics.note],
      ["DeepSeek", integrations.text_ai.paid_upgrades_allowed ? (integrations.other_text_providers.deepseek?.configured ? "ready" : "needs_server_key") : "paid_upgrade_locked", integrations.other_text_providers.deepseek?.configured ? "API key configured · paid usage locked until revenue + owner approval" : "API key required · paid usage locked until revenue + owner approval"],
      ["Anthropic Claude", integrations.text_ai.paid_upgrades_allowed ? (integrations.other_text_providers.claude?.configured ? "ready" : "needs_server_key") : "paid_upgrade_locked", integrations.other_text_providers.claude?.configured ? "API key configured · paid usage locked until revenue + owner approval" : "API key required · paid usage locked until revenue + owner approval"], ["Google Flow", "external_handoff", "Format-aware prompt handoff; generation happens in your Google Flow account"], ["Google AI Studio Build", "external_handoff", "Build apps, websites, Android apps, software and agents from prompts"]
    ];
    $("integrationCards").innerHTML = rows.map(([name,status,detail]) => `
      <div class="integration-card"><strong>${adminEscape(name)}</strong><span>${adminEscape(integrationStatusLabel(status))}</span><small>${adminEscape(detail)}</small></div>`).join("");
    $("providerAdminNotice").textContent = "Provider settings refreshed. Keys are never displayed.";
  } catch(error) { panel.hidden = true; }
}
function adminEscape(value) {
  return String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}
async function applyFeatureAccessUI() {
  try {
    const session = await request("/api/auth/session");
    if (!session.authenticated) return;
    if (session.is_owner) {
      if ($("adminWorkspacePanel")) $("adminWorkspacePanel").hidden = true;
      if ($("userWorkspacePanel")) $("userWorkspacePanel").hidden = true;
      return;
    }
    const access = await request("/api/access/features");
    const allowed = new Set(access.granted_features || []);
    document.querySelectorAll("[data-feature]").forEach(panel => {
      panel.hidden = !allowed.has(panel.dataset.feature);
    });
    document.querySelectorAll("[data-feature-all]").forEach(panel => {
      const required = panel.dataset.featureAll.split(",").map(value => value.trim()).filter(Boolean);
      panel.hidden = !required.length || !required.every(feature => allowed.has(feature));
    });
    if ($("adminPanel")) $("adminPanel").hidden = true;
    const catalog = new Map((access.features || []).map(item => [item.key, item.name]));
    const grants = [...allowed].map(key => catalog.get(key) || key);
    const target = session.role === "admin" ? "admin" : "user";
    const adminPanel = $("adminWorkspacePanel"), userPanel = $("userWorkspacePanel");
    if (adminPanel) adminPanel.hidden = target !== "admin";
    if (userPanel) userPanel.hidden = target !== "user";
    const identity = (session.username || "account") + " · " +
      (session.role === "admin" ? "Admin" : session.role === "editor" ? "User / Editor" : "User / Viewer");
    const featureMarkup = grants.length
      ? grants.map(name => '<div class="integration-card"><strong>' + escapeHtml(name) + '</strong><span>Granted</span></div>').join("")
      : '<p class="muted">Abhi koi feature access grant nahi hai. Owner se access request karein.</p>';
    if (target === "admin") {
      $("adminWorkspaceIdentity").textContent = identity;
      $("adminWorkspaceFeatures").innerHTML = featureMarkup;
    } else {
      $("userWorkspaceIdentity").textContent = identity;
      $("userWorkspaceFeatures").innerHTML = featureMarkup;
    }
  } catch (_) {
    document.querySelectorAll("[data-feature]").forEach(panel => { panel.hidden = true; });
    if ($("adminPanel")) $("adminPanel").hidden = true;
    if ($("adminWorkspacePanel")) $("adminWorkspacePanel").hidden = true;
    if ($("userWorkspacePanel")) $("userWorkspacePanel").hidden = true;
  }
}

async function loadAdminPanel() {
  const panel = $("adminPanel");
  if (!panel) return;
  try {
    const session = await request("/api/auth/session");
    if (!session.authenticated || !session.is_owner) { panel.hidden = true; return; }
    panel.hidden = false;
    const [usersData, auditData, featureData, readinessData] = await Promise.all([request("/api/admin/users"), request("/api/admin/audit?limit=40"), request("/api/admin/features"), request("/api/admin/feature-readiness")]);
    $("adminUsers").innerHTML = usersData.users.map(user => `
      <div class="admin-row">
        <div><strong>${adminEscape(user.username)}</strong><small>#${user.id} · ${adminEscape(user.created_at)}</small></div>
        ${user.is_owner ? '<strong>Owner · Full control</strong>' : `
          <select data-user-role="${user.id}" aria-label="Role for ${adminEscape(user.username)}">
            <option value="viewer" ${user.role==="viewer"?"selected":""}>User · Viewer</option>
            <option value="editor" ${user.role==="editor"?"selected":""}>User · Editor</option>
            <option value="admin" ${user.role==="admin"?"selected":""}>Admin · Limited by grants</option>
          </select>
          <span class="role-state">${user.is_active?"Active":"Disabled"}</span>
          <button class="secondary user-reset" data-user-id="${user.id}" type="button">Reset password</button>
          <button class="secondary user-toggle" data-user-id="${user.id}" data-active="${user.is_active?0:1}" type="button">${user.is_active?"Disable":"Enable"}</button>
        `}
        <div class="feature-grants">
          <small>Feature permissions</small>
          <div class="feature-grant-grid">${user.is_owner ? 'Owner has all features.' : featureData.features.map(feature => `
            <label><input type="checkbox" data-user-feature="${user.id}" data-feature-key="${feature.key}" ${(user.features||[]).includes(feature.key)?"checked":""}> ${adminEscape(feature.name)}</label>
          `).join("")}</div>
        </div>
      </div>`).join("") || "No users.";
    $("adminAudit").innerHTML = auditData.events.map(event => `
      <div class="admin-row audit-row">
        <div><strong>${adminEscape(event.actor_username)} · ${adminEscape(event.actor_role)}</strong><small>${adminEscape(event.created_at)} · ${adminEscape(event.ip_address)}</small></div>
        <div><b>${adminEscape(event.method)} ${adminEscape(event.path)}</b><small>HTTP ${event.status_code}</small></div>
      </div>`).join("") || "No security events yet.";
    $("adminNotice").textContent = "Users: " + usersData.users.length + " · Recent security events: " + auditData.events.length;
    const readinessFeatures = readinessData.features || [];
    const sourcePresent = readinessFeatures.filter(item => item.source_present).length;
    const sourceMissing = readinessFeatures.length - sourcePresent;
    $("readinessSummary").innerHTML = [
      ["Features inventoried", readinessFeatures.length], ["Source present", readinessData.source_present_count ?? sourcePresent],
      ["Source missing", readinessData.source_missing_count ?? sourceMissing], ["Runtime verified", readinessData.runtime_verified_count || 0],
      ["Device verified", readinessData.device_verified_count || 0], ["Completion", "Not calculated"]
    ].map(([label, value]) => `<div class="integration-card"><strong>${adminEscape(label)}</strong><span>${adminEscape(value)}</span></div>`).join("");
    $("readinessFeatures").innerHTML = readinessFeatures.map(item => `<div class="admin-row"><strong>${adminEscape(item.name)}</strong><span>${item.source_present ? "Source files present" : "Source files missing: " + (item.missing_paths || []).length} · Runtime: NOT VERIFIED · Device: NOT VERIFIED</span><small>${adminEscape(item.area)}${item.device_required ? " · Physical device evidence required" : ""}${item.owner_approval_required ? " · Owner approval required" : ""}</small><small>Source files: ${adminEscape((item.source_paths || []).join(", "))}</small>${(item.missing_paths || []).length ? `<small>Missing: ${adminEscape(item.missing_paths.join(", "))}</small>` : ""}<small>Acceptance: ${adminEscape((item.acceptance_checks || []).join(" · "))}</small>${(item.external_dependencies || []).length ? `<small>Dependencies: ${adminEscape(item.external_dependencies.join(" · "))}</small>` : ""}</div>`).join("");
    $("readinessSummary").insertAdjacentHTML("beforeend", `<p class="muted">Evidence generated: ${adminEscape(readinessData.generated_at || "unknown")}. Source presence is not proof of a working feature.</p>`);
    await loadAdminBackups();
    document.querySelectorAll("[data-user-feature]").forEach(input => input.addEventListener("change", async () => {
      const userId = input.dataset.userFeature;
      const features = [...document.querySelectorAll('[data-user-feature="' + userId + '"]:checked')].map(item => item.dataset.featureKey);
      try {
        await request("/api/admin/users/" + userId + "/features", {method:"PUT",body:JSON.stringify({features})});
        $("adminNotice").textContent = "Feature access updated for user #" + userId + ".";
      } catch(error) {
        $("adminNotice").textContent = error.message;
        await loadAdminPanel();
      }
    }));
    document.querySelectorAll("[data-user-role]").forEach(select => select.addEventListener("change", async () => {
      try { await request("/api/admin/users/" + select.dataset.userRole, {method:"PATCH",body:JSON.stringify({role:select.value})}); await loadAdminPanel(); }
      catch(error) { $("adminNotice").textContent = error.message; }
    }));
    document.querySelectorAll(".user-reset").forEach(button => button.addEventListener("click", async () => {
      const password = window.prompt("Naya temporary password (minimum 12 characters):");
      if (password === null) return;
      if (password.length < 12) { $("adminNotice").textContent = "Password kam se kam 12 characters ka hona chahiye."; return; }
      try {
        await request("/api/admin/users/" + button.dataset.userId, {method:"PATCH",body:JSON.stringify({password})});
        $("adminNotice").textContent = "Password reset ho gaya. Naya password secure channel se user ko share karein.";
      } catch(error) { $("adminNotice").textContent = error.message; }
    }));
    document.querySelectorAll(".user-toggle").forEach(button => button.addEventListener("click", async () => {
      try { await request("/api/admin/users/" + button.dataset.userId, {method:"PATCH",body:JSON.stringify({is_active:button.dataset.active==="1"})}); await loadAdminPanel(); }
      catch(error) { $("adminNotice").textContent = error.message; }
    }));
  } catch(error) { panel.hidden = true; }
}
$("adminUserForm")?.addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  $("adminNotice").textContent = "Creating account…";
  try {
    await request("/api/admin/users", {method:"POST",body:JSON.stringify({
      username:$("newUsername").value.trim(), password:$("newPassword").value, role:$("newRole").value
    })});
    $("adminUserForm").reset();
    $("adminNotice").textContent = "New user created. Password user ko secure channel se share karein.";
    await loadAdminPanel();
  } catch(error) { $("adminNotice").textContent = error.message; }
  finally { button.disabled = false; }
});
async function loadAdminBackups() {
  const list = $("adminBackups");
  if (!list) return;
  list.textContent = "Loading backups…";
  try {
    const data = await request("/api/admin/backups");
    const health = await request("/api/admin/backups/health");
    const latest = health.latest_backup;
    const age = latest ? (latest.age_seconds < 3600 ? Math.floor(latest.age_seconds / 60) + " min" :
      latest.age_seconds < 86400 ? Math.floor(latest.age_seconds / 3600) + " hours" :
      Math.floor(latest.age_seconds / 86400) + " days") : "none";
    const totalSize = health.total_archive_bytes < 1024 * 1024
      ? (health.total_archive_bytes / 1024).toFixed(1) + " KB"
      : (health.total_archive_bytes / (1024 * 1024)).toFixed(2) + " MB";
    $("adminBackupHealth").innerHTML =
      '<div class="integration-card"><strong>Archives</strong><span>' + health.archive_count + ' / ' + health.retention_limit + '</span><small>Stored backups</small></div>' +
      '<div class="integration-card"><strong>Storage</strong><span>' + totalSize + '</span><small>Total ZIP size</small></div>' +
      '<div class="integration-card"><strong>Latest backup</strong><span>' + adminEscape(age) + '</span><small>' + adminEscape(health.freshness) + '</small></div>';
    list.innerHTML = data.backups.map(backup => {
      const size = backup.size_bytes < 1024 * 1024
        ? (backup.size_bytes / 1024).toFixed(1) + " KB"
        : (backup.size_bytes / (1024 * 1024)).toFixed(2) + " MB";
      return '<div class="admin-row backup-row" data-backup-row="' + adminEscape(backup.backup_id) + '"><div><strong>' + adminEscape(backup.filename) +
        '</strong><small>' + adminEscape(new Date(backup.created_at).toLocaleString()) +
        ' · ' + size + ' · <span class="backup-status">Not verified</span></small></div><a class="secondary backup-download" href="' +
        adminEscape(backup.download_url) + '" download>Download ZIP</a><button class="secondary backup-verify" data-backup-verify="' +
        adminEscape(backup.backup_id) + '" type="button">Verify</button></div>';
    }).join("") || '<p class="muted">Abhi koi backup nahi hai.</p>';
    $("adminBackupNotice").textContent = "Inventory: " + health.status +
      " · " + data.total + " backups · Integrity check Verify button se hota hai.";
  } catch (error) {
    list.textContent = "Backup list load nahi hui: " + error.message;
    $("adminBackupNotice").textContent = error.message;
  }
}
$("adminBackupCreate")?.addEventListener("click", async () => {
  const button = $("adminBackupCreate");
  if (!window.confirm("Database aur generated media ka backup banayein? Ismein creator data aur encrypted platform tokens ho sakte hain.")) return;
  button.disabled = true;
  $("adminBackupNotice").textContent = "Backup ban raha hai. Media files ke size ke hisaab se samay lag sakta hai…";
  try {
    const result = await request("/api/admin/backups", {method:"POST"});
    const size = result.size_bytes < 1024 * 1024
      ? (result.size_bytes / 1024).toFixed(1) + " KB"
      : (result.size_bytes / (1024 * 1024)).toFixed(2) + " MB";
    $("adminBackupNotice").textContent = "Backup verified: " + result.filename +
      " · " + size + " · " + result.file_count + " files · SHA-256 " + result.sha256;
    await loadAdminBackups();
  } catch (error) {
    $("adminBackupNotice").textContent = "Backup failed: " + error.message;
  } finally {
    button.disabled = false;
  }
});
$("adminBackups")?.addEventListener("click", async event => {
  const button = event.target.closest("[data-backup-verify]");
  if (!button) return;
  const backupId = button.dataset.backupVerify;
  button.disabled = true;
  $("adminBackupNotice").textContent = "Backup ke har file ka SHA-256 aur SQLite integrity verify ho raha hai…";
  try {
    const result = await request("/api/admin/backups/" + encodeURIComponent(backupId) + "/verify", {method:"POST"});
    const row = button.closest("[data-backup-row]");
    if (row) row.querySelector(".backup-status").textContent = "Verified · " + Object.keys(result.databases || {}).length + " DB";
    $("adminBackupNotice").textContent = "Verified: " + result.file_count + " files · " +
      Object.keys(result.databases || {}).length + " database(s) · SQLite + foreign keys OK · SHA-256 " + result.archive_sha256;
  } catch (error) {
    const row = button.closest("[data-backup-row]");
    if (row) row.querySelector(".backup-status").textContent = "Verification failed";
    $("adminBackupNotice").textContent = "Verification failed: " + error.message;
  } finally {
    button.disabled = false;
  }
});
$("adminBackupRefresh")?.addEventListener("click", loadAdminBackups);
$("adminRefresh")?.addEventListener("click", loadAdminPanel);
$("readinessRefresh")?.addEventListener("click", loadAdminPanel);
function copyPromptAndOpen(prompt, url, notice) {
  const w = window.open(url, "_blank");
  if (!w) { notice.textContent = "Popup blocked. Allow popups, then press the button again."; return; }
  try { w.opener = null; } catch (_) {}
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(prompt).then(
      () => { notice.textContent = "Prompt copied. Paste it into the opened tool and review its plan before generating."; },
      () => { notice.textContent = "Tool opened. Clipboard permission unavailable; copy the prompt from the SINTU prompt box manually."; }
    );
  } else {
    notice.textContent = "Tool opened. Clipboard unavailable; copy the prompt manually.";
  }
}
$("openGoogleFlow")?.addEventListener("click", () => {
  const format = $("renderFormat")?.selectedOptions?.[0]?.textContent || $("renderFormat")?.value || "video";
  const title = $("renderTitle")?.value?.trim() || $("prompt")?.value?.trim() || "Untitled SINTU video";
  const brief = $("prompt")?.value?.trim() || title;
  const sceneText = $("renderScenes")?.value?.trim() || "";
  const sceneLines = sceneText.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  const aspect = $("renderResolution")?.value || "720x1280";
  const fps = $("renderFps")?.value || "30";
  const seconds = $("sceneSeconds")?.value || "4";
  const prompt = [
    "SINTU AI YOUTUBE STUDIO — GOOGLE FLOW AGENT AUTOMATED VIDEO JOB",
    "EXECUTE THIS JOB, DO NOT ONLY WRITE A PLAN OR STORYBOARD; do not stop after planning. In Google Flow, turn ON the built-in Flow Agent. Use Video generation mode, not image generation. Create one real video clip for every numbered scene below, in order, in the currently open Flow project. Keep visual continuity, subject identity, camera language, lighting, motion and scene geography consistent across shots.",
    "Batch workflow: first prepare the complete scene list and settings; then ask for ONE approval covering the total Google Flow credit use before generating. After approval, generate all scene clips sequentially or in supported batches without asking for approval again for each clip. If a feature or credit limit blocks the batch, report exactly what completed and what remains; never claim unfinished clips were generated.",
    "After generation, save every finished clip to the current Flow project and organize them in a collection named SINTU — " + title + ". Use ordered names Scene 01, Scene 02, etc. Do not delete source assets. Do not publish or share assets publicly.",
    "Video format: " + format,
    "Project/title: " + title,
    "Creative brief: " + brief,
    "Target aspect/resolution: " + aspect + " · Frame rate target: " + fps + " FPS · Target seconds per scene: " + seconds,
    sceneLines.length ? "USER-PROVIDED SCENE ORDER (preserve this order; create one distinct clip per scene):\n" + sceneLines.map((line, index) => "Scene " + (index + 1) + ": " + line).join("\n") : "Create a coherent scene-by-scene shot list from the creative brief.",
    "For each scene specify subject/action, location/background, shot size, camera movement, lighting, visual style, continuity details and transition. Avoid visual jumps between adjacent clips.",
    "Support the selected category faithfully: film/cinematic, short, fantasy, sci-fi, action, romantic, horror, historical, stop-motion/clay/puppet, lyric/music video, VFX/green-screen, product demo/advertisement/corporate training, live action/event/sports/news, 360/VR/AR/virtual production/AI avatar, or hybrid 2D+3D.",
    "Generate clean visuals without captions, logos, watermarks or misspelled on-screen text; SINTU adds these during final assembly. Keep spoken narration/dialogue in Hindi unless the brief specifies another language. Prefer separate downloadable clips/assets and note each clip's duration and aspect ratio.",
    "IMPORTANT FINALIZATION: Google Flow generation and its credits are controlled by the user's Google account. When all clips are ready, provide a concise completion list; download the clips and import/upload them into SINTU as MP4 files. SINTU will assemble the downloaded clips, add Hindi voice, music, subtitles and watermark, and verify the final MP4. Do not state that SINTU has imported or assembled files until that actually happens."
  ].join("\n\n");
  const preview = $("flowPromptPreview");
  if (preview) { preview.value = prompt; preview.hidden = false; }
  copyPromptAndOpen(prompt, "https://labs.google/fx/tools/flow", $("flowHandoffNotice"));
});
$("openAIStudioBuild")?.addEventListener("click", () => {
  const brief = $("aiStudioBuildPrompt")?.value?.trim() || $("prompt")?.value?.trim();
  if (!brief) { $("aiStudioHandoffNotice").textContent = "Pehle app/software/assistant/agent ka idea likhein."; return; }
  const prompt = [
    "Build a complete, usable application from this brief. First plan the architecture, then implement the working product.",
    "Product brief: " + brief,
    "Choose the appropriate target: full-stack web app (responsive frontend, secure server-side runtime, database/auth where needed) or native Android app (Kotlin + Jetpack Compose).",
    "For AI assistants and agents, define system instructions, tools/function calling, permissions, state/memory boundaries, error handling and human approval for consequential actions.",
    "Include accessible UI, validation, loading/error/empty states, secure server-side secrets (never expose API keys in browser code), tests, setup instructions and deployment guidance.",
    "Prefer free/open-source components and free tiers; clearly label any paid service or quota. Do not claim integrations work until tested. Provide complete source code and a README."
  ].join("\n\n");
  copyPromptAndOpen(prompt, "https://aistudio.google.com/apps", $("aiStudioHandoffNotice"));
});
$("providerSettingsForm")?.addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  $("providerAdminNotice").textContent = "Saving provider preference…";
  try {
    const result = await request("/api/admin/provider-settings", {method:"PATCH",body:JSON.stringify({selected_provider:$("selectedProvider").value})});
    $("providerAdminNotice").textContent = "Saved: " + result.selected_provider + ". New AI generation will use this preference.";
    await loadProviderAdminPanel();
  } catch(error) { $("providerAdminNotice").textContent = error.message; }
  finally { button.disabled = false; }
});
$("providerRefresh")?.addEventListener("click", loadProviderAdminPanel);



async function loadPrincipalAICouncilPanel() {
  const panel = $("principalAICouncilPanel");
  if (!panel) return;
  try {
    const session = await request("/api/auth/session");
    if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
    panel.hidden = false;
    const data = await request("/api/admin/principal-ai/council/status");
    const eligible = data.all_principals_eligible_to_call ? "All four provider credentials are configured and policy-eligible; live health is still unverified." : "Council is blocked or incomplete. Missing credentials and paid-policy locks are shown below.";
    $("principalAiCouncilSummary").textContent = eligible + " Audit chain: " + (data.audit_chain?.valid ? "valid" : "FAILED") + " · " + (data.audit_chain?.events_checked || 0) + " events checked.";
    const cards = (data.principal_ais || []).map(item => '<div class="integration-card"><strong>' + adminEscape(item.name) + (item.id === "chatgpt" ? " · Master Director" : "") + '</strong><span>' + adminEscape(item.status.replaceAll("_", " ")) + '</span><small>Provider: ' + adminEscape(item.provider) + ' · Model: ' + adminEscape(item.model || "not configured") + '</small></div>');
    const local = data.local_fallback || {};
    cards.push('<div class="integration-card"><strong>Local Fallback</strong><span>' + (local.configured ? "Configured · advisory only" : "Not configured") + '</span><small>Model: ' + adminEscape(local.model || "not configured") + ' · Does not count as a Principal vote</small></div>');
    $("principalAiCouncilCards").innerHTML = cards.join("");
    $("principalAiCouncilNotice").textContent = data.note || "Council status loaded. No decision or provider call was started by this refresh.";
  } catch (error) {
    panel.hidden = false;
    $("principalAiCouncilSummary").textContent = "Principal AI Council status unavailable: " + error.message;
  }
}
$("principalAiCouncilRefresh")?.addEventListener("click", loadPrincipalAICouncilPanel);

async function loadPublishingConnections(){
 const panel=$("publishingConnectionsPanel");if(!panel)return;
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const [youtube,meta,tiktok]=await Promise.all([
   request("/api/admin/youtube/status"),request("/api/admin/meta/status"),request("/api/admin/tiktok/status")
  ]);
  const rows=[
   ["YouTube",youtube.connected,"Connected channel: "+(youtube.channel?.title||""),youtube.oauth_configured,youtube.encryption_configured],
   ["Facebook / Instagram",meta.connected,"Facebook Page: "+(meta.page?.name||"")+(meta.instagram?" · Instagram @"+(meta.instagram.username||"linked"):""),meta.oauth_configured,meta.encryption_configured],
   ["TikTok",tiktok.connected,"Creator: "+(tiktok.creator?.display_name||""),tiktok.oauth_configured,tiktok.encryption_configured]
  ];
  $("publishingConnectionsCards").innerHTML=rows.map(([name,connected,detail,oauth,encrypted])=>{
   const state=connected?"Connected":oauth&&encrypted?"Ready to connect":"Setup required";
   const hint=connected?detail:(!oauth?"Developer app credentials missing":!encrypted?"Token encryption key missing":"Account authorization required");
   return '<div class="integration-card"><strong>'+adminEscape(name)+'</strong><span>'+adminEscape(state)+'</span><small>'+adminEscape(hint)+'</small></div>';
  }).join("");
  $("publishingConnectionsNotice").textContent=rows.filter(x=>x[1]).length+" platform group(s) connected. Har post par admin approval aur supported permissions required hain.";
 }catch(error){$("publishingConnectionsNotice").textContent=error.message;}
}
$("publishingConnectionsRefresh")?.addEventListener("click",loadPublishingConnections);

async function loadYouTubeAdminPanel() {
 const panel = $("youtubeAdminPanel"); if (!panel) return;
 try {
  const session = await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden = false;
  const data = await request("/api/admin/youtube/status");
  $("youtubeConnectionStatus").textContent = data.connected
   ? "Connected channel: "+data.channel.title+" · "+data.channel.id
   : "Not connected. OAuth client: "+(data.oauth_configured?"configured":"missing")+" · token encryption: "+(data.encryption_configured?"configured":"missing");
  $("youtubeConnect").disabled = !data.oauth_configured || !data.encryption_configured;
  $("youtubeDisconnect").hidden = !data.connected;
 } catch(error) { $("youtubeConnectionStatus").textContent = error.message; }
}
$("youtubeConnect")?.addEventListener("click", async () => {
 const button=$("youtubeConnect"); button.disabled=true;
 try { const data=await request("/api/admin/youtube/oauth/start"); window.location.assign(data.authorization_url); }
 catch(error) { $("youtubeConnectionStatus").textContent=error.message; button.disabled=false; }
});
$("youtubeDisconnect")?.addEventListener("click", async () => {
 if (!window.confirm("YouTube channel disconnect karein?")) return;
 try { await request("/api/admin/youtube/disconnect",{method:"POST"}); await loadYouTubeAdminPanel(); }
 catch(error) { $("youtubeConnectionStatus").textContent=error.message; }
});
$("youtubeRefresh")?.addEventListener("click",loadYouTubeAdminPanel);
loadYouTubeAdminPanel();
loadPublishingConnections();

async function loadMetaAdminPanel(){
 const panel=$("metaAdminPanel");if(!panel)return;
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const data=await request("/api/admin/meta/status");
  const ig=data.instagram?" · Instagram: @"+(data.instagram.username||data.instagram.id):" · Instagram Professional account not linked";
  $("metaConnectionStatus").textContent=data.connected?"Facebook Page: "+data.page.name+" ("+data.page.id+")"+ig:
   "Not connected · Meta App: "+(data.oauth_configured?"configured":"missing")+" · encryption: "+(data.encryption_configured?"ready":"missing");
  $("metaConnect").disabled=!data.oauth_configured||!data.encryption_configured;
  $("metaDisconnect").hidden=!data.connected;
 }catch(e){$("metaConnectionStatus").textContent=e.message;}
}
$("metaConnect")?.addEventListener("click",async()=>{
 const b=$("metaConnect");b.disabled=true;
 try{const d=await request("/api/admin/meta/oauth/start");window.location.assign(d.authorization_url);}
 catch(e){$("metaConnectionStatus").textContent=e.message;b.disabled=false;}
});
$("metaDisconnect")?.addEventListener("click",async()=>{
 if(!window.confirm("Facebook Page aur Instagram connection disconnect karein?"))return;
 try{await request("/api/admin/meta/disconnect",{method:"POST"});await loadMetaAdminPanel();}
 catch(e){$("metaConnectionStatus").textContent=e.message;}
});
$("metaRefresh")?.addEventListener("click",loadMetaAdminPanel);
loadMetaAdminPanel();

async function loadTikTokAdminPanel(){
 const panel=$("tiktokAdminPanel");if(!panel)return;
 try{
  const session=await request("/api/auth/session");
  if (!session.authenticated || (!session.is_owner && (!panel.dataset.feature || !(session.features||[]).includes(panel.dataset.feature)))) { panel.hidden = true; return; }
  panel.hidden=false;
  const data=await request("/api/admin/tiktok/status");
  $("tiktokConnectionStatus").textContent=data.connected
   ?"Connected: "+data.creator.display_name+" · Open ID "+data.creator.open_id+" · Scopes: "+data.scopes.join(", ")
   :"Not connected · TikTok App: "+(data.oauth_configured?"configured":"missing")+" · encryption: "+(data.encryption_configured?"ready":"missing");
  $("tiktokConnect").disabled=!data.oauth_configured||!data.encryption_configured;
  $("tiktokDisconnect").hidden=!data.connected;
 }catch(e){$("tiktokConnectionStatus").textContent=e.message;}
}
$("tiktokConnect")?.addEventListener("click",async()=>{
 const b=$("tiktokConnect");b.disabled=true;
 try{const d=await request("/api/admin/tiktok/oauth/start");window.location.assign(d.authorization_url);}
 catch(e){$("tiktokConnectionStatus").textContent=e.message;b.disabled=false;}
});
$("tiktokDisconnect")?.addEventListener("click",async()=>{
 if(!window.confirm("TikTok account disconnect karein?"))return;
 try{await request("/api/admin/tiktok/disconnect",{method:"POST"});await loadTikTokAdminPanel();}
 catch(e){$("tiktokConnectionStatus").textContent=e.message;}
});
$("tiktokRefresh")?.addEventListener("click",loadTikTokAdminPanel);
loadTikTokAdminPanel();
loadAdminPanel();
loadProviderAdminPanel();
loadPrincipalAICouncilPanel();
applyFeatureAccessUI();


async function checkBlenderStudio(){
 try{
  const status=await request("/api/studio/blender/status");
  $("blenderStatus").textContent=status.available
   ?"Ready: "+status.engine+" · "+status.output+" · local render"
   :"Blender not installed. Install Blender and add blender to PATH or set BLENDER_EXECUTABLE. Core studio remains usable.";
  $("blenderRenderButton").disabled=!status.available;
 }catch(error){$("blenderStatus").textContent="Blender status unavailable: "+error.message;}
}
$("blenderRenderButton")?.addEventListener("click",async()=>{
 const button=$("blenderRenderButton"),notice=$("blenderRenderNotice");
 let projectId=window.SINTU_ACTIVE_PROJECT_ID||"";
 button.disabled=true;notice.textContent="3D scene validation aur Blender render start ho raha hai…";
 try{
  const objects=JSON.parse($("blenderObjects").value);
  if(!Array.isArray(objects))throw new Error("Objects JSON ek array hona chahiye.");
  if(!projectId){
   const created=await request("/api/projects",{method:"POST",body:JSON.stringify({
    name:$("blenderSceneTitle").value.trim()||"SINTU 3D Scene",
    brief:"Local Blender 3D scene: "+$("blenderSceneTitle").value.trim(),
    format_id:"3d-animation",language:"Hindi",duration_seconds:Number($("blenderDuration").value||8)
   })});
   projectId=created.project.id;window.SINTU_ACTIVE_PROJECT_ID=projectId;
  }
  const result=await request("/api/studio/blender/render",{method:"POST",body:JSON.stringify({
   project_id:projectId,title:$("blenderSceneTitle").value,objects,
   duration_seconds:Number($("blenderDuration").value||8),
   resolution:$("blenderResolution").value,fps:24
  })});
  $("blenderRenderVideo").src=result.render.url;
  $("blenderRenderDownload").href=result.render.url;
  $("blenderRenderResult").hidden=false;
  notice.textContent="Rendered: "+result.render.resolution+" · "+result.render.duration_seconds+" sec · "+result.render.size_bytes+" bytes.";
 }catch(error){notice.textContent=error.message;}
 finally{button.disabled=false;checkBlenderStudio();}
});
checkBlenderStudio();


async function populateRenderFormatOptions(){
 const select=$("renderFormat");if(!select)return;
 const previous=select.value||"youtube-shorts";
 const catalog=await request("/api/production-catalog");
 const formats=catalog.formats||[];
 const externalOnly=new Set(["360-video","vr-video","ar-video","virtual-production"]);
 const groups=new Map();
 for(const format of formats){const group=format.group||format.category||"Other";if(!groups.has(group))groups.set(group,[]);groups.get(group).push(format);}
 select.innerHTML="";
 for(const [group,items] of groups){
  const optgroup=document.createElement("optgroup");optgroup.label=group;
  for(const format of items){
   const option=document.createElement("option");option.value=format.id;
   option.textContent=format.name+(["2d-cartoon","story-animation"].includes(format.id)?" · local 2D animation":(externalOnly.has(format.id)?" · Google Flow / external engine":""));
   option.disabled=false;
   optgroup.appendChild(option);
  }
  select.appendChild(optgroup);
 }
 if(formats.some(format=>format.id===previous))select.value=previous;
 else select.value="youtube-shorts";
}
populateRenderFormatOptions().catch(()=>{});
function currentStudioRenderPayload(){
 const title=$("renderTitle").value.trim();
 const scenes=$("renderScenes").value.split("\n").map(x=>x.trim()).filter(Boolean);
 const timelineText=$("renderTimeline").value.trim();
 return {
  title,scenes,format_id:$("renderFormat").value||"youtube-shorts",seconds_per_scene:Number($("sceneSeconds").value||4),
  timeline_items:structuredTimelineItems(),
  image_ids:timelineRows().length?[]:$("renderImageIds").value.split(",").map(x=>x.trim()).filter(Boolean),
  video_ids:timelineRows().length?[]:$("renderVideoIds").value.split(",").map(x=>x.trim()).filter(Boolean),
  audio_id:$("renderAudioId").value.trim()||null,music_id:$("renderMusicId").value.trim()||null,
  music_volume:Number($("musicVolume").value||0.18),resolution:$("renderResolution").value,
  fps:Number($("renderFps").value),quality:$("renderQuality").value,
  transition:$("renderTransition").value,
  motion:timelineText||$("renderVideoIds").value.trim()?"none":$("renderMotion").value,
  subtitles:subtitleLines(),
  sound_effects_enabled:$("renderSoundEffects").checked,
  sound_effects_volume:Number($("renderSfxVolume").value)
 };
}
$("queueRenderButton")?.addEventListener("click",async()=>{
 const notice=$("renderQueueNotice");
 try{
  const payload=currentStudioRenderPayload();
  if(!payload.title||!payload.scenes.length)throw new Error("Title aur kam se kam ek scene likhein.");
  let projectId=window.SINTU_ACTIVE_PROJECT_ID||"";
  if(!projectId){
   const created=await request("/api/projects",{method:"POST",body:JSON.stringify({
    name:payload.title,brief:payload.scenes.join("\n"),format_id:payload.format_id,language:"Hindi",
    duration_seconds:Math.max(1,payload.scenes.length*payload.seconds_per_scene)
   })});
   projectId=created.project.id;window.SINTU_ACTIVE_PROJECT_ID=projectId;
  }
  const queued=await request("/api/studio/render-queue",{method:"POST",body:JSON.stringify({project_id:projectId,payload})});
  window.SINTU_QUEUED_RENDER_ID=queued.item.id;
  notice.textContent="Render queued: "+queued.item.id+" · Run Queued Render dabakar FFmpeg render start karein.";
 }catch(error){notice.textContent=error.message;}
});
$("executeRenderQueueButton")?.addEventListener("click",async()=>{
 const notice=$("renderQueueNotice"),button=$("executeRenderQueueButton");
 try{
  let itemId=window.SINTU_QUEUED_RENDER_ID||"";
  if(!itemId){const queue=await request("/api/studio/render-queue");const item=(queue.queue||[]).find(x=>x.status==="queued");if(item)itemId=item.id;}
  if(!itemId)throw new Error("Koi queued render nahi mila.");
  button.disabled=true;notice.textContent="Queued FFmpeg render chal raha hai…";
  const result=await request("/api/studio/render-queue/"+encodeURIComponent(itemId)+"/execute",{method:"POST"});
  $("renderVideo").src=result.render.url;$("renderDownload").href=result.render.url;$("renderResult").hidden=false;
  notice.textContent="Render complete: "+result.render.resolution+" · "+result.render.duration_seconds+" sec.";
  window.SINTU_QUEUED_RENDER_ID="";
 }catch(error){notice.textContent=error.message;}
 finally{button.disabled=false;}
});


$("loadYoutubeAnalytics")?.addEventListener("click",async()=>{
 const notice=$("youtubeAnalyticsNotice"),output=$("youtubeAnalyticsOutput"),days=Number($("youtubeAnalyticsDays").value||28);
 notice.textContent="Connected YouTube Analytics report load ho rahi hai…";output.hidden=true;
 try{
  const end=new Date();end.setUTCDate(end.getUTCDate()-1);const start=new Date(end);start.setUTCDate(start.getUTCDate()-(days-1));
  const startDate=start.toISOString().slice(0,10),endDate=end.toISOString().slice(0,10);
  const report=await request("/api/admin/youtube/analytics?start_date="+startDate+"&end_date="+endDate);
  output.textContent=JSON.stringify(report,null,2);
  output.hidden=false;notice.textContent=report.note||"Analytics loaded.";
 }catch(error){notice.textContent=error.message;}
});

/* Persistent SINTU AI Assistant conversations */
let activeChatConversationId = null;
function renderChatMessages(messages) {
  const host = $("chatMessages");
  if (!host) return;
  if (!messages.length) {
    host.innerHTML = '<p class="muted">Conversation khaali hai. Apna pehla message bhejein.</p>';
    return;
  }
  host.innerHTML = messages.map(item => {
    const isUser = item.role === "user";
    const label = isUser ? "You" : "SINTU";
    const state = item.status && item.status !== "completed" ? " · " + escapeHtml(item.status) : "";
    return '<article style="padding:12px;margin:8px 0;border-radius:10px;background:' +
      (isUser ? "rgba(70,120,190,.12)" : "rgba(80,160,120,.10)") + '">' +
      '<strong>' + label + state + '</strong><div style="white-space:pre-wrap;overflow-wrap:anywhere;margin-top:6px">' +
      escapeHtml(item.content) + '</div>' +
      (item.provider ? '<small class="muted">' + escapeHtml(item.provider) + ' · ' + escapeHtml(item.model || "") + '</small>' : '') +
      '</article>';
  }).join("");
  host.scrollTop = host.scrollHeight;
}
async function loadChatConversation(id) {
  if (!id) {
    activeChatConversationId = null;
    renderChatMessages([]);
    return;
  }
  const data = await request("/api/conversations/" + encodeURIComponent(id));
  activeChatConversationId = data.conversation.id;
  $("chatWorkflow").value = data.conversation.workflow;
  renderChatMessages(data.messages || []);
}
async function loadChatConversations(preferredId = null) {
  const select = $("chatConversationSelect");
  if (!select) return;
  try {
    const data = await request("/api/conversations");
    const items = data.conversations || [];
    select.innerHTML = '<option value="">New conversation</option>' + items.map(item =>
      '<option value="' + item.id + '">' + escapeHtml(item.title) + '</option>'
    ).join("");
    const chosen = preferredId || (activeChatConversationId && items.some(x => x.id === activeChatConversationId)
      ? activeChatConversationId : "");
    select.value = chosen ? String(chosen) : "";
    if (chosen) await loadChatConversation(chosen);
    else if (!activeChatConversationId) renderChatMessages([]);
    $("chatNotice").textContent = items.length + " saved conversation(s).";
  } catch (error) {
    $("chatNotice").textContent = "Chat history load nahi hui: " + error.message;
  }
}
$("chatNewConversation")?.addEventListener("click", async () => {
  try {
    const created = await request("/api/conversations", {
      method: "POST",
      body: JSON.stringify({workflow: $("chatWorkflow").value})
    });
    await loadChatConversations(created.id);
    $("chatMessageInput").focus();
  } catch (error) {
    $("chatNotice").textContent = error.message;
  }
});
$("chatConversationSelect")?.addEventListener("change", async () => {
  const id = $("chatConversationSelect").value;
  try {
    await loadChatConversation(id ? Number(id) : null);
    $("chatNotice").textContent = id ? "Conversation loaded." : "New conversation ready.";
  } catch (error) {
    $("chatNotice").textContent = error.message;
  }
});
$("chatDeleteConversation")?.addEventListener("click", async () => {
  if (!activeChatConversationId) {
    $("chatNotice").textContent = "Delete karne ke liye saved conversation chunein.";
    return;
  }
  try {
    await request("/api/conversations/" + encodeURIComponent(activeChatConversationId), {method: "DELETE"});
    activeChatConversationId = null;
    await loadChatConversations();
    $("chatNotice").textContent = "Conversation deleted.";
  } catch (error) {
    $("chatNotice").textContent = error.message;
  }
});
async function sendChatMessage() {
  const input = $("chatMessageInput");
  const content = input.value.trim();
  if (!content) {
    $("chatNotice").textContent = "Pehle message likhein.";
    input.focus();
    return;
  }
  const button = $("chatSendMessage");
  button.disabled = true;
  $("chatNotice").textContent = "SINTU jawab taiyar kar raha hai…";
  try {
    if (!activeChatConversationId) {
      const created = await request("/api/conversations", {
        method: "POST",
        body: JSON.stringify({workflow: $("chatWorkflow").value})
      });
      activeChatConversationId = created.id;
    }
    const result = await request("/api/conversations/" + encodeURIComponent(activeChatConversationId) + "/messages", {
      method: "POST",
      body: JSON.stringify({content})
    });
    input.value = "";
    await loadChatConversations(activeChatConversationId);
    $("chatNotice").textContent = "Reply generated · " + result.message.provider + " · " + result.message.model;
  } catch (error) {
    if (activeChatConversationId) {
      try { await loadChatConversation(activeChatConversationId); } catch (_) {}
    }
    $("chatNotice").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}
$("chatSendMessage")?.addEventListener("click", sendChatMessage);
$("chatMessageInput")?.addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    sendChatMessage();
  }
});
loadChatConversations();

/* Accessible navigation: keep the selected Studio destination visible to keyboard and touch users. */
document.querySelectorAll(".studio-sidebar nav a[href^='#']").forEach(link => {
  link.addEventListener("click", () => {
    document.querySelectorAll(".studio-sidebar nav a[aria-current='location']").forEach(item => item.removeAttribute("aria-current"));
    link.setAttribute("aria-current", "location");
  });
});
