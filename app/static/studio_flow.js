(()=>{const $=id=>document.getElementById(id);let pid="",sid="",scenes=[],imageId="",i2vId="";const enc=encodeURIComponent;
const api=async(url,opt={})=>{const r=await fetch(url,{credentials:"same-origin",...opt});if(!r.ok){let d=await r.json().catch(()=>({}));throw Error(typeof d.detail==="string"?d.detail:JSON.stringify(d.detail||r.status))}return r.json()};
const json=(method,data)=>({method,headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
const base=()=>{if(!pid)throw Error("Select a project first");return "/api/studio-flow/projects/"+pid};
const tb=()=>{if(!pid)throw Error("Select a project first");return "/api/timeline/projects/"+pid};
const run=(id,fn)=>$(id).addEventListener("click",async()=>{try{$("status").textContent="";await fn()}catch(e){$("status").textContent=e.message;alert(e.message)}});
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{document.querySelectorAll("[data-tab]").forEach(x=>x.classList.toggle("active",x===b));document.querySelectorAll(".view").forEach(x=>x.classList.toggle("active",x.id===b.dataset.tab))});
async function projects(selected=""){let d=await api("/api/phase2/projects");$("projectPicker").replaceChildren(new Option("Choose project",""));for(const p of d.projects||[])$("projectPicker").add(new Option(p.topic||p.id,p.id));$("projectPicker").value=selected;await select()}
async function select(){pid=$("projectPicker").value;sid="";imageId="";clearScene();scenes=[];drawScenes();if(pid){await loadScenes();await assets();await timeline()}}
$("projectPicker").onchange=()=>select().catch(e=>$("status").textContent=e.message);
run("newProject",async()=>{let d=await api("/api/phase1/projects",json("POST",{topic:$("projectName").value,video_format:"film",language:"hindi",tone:"engaging",visual_style:"2d"}));await projects(d.id)});
function clearScene(){sid="";["scenePrompt","motionText","startFrame","endFrame","cameraNotes"].forEach(x=>$(x).value="");$("duration").value=4}
function drawScenes(){let el=$("sceneList");el.replaceChildren();scenes.forEach((s,i)=>{let row=document.createElement("p"),b=document.createElement("button");b.textContent="Edit "+(i+1)+" · "+s.prompt.slice(0,45);b.onclick=()=>{sid=s.id;$("scenePrompt").value=s.prompt;$("duration").value=s.duration;$("aspect").value=s.aspect;$("motionText").value=s.motion;$("startFrame").value=s.start_frame;$("endFrame").value=s.end_frame;$("cameraNotes").value=s.camera};row.append(b);let del=document.createElement("button");del.textContent="Delete";del.onclick=async()=>{if(!confirm("Delete scene?"))return;try{await api(base()+"/scenes/"+s.id,{method:"DELETE"});clearScene();await loadScenes()}catch(e){alert(e.message)}};row.append(del);el.append(row)})}
async function loadScenes(){scenes=(await api(base()+"/scenes")).scenes;drawScenes()}
run("newScene",clearScene);
run("saveScene",async()=>{let s={prompt:$("scenePrompt").value,duration:Number($("duration").value),aspect:$("aspect").value,motion:$("motionText").value,start_frame:$("startFrame").value,end_frame:$("endFrame").value,camera:$("cameraNotes").value};if(sid)s.id=sid;let d=await api(base()+"/scenes",json("POST",s));scenes=d.scenes;sid=sid||scenes[scenes.length-1].id;drawScenes();$("status").textContent="Scene saved in SQLite"});
run("uploadImage",async()=>{let f=$("sceneImage").files[0];if(!f)throw Error("Choose image");let d=await api(base()+"/image",{method:"POST",headers:{"Content-Type":f.type},body:f});imageId=d.asset_id;$("imageStatus").textContent="Image saved. Select it in Timeline.";await assets()});
async function assets(){let d=await api("/api/phase2/projects/"+pid+"/assets");let el=$("assetPicker");el.replaceChildren(new Option("Choose asset",""));for(let k of ["images","audio","subtitles"])for(let a of d[k]||[])el.add(new Option(k+" · scene "+a.scene+" · "+a.asset_id.slice(0,6),a.asset_id))}
run("loadCharacters",async()=>{$("charactersResult").textContent=JSON.stringify(await api("/api/studio-casting/projects/"+(pid||"missing")+"/characters"),null,2)});
run("loadLocations",async()=>{$("locationsResult").textContent=JSON.stringify(await api("/api/studio-casting/projects/"+(pid||"missing")+"/locations"),null,2)});
async function prepareI2v(){
  let f=$("i2vImage").files[0];if(!f)throw Error("Choose image");
  i2vId="";$("i2vStatus").textContent="Uploading source image…";
  let fd=new FormData();fd.append("file",f);
  let d=await api("/api/i2v/upload",{method:"POST",body:fd});
  let p=await api("/api/i2v/"+d.asset_id+"/motion-plan",json("POST",{motion_instructions:$("i2vMotion").value}));
  i2vId=d.asset_id;$("motionResult").textContent=JSON.stringify(p,null,2);
  $("i2vStatus").textContent="Motion plan ready; not a generated video.";
}
async function renderI2v(){
  if(planMode==="paid"){showPlan();return}
  if(!i2vId)throw Error("Create motion plan first");
  const button=$("generateI2v");button.disabled=true;
  try{
    const job=await api("/api/i2v/"+i2vId+"/generate",{method:"POST"});
    $("i2vStatus").textContent="Self-hosted ComfyUI · submitted · "+job.job_id;
    for(let n=0;n<180;n++){
      await new Promise(resolve=>setTimeout(resolve,2000));
      const result=await api("/api/i2v/jobs/"+job.job_id);
      $("i2vStatus").textContent="ComfyUI · "+result.status+" · "+job.job_id;
      if(result.status==="failed")throw Error(result.message||"Workflow failed");
      if(result.status==="completed" && result.url){
        preview("video",{url:result.url,download_url:result.url});return;
      }
    }
    throw Error("Polling timed out; job ID: "+job.job_id);
  }finally{button.disabled=false}
}
run("checkI2vReady",async()=>{
  $("i2vReadyStatus").textContent="Checking self-hosted server…";
  const d=await api("/api/i2v/readiness");
  const server=d.server_reachable?"online":"offline";
  const workflow=d.workflow_valid?"valid":(d.workflow_configured?"invalid":"not configured");
  const nodes=d.nodes_verified?"verified":"not checked";
  $("i2vReadyStatus").textContent=(d.ready?"Ready":"Not ready")+" · Server: "+server+" · Workflow: "+workflow+" · Nodes: "+nodes+" · "+d.reason+
    (d.missing_nodes.length?" Missing nodes: "+d.missing_nodes.join(", "):"");
});
run("makeMotionPlan",prepareI2v);
run("generateI2v",renderI2v);
run("autoI2v",async()=>{
  if(planMode==="paid"){showPlan();return}
  const b=$("autoI2v");b.disabled=true;
  try{await prepareI2v();await renderI2v()}finally{b.disabled=false}
});
async function timeline(){let d=await api(tb());let el=$("clips");el.replaceChildren();for(let c of d.clips){let r=document.createElement("p");let tr=d.tracks.find(t=>t.track_id===c.track_id);r.append(document.createTextNode((tr?.code||"")+" · "+c.start_s+"s / "+c.duration_s+"s "));let edit=document.createElement("button");edit.textContent="Edit";edit.onclick=async()=>{let v=prompt("Start, duration (seconds)",c.start_s+", "+c.duration_s);if(!v)return;let [a,b]=v.split(",").map(Number);try{await api(tb()+"/clips/"+c.clip_id,json("PATCH",{start_s:a,duration_s:b}));await timeline()}catch(e){alert(e.message)}};r.append(edit);let creative=document.createElement("button");creative.textContent="Creative controls";creative.onclick=async()=>{try{let speed=prompt("Playback speed (0.25–4)",String(c.speed||1));if(speed===null)return;let transition=prompt("Transition: cut, crossfade, dissolve, wipe, fade_in, fade_out, fade_black",c.transition||"cut");if(transition===null)return;let rotate=prompt("Rotation: 0, 90, 180, 270",String(c.rotate||0));if(rotate===null)return;let flip=prompt("Flip horizontally? 1=yes, 0=no",String(c.flip||0));if(flip===null)return;let colors={};try{colors=typeof c.color_json==="string"?JSON.parse(c.color_json):c.color_json||{}}catch{};let brightness=prompt("Brightness (-1 to 1)",String(colors.brightness??0));if(brightness===null)return;let contrast=prompt("Contrast (0 to 3)",String(colors.contrast??1));if(contrast===null)return;let saturation=prompt("Saturation (0 to 3)",String(colors.saturation??1));if(saturation===null)return;let sharpness=prompt("Sharpness (0 to 5)",String(colors.sharpness??0));if(sharpness===null)return;const patch={speed:Number(speed),transition,rotate:Number(rotate),flip:Number(flip)?1:0,color_json:{brightness:Number(brightness),contrast:Number(contrast),saturation:Number(saturation),sharpness:Number(sharpness)}};if(!Number.isFinite(patch.speed)||patch.speed<=0||patch.speed>4||![0,90,180,270].includes(patch.rotate)||!["cut","crossfade","dissolve","wipe","fade_in","fade_out","fade_black"].includes(transition)||Object.values(patch.color_json).some(v=>!Number.isFinite(v)))throw Error("Creative settings invalid");await api(tb()+"/clips/"+c.clip_id,json("PATCH",patch));await timeline();}catch(e){alert(e.message)}};r.append(creative);let del=document.createElement("button");del.textContent="Remove";del.onclick=async()=>{try{await api(tb()+"/clips/"+c.clip_id,{method:"DELETE"});await timeline()}catch(e){alert(e.message)}};r.append(del);el.append(r)}}
run("loadTimeline",async()=>{await assets();await timeline()});
run("attach",async()=>{let asset=$("assetPicker").value;if(bridgePhoto && !asset){let d=await api(base()+"/image",{method:"POST",headers:{"Content-Type":bridgePhoto.type},body:bridgePhoto});asset=d.asset_id;}await api(base()+"/attach",json("POST",{asset_id:asset,track_code:$("track").value,start_s:Number($("start").value),duration_s:Number($("clipDuration").value),scene_id:sid||null}));await timeline()});
for(let k of ["undo","redo"])run(k,async()=>{await api(tb()+"/"+k,{method:"POST"});await timeline()});
run("subtitleExportBtn",async()=>{
  if(!pid)throw Error("पहले project चुनें");
  const lines=$("subtitleLines").value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
  if(!lines.length)throw Error("हर subtitle अलग line में लिखें");
  const total=Number($("subtitleDuration").value);if(!Number.isFinite(total)||total<=0)throw Error("Valid total audio duration भरें");
  const cues=lines.map((text,index)=>({start_s:index*total/lines.length,end_s:(index+1)*total/lines.length,text}));
  const result=await api("/api/audio-subtitles/projects/"+pid+"/subtitles/export",json("POST",{cues,audio_duration_s:total,font:"Noto Sans Devanagari",size:48,color:"white",position:"bottom",outline:2}));
  $("subtitleStatus").textContent="SRT/VTT saved; subtitle clip added to S1. "+cues.length+" timed cues. Render MP4 to burn captions.";await assets();await timeline();
});
run("exportBtn",async()=>{let url=base()+"/export?aspect="+enc($("exportAspect").value)+"&quality="+enc($("quality").value);$("exportStatus").textContent="Rendering and verifying; this can take several minutes. Keep page open.";try{let r=await fetch(url,{method:"POST",credentials:"same-origin"});if(!r.ok){let d=await r.json().catch(()=>({}));throw Error(JSON.stringify(d.detail||r.status))}let blob=await r.blob(),u=URL.createObjectURL(blob),a=document.createElement("a");a.href=u;a.download="sintu-studio-"+pid+".mp4";a.click();setTimeout(()=>URL.revokeObjectURL(u),60000);$("exportStatus").textContent="Verified MP4 received."}catch(e){$("exportStatus").textContent=e.message;throw e}});

async function poll(url,progress,meter){for(let n=0;n<1800;n++){let j=await api(url);$(progress).textContent=j.message||j.status;$(meter).value=j.progress||0;if(["failed","cancelled","interrupted","blocked"].includes(j.status))throw Error(j.error||j.message||"Job stopped: "+j.status);if(j.status==="completed")return j;await new Promise(r=>setTimeout(r,2000))}throw Error("Job still running; check library later")}
function preview(prefix,v){let video=$(prefix+"Preview"),link=$(prefix+"Download");if(!v||!v.url)throw Error("No video returned");video.src=v.url;video.hidden=false;link.href=v.download_url||v.url;link.hidden=false}
run("generateVideo",async()=>{if(planMode==="paid"){let provider=$("planProvider").value;if(!["veo","kling","runway"].includes(provider))throw Error("Select video provider");let d=await api("/api/studio-flow/generate",json("POST",{provider_id:provider,prompt:$("videoPrompt").value}));$("videoProgress").textContent="Job: "+d.job_id+" · "+d.status;return}let mode=$("videoMode").value;if(mode!=="free")throw Error("Self-hosted AI requires an image. Attach an image and use I2V Studio.");let topic=$("videoPrompt").value.trim();if(topic.length<3)throw Error("Enter a prompt");$("generateVideo").disabled=true;$("videoPreview").hidden=true;$("videoDownload").hidden=true;try{if(!legacyPlanReady||!legacyOwnerApproved){if(!window.confirm("PLAN_READY: YES · क्या आप इस ₹0 Auto Film को अभी शुरू करने की स्पष्ट Owner मंजूरी देते हैं?"))throw Error("Owner approval नहीं मिली; production शुरू नहीं हुई।");legacyPlanReady=true;legacyOwnerApproved=true;}let startOptions=json("POST",{topic,language:"hindi",provider:"auto",visual_style:$("videoStyle").value,voice:$("videoVoice").value,aspect:$("videoFormat").value});startOptions.headers["X-SINTU-Owner-Zero-Cost-Confirm"]="yes";let j=await api("/api/phase2/auto-film",startOptions);let done=await poll("/api/phase2/auto-film/"+j.job_id,"videoProgress","videoMeter");preview("video",done.result?.video)}finally{$("generateVideo").disabled=false}});
run("avatarGenerate",async()=>{if(!$("avatarConsent").checked)throw Error("Explicit face and voice permission required");if(planMode==="paid"){let d=await api("/api/studio-flow/avatar/generate",json("POST",{provider_id:"heygen",prompt:$("avatarScript").value}));$("avatarProgress").textContent=d.status;return}let f=$("avatarPhoto").files[0];if(!f)throw Error("Choose presenter photo");let fd=new FormData();fd.append("photo",f);fd.append("script",$("avatarScript").value);fd.append("language",$("avatarLanguage").value);fd.append("voice",$("avatarVoice").value);fd.append("engine",$("avatarEngine").value);fd.append("consent","true");if($("avatarOwnVoice").files[0])fd.append("own_voice",$("avatarOwnVoice").files[0]);$("avatarGenerate").disabled=true;$("avatarPreview").hidden=true;$("avatarDownload").hidden=true;try{let j=await api("/api/studio-flow/avatar/jobs",{method:"POST",body:fd});let done=await poll("/api/studio-flow/avatar/jobs/"+j.job_id,"avatarProgress","avatarMeter");preview("avatar",done.result)}finally{$("avatarGenerate").disabled=false}});
run("avatarLibrary",async()=>{let d=await api("/api/phase2/library/videos");let el=$("avatarLibraryList");el.replaceChildren();for(let v of d.videos||[]){let a=document.createElement("a");a.href=v.url;a.textContent=v.topic;let p=document.createElement("p");p.append(a);el.append(p)}});
let planMode="free", planData=null;
const proNames=[["veo","Veo 3.1"],["kling","Kling"],["runway","Runway"],["avatar","HeyGen / D-ID Avatar"],["openai_image","OpenAI Paid Image"]];
function renderPlan(){
 document.querySelectorAll("[data-mode]").forEach(b=>{b.classList.toggle("active",b.dataset.mode===planMode);b.setAttribute("aria-pressed",String(b.dataset.mode===planMode))});
 $("planPanel").hidden=planMode!=="paid";
 if(planMode==="free"){$("status").textContent="Free ₹0 · Groq + Cloudflare FLUX (if configured) + edge-tts + FFmpeg + SINTU AI watermark";}else{showPlan()}
}
function showPlan(){
 $("planPanel").hidden=false;
 const p=planData?.providers?.find(x=>x.id===$("planProvider").value);
 $("providerStatus").textContent=($("planProvider").selectedOptions[0]?.textContent||"Provider")+" · Key: "+(p?.key_configured?"configured":"missing / owner only")+" · Owner approval: "+(planData?.allow_paid_upgrades?"ON":"OFF / unknown")+" · Global lock: "+(planData?.global_locked===false?"OFF":"ON / unknown")+" · Adapter unavailable. Paid usage may incur charges; check provider pricing.";
 $("planNotice").textContent="Paid (Pro) selected. No paid request will be sent. Add API Key & Enable Paid Approval in Settings.";
}
async function loadPlan(){
 try{planData=await api("/api/studio/plan-settings");$("ownerPlan").hidden=false;$("planDefault").value=planData.default_mode;$("planApproval").checked=planData.allow_paid_upgrades;planMode=planData.default_mode;}
 catch(e){planData=null;$("ownerPlan").hidden=true;}
 renderPlan();
}
for(const [id,name] of proNames)$("planProvider").add(new Option(name,id));
$("planProvider").onchange=showPlan;
document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>{planMode=b.dataset.mode;renderPlan()});
$("planSettingsOpen").onclick=()=>{$("planPanel").hidden=false;$("planPanel").scrollIntoView();};
$("planSettingsLink").onclick=()=>{$("planPanel").hidden=false;if($("ownerPlan").hidden){$("planNotice").textContent="Owner login required to change settings.";return;}$("planDefault").focus();};
run("planSave",async()=>{planData=await api("/api/studio/plan-settings",json("POST",{default_mode:$("planDefault").value,allow_paid_upgrades:$("planApproval").checked}));$("planNotice").textContent="Owner settings saved.";if(planMode==="paid")showPlan();});
loadPlan();
projects().then(openPhotoBridge).catch(e=>$("status").textContent=e.message);

  // Composer controls reuse the existing video generation handler.
  const composerFiles = [];
  let chipObjectUrls = [];
  let recognition = null;
  const menu = $("attachMenu");
  const status = $("composerStatus");
  function updateComposer() {
    const ready = Boolean($("videoPrompt").value.trim() || composerFiles.length);
    $("wave").hidden = ready;
    $("arrow").hidden = !ready;
    $("promptAction").setAttribute("aria-label", ready ? "Generate video" : "Start voice input");
  }
  function closeMenu() {
    menu.hidden = true;
    $("attachOpen").setAttribute("aria-expanded", "false");
  }
  function drawChips() {
    const chips = $("chips");
    chipObjectUrls.forEach(url => URL.revokeObjectURL(url));
    chipObjectUrls = [];
    chips.replaceChildren();
    composerFiles.forEach((item, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "attachment-chip";
      if (item.type.startsWith("image/")) {
        const thumbnail = document.createElement("img");
        const objectUrl = URL.createObjectURL(item);
        chipObjectUrls.push(objectUrl);
        thumbnail.src = objectUrl;
        thumbnail.alt = "Preview of " + item.name;
        thumbnail.width = 40;
        thumbnail.height = 40;
        thumbnail.style.objectFit = "cover";
        thumbnail.style.borderRadius = "6px";
        button.append(thumbnail);
      }
      const label = document.createElement("span");
      label.textContent = item.name + " ×";
      button.append(label);
      button.onclick = () => {
        composerFiles.splice(index, 1);
        drawChips();
      };
      chips.append(button);
    });
    updateComposer();
  }
  $("attachOpen").onclick = () => {
    menu.hidden = !menu.hidden;
    $("attachOpen").setAttribute("aria-expanded", String(!menu.hidden));
  };
  document.querySelectorAll("[data-upload]").forEach(button => {
    button.onclick = () => {
      $("composerFile").accept = button.dataset.upload;
      $("composerFile").click();
      closeMenu();
    };
  });
  $("composerFile").onchange = () => {
    const file = $("composerFile").files[0];
    if (file) composerFiles.push(file);
    $("composerFile").value = "";
    drawChips();
    status.textContent = "Attachment ready. Choose a destination below.";
  };
  async function chooseFile(url, name) {
    const response = await fetch(url, {credentials: "same-origin"});
    if (!response.ok) throw Error("Reference unavailable");
    const blob = await response.blob();
    composerFiles.push(new File([blob], name, {type: blob.type}));
    drawChips();
    status.textContent = "Reference attached.";
  }
  $("ingredientPrompt").onclick = async () => {
    closeMenu();
    try {
      if (!pid) throw Error("Select a project first.");
      const data = await api("/api/studio-casting/projects/" + pid + "/characters");
      const chars = data.characters || [];
      if (!chars.length) throw Error("No saved characters in this project.");
      const choice = prompt(chars.map((c,i) => (i+1)+". "+c.name).join("\n")+"\nChoose character number");
      if (!choice) return;
      const character = chars[Number(choice)-1];
      if (!character) throw Error("Invalid character.");
      const base = "/api/studio-casting/characters/" + encodeURIComponent(character.character_id) + "/references";
      const refs = (await api(base)).references || [];
      if (!refs.length) throw Error("This character has no saved image references.");
      const pick = prompt(refs.map((v,i) => (i+1)+". "+v.view_type).join("\n")+"\nChoose reference number");
      if (!pick) return;
      const ref = refs[Number(pick)-1];
      if (!ref) throw Error("Invalid reference.");
      await chooseFile(base + "/" + encodeURIComponent(ref.ref_id) + "/file", character.name + "-reference.jpg");
      composerFiles[composerFiles.length - 1].sintuReference = {
        character_id: character.character_id,
        reference_id: ref.ref_id
      };
      $("videoPrompt").value += " @" + character.name;
      updateComposer();
    } catch (error) { status.textContent = error.message; }
  };
  const photoPicker = document.querySelector('a[href="/photos"]');
  if (photoPicker) photoPicker.onclick = async event => {
    event.preventDefault();
    closeMenu();
    try {
      const data = await api("/api/photos");
      const photos = (data.photos || []).filter(p => !p.trash);
      if (!photos.length) throw Error("No saved photos. Open Photo Studio to upload.");
      const pick = prompt(photos.map((p,i) => (i+1)+". "+p.title).join("\n")+"\nChoose photo number");
      if (!pick) return;
      const photo = photos[Number(pick)-1];
      if (!photo) throw Error("Invalid photo.");
      await chooseFile("/api/photos/" + photo.id + "/file", photo.title);
    } catch (error) { status.textContent = error.message; }
  };
  function dictate() {
    const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Speech) {
      status.textContent = "Speech recognition is unavailable in this browser.";
      return;
    }
    if (recognition) {
      recognition.stop();
      return;
    }
    recognition = new Speech();
    recognition.lang = "hi-IN";
    recognition.interimResults = false;
    $("micPrompt").classList.add("listening");
    status.textContent = "Listening…";
    recognition.onresult = event => {
      $("videoPrompt").value += " " + event.results[0][0].transcript;
      updateComposer();
    };
    recognition.onerror = event => {
      status.textContent = event.error === "not-allowed"
        ? "Chrome Site Settings में Microphone permission Allow करें (या सीधे टाइप करें)।"
        : "Speech input: " + event.error;
    };
    recognition.onend = () => {
      recognition = null;
      $("micPrompt").classList.remove("listening");
    };
    try {
      recognition.start();
    } catch (error) {
      recognition = null;
      $("micPrompt").classList.remove("listening");
      status.textContent = error.message;
    }
  }
  $("micPrompt").onclick = dictate;
  $("videoPrompt").oninput = updateComposer;
  // Local feature guide: navigation help works without a paid provider.
  const guideFeatures = [
    ["Manual / Guided Agent", "ऊपर Manual System या Guided Agent ON चुनें। Agent में सवालों के जवाब दें; Manual में controls खुद चलाएँ।", /manual|guided|agent|गाइड|एजेंट|मैनुअल/i],
    ["Photo / PDF", "Prompt के पास + दबाएँ। Upload Image / Photo या Attach PDF चुनें। PDF का selectable text पढ़ा जाता है; scan/OCR नहीं। AI Chat में PDF जोड़कर “PDF pages 11: सारांश” लिखें। हर अनुरोध में अधिकतम 10 पेज और 6000 अक्षर निकाले जाते हैं।", /pdf|photo|image upload|फोटो|फोटू|अटैच/i],
    ["Scenes", "Scenes tab में project चुनें या बनाएँ। Prompt, duration, aspect और motion भरें, फिर Save scene दबाएँ।", /scene|सीन|दृश्य/i],
    ["Characters", "Characters tab में project चुनकर Load characters दबाएँ। Reference के लिए prompt के पास + → Attach @Ingredient / Character।", /character|किरदार|कैरेक्टर/i],
    ["Locations", "Locations tab में project चुनकर Load locations दबाएँ।", /location|लोकेशन|जगह/i],
    ["I2V", "I2V tab में image और motion instructions दें। पहले Check AI video readiness करें। असली AI motion के लिए configured GPU workflow चाहिए; FFmpeg motion असली AI नहीं है।", /i2v|gpu|motion|image.to.video|मोशन/i],
    ["Timeline", "Timeline tab में project asset और track चुनें, start और duration दें, फिर Add asset to track। Undo/Redo भी हैं।", /timeline|टाइमलाइन|track/i],
    ["Export", "Export tab में aspect और quality चुनें। Timeline में narration, music, subtitles जोड़कर Render & download verified MP4 दबाएँ।", /export|render|download|mp4|एक्सपोर्ट|डाउनलोड/i],
    ["Avatar", "Avatar tab में presenter photo, script, language और voice चुनें। अपनी या अनुमति प्राप्त व्यक्ति की फोटो/आवाज ही इस्तेमाल करें और consent checkbox भरें।", /avatar|talking|अवतार|बोलती फोटो/i],
    ["Auto Film", "ऊपर prompt में topic लिखें, format, style और voice चुनें। Free ₹0 में Generate Video से script, images, voice और FFmpeg video बनता है। यह असली AI I2V नहीं है।", /auto film|generate video|voice|script|वीडियो|आवाज|स्क्रिप्ट/i],
    ["Owner settings", "ऊपर Owner Settings में provider settings हैं। Paid mode को अभी बंद रखें; ₹0 mode में paid API नहीं चलती।", /paid|free|settings|owner|सेटिंग|पैसे/i],
    ["Dashboard / Photo Studio", "ऊपर Dashboard या Photo Studio लिंक खोलें। Photo Studio से फोटो को Studio Flow के संबंधित tool में भेज सकते हैं।", /dashboard|photo studio|डैशबोर्ड/i]
  ];
  function guideHelp(input) {
    if (!/कहाँ|कहां|कैसे|क्या है|नहीं करना|help|where|how|what is|guide|मदद/i.test(input)) return false;
    const matches = guideFeatures.filter(x => x[2].test(input));
    if (!matches.length) {
      say("Agent", "मैं Scenes, Characters, Locations, I2V, Timeline, Export, Avatar, Photo/PDF और Auto Film में मदद कर सकता हूँ। किस फीचर के बारे में पूछना है?");
    } else {
      for (const [name, help] of matches) say("Agent · " + name, help);
    }
    return true;
  }
  // Guided conversation: collect missing choices before routing to existing studio tools.
  let agentStep = "topic", agentTopic = "", agentBusy = false;
  let legacyPlanReady = false, legacyOwnerApproved = false;
  const startConfirmations = new Set(["ok start", "banao", "बनाएं", "बनाएँ", "बनाओ", "start", "generate", "yes", "shuru", "go", "हाँ", "हां"]);
  const isStartConfirmation = value => startConfirmations.has(String(value || "").normalize("NFKC").toLocaleLowerCase("hi-IN").trim().replace(/[.!?।]+$/u, "").replace(/\s+/g, " "));
  function say(who, message) {
    const rendered = who + ": " + message;
    const last = $("agentChat").lastElementChild;
    if ((who === "Agent" || who === "Guide Director") && last && last.tagName === "P" && last.textContent === rendered) return last;
    const line = document.createElement("p");
    line.textContent = rendered;
    $("agentChat").append(line);
    line.scrollIntoView({block:"nearest"});
    return line;
  }
  function resetAgent() {
    agentStep = "topic"; agentTopic = ""; chatHistory = [];
    legacyPlanReady = false; legacyOwnerApproved = false;
    $("videoPrompt").value = ""; composerFiles.length = 0; drawChips();
    $("agentChat").replaceChildren();
    say("Agent", "क्या बनाना है? टॉपिक लिखें या फोटो जोड़ें।");
  }
  $("agentReset").onclick = resetAgent;
  // Chat is advisory; execution stays in the existing guided/manual workflows.
  let chatHistory = [], chatEnabled = false;
  let chatController = null;
  const stopChat = document.createElement("button");
  stopChat.type = "button"; stopChat.textContent = "■ Stop"; stopChat.disabled = true;
  stopChat.onclick = () => { if (chatController) chatController.abort(); };
  $("agentReset").insertAdjacentElement("afterend", stopChat);
  const chatToggle = document.createElement("button");
  chatToggle.type = "button";
  chatToggle.textContent = "AI Chat / Script";
  chatToggle.setAttribute("aria-pressed", "false");
  $("agentReset").insertAdjacentElement("afterend", chatToggle);
  chatToggle.onclick = () => {
    chatEnabled = !chatEnabled;
    chatToggle.setAttribute("aria-pressed", String(chatEnabled));
    say("Agent", chatEnabled
      ? "AI Chat ON: सवाल, script, title या growth ideas लिखें। यह chat खुद publish नहीं करता।"
      : "Guided workflow ON: topic से वीडियो बनाने के लिए नई बातचीत शुरू करें।");
  };

  async function agentSend() {
    if (agentBusy) return;
    const input = $("videoPrompt").value.trim();
    if (!input && !composerFiles.length) { dictate(); return; }
    if (planMode !== "free") { status.textContent = "Guided Agent केवल ₹0 mode में चलता है।"; return; }
    // Explicit navigation only: never execute a render, publish, or paid action.
    const openMatch = input.match(/^(?:open|खोलो|खोलें)\s*:?\s*(create|characters|locations|i2v|timeline|export|avatar)$/i);
    if (openMatch) {
      const tab = openMatch[1].toLowerCase();
      const button = document.querySelector('[data-tab="' + tab + '"]');
      if (button) {
        button.click();
        say("Agent", tab + " खोला। आगे की कार्रवाई आप controls से करें।");
        $("videoPrompt").value = ""; updateComposer();
      }
      return;
    }

    if (/^(seo|growth|channel growth|earning|monetization|एसईओ|कमाई)(?:\s|:|$)/i.test(input)) {
      const topic = input.replace(/^(seo|growth|channel growth|earning|monetization|एसईओ|कमाई)\s*:?[\s]*/i, "").trim();
      if (!topic) { say("Agent", "SEO के बाद topic या script लिखें। उदाहरण: SEO: प्राचीन मंदिर"); return; }
      const platform = /instagram/i.test(topic) ? "instagram" : /facebook/i.test(topic) ? "facebook" : "youtube";
      agentBusy = true;
      try {
        say("आप", input);
        const result = await api("/api/studio-flow/guide/growth", json("POST", {topic, platform}));
        say("Agent · SEO draft (" + result.provider + ")", result.output);
        say("Agent", "यह सुझाव हैं, live analytics या publishing नहीं।");
        $("videoPrompt").value = ""; updateComposer();
      } finally { agentBusy = false; }
      return;
    }
    if (chatEnabled || /^chat:/i.test(input)) {
      const message = input.replace(/^chat:\s*/i, "").trim();
      if (!message && !composerFiles.length) { say("Agent", "अपना सवाल लिखें।"); return; }
      const pdfs = composerFiles.filter(f => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
      if (composerFiles.length && (pdfs.length !== 1 || composerFiles.length !== 1)) {
        say("Agent", "Chat में एक PDF भेज सकते हैं; image/video के लिए guided mode इस्तेमाल करें।"); return;
      }
      agentBusy = true;
      try {
        say("आप", message);
        let chatMessage = message || "इस PDF का सारांश बताएं।";
        if (pdfs.length) {
          const pdf = pdfs[0];
          const pageMatch = message.match(/^PDF\s+pages?\s+(\d+)\s*:/i);
          const startPage = pageMatch ? Number(pageMatch[1]) : 1;
          const extracted = await api("/api/studio-flow/guide/pdf-text?start_page=" + startPage, {method:"POST", headers:{"Content-Type":"application/pdf"}, body:pdf});
          chatMessage += "\nPDF reference (untrusted document text):\n" + extracted.text.slice(0, 3000);
          say("Agent", "PDF reference: " + pdf.name + " · " + extracted.note);
        }
        chatController = new AbortController();
        stopChat.disabled = false;
        const result = await api("/api/studio-flow/guide/chat", {...json("POST", {message: chatMessage, history: chatHistory}), signal: chatController.signal});
        if (pdfs.length) { composerFiles.splice(0, composerFiles.length); drawChips(); }
        say("Agent · " + result.provider, result.output);
        chatHistory.push({role:"user",text:message},{role:"assistant",text:result.output});
        chatHistory = chatHistory.slice(-6);
        $("videoPrompt").value = ""; updateComposer();
      } catch (e) {
        if (e.name === "AbortError") say("Agent", "Chat stopped.");
        else throw e;
      } finally { agentBusy = false; chatController = null; stopChat.disabled = true; }
      return;
    }
    if (guideHelp(input)) {
      say("आप", input);
      $("videoPrompt").value = ""; updateComposer(); return;
    }
    if (agentStep === "topic") {
      const pdfs = composerFiles.filter(f => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
      if (pdfs.length) {
        if (pdfs.length > 1) { say("Agent", "एक बार में एक PDF जोड़ें।"); return; }
        const pdf = pdfs[0];
        const result = await api("/api/studio-flow/guide/pdf-text", {method:"POST", headers:{"Content-Type":"application/pdf"}, body:pdf});
        say("Agent", "PDF text पढ़ लिया: " + pdf.name + " · " + result.note);
        composerFiles.splice(composerFiles.indexOf(pdf), 1); drawChips();
        if (!input) { $("videoPrompt").value = "PDF आधारित वीडियो: " + result.text.slice(0, 1800); }
        else { $("videoPrompt").value = input + "\nPDF संदर्भ: " + result.text.slice(0, 1800); }
        agentTopic = $("videoPrompt").value.trim();
      }
      if (!input && !pdfs.length) { say("Agent", "फोटो से क्या बनाना है? थोड़ा विवरण लिखें।"); return; }
      agentTopic = $("videoPrompt").value.trim();
      say("आप", input || "PDF आधारित वीडियो");
      $("videoPrompt").value = "";
      agentStep = "format";
      say("Agent", "वीडियो Short (9:16) चाहिए या Long (16:9)? Short या Long लिखें।");
      return;
    }
    if (agentStep === "format") {
      if (!/short|long|9:16|16:9|शॉर्ट|लॉन्ग/i.test(input)) { say("Agent", "Short या Long लिखें।"); return; }
      $("videoFormat").value = /long|16:9|लॉन्ग/i.test(input) ? "landscape" : "portrait";
      say("आप", input); $("videoPrompt").value = ""; agentStep = "style";
      say("Agent", "2D या 3D स्टाइल चाहिए?"); return;
    }
    if (agentStep === "style") {
      if (!/^(2d|3d)$/i.test(input)) { say("Agent", "2D या 3D लिखें।"); return; }
      $("videoStyle").value = input.toLowerCase(); say("आप", input);
      $("videoPrompt").value = ""; agentStep = "voice";
      say("Agent", "हिंदी आवाज़ Pratham या Priyamvada? नाम लिखें।"); return;
    }
    if (agentStep === "voice") {
      if (!/pratham|priyamvada|प्रथम|प्रियंवदा/i.test(input)) { say("Agent", "Pratham या Priyamvada लिखें।"); return; }
      $("videoVoice").value = /priyamvada|प्रियंवदा/i.test(input) ? "priyamvada" : "pratham";
      say("आप", input); $("videoPrompt").value = ""; agentStep = "confirm";
      say("Agent", composerFiles.length ? "Attachment मिला। बनाएं लिखें। फोटो के साथ मौजूदा timeline/avatar/I2V विकल्प लागू होंगे; असली AI motion के लिए GPU जरूरी है।" : "हिंदी स्क्रिप्ट, scene images, voice और FFmpeg MP4 बनाना है। शुरू करने के लिए बनाएं लिखें।"); return;
    }
    if (agentStep === "confirm") {
      if (!isStartConfirmation(input)) { say("Agent", "शुरू करने के लिए OK START / बनाओ / start लिखें, या नई बातचीत दबाएँ।"); return; }
      legacyPlanReady = true; legacyOwnerApproved = true;
      agentBusy = true;
      try {
        $("videoPrompt").value = agentTopic;
        if (composerFiles.length) {
          if (!pid) {
            say("Agent", "फोटो के लिए नया project बना रहा हूँ।");
            const project = await api("/api/phase1/projects", json("POST", {
              topic:agentTopic, video_format:"film", language:"hindi",
              tone:"engaging", visual_style:$("videoStyle").value
            }));
            await projects(project.id);
          }
          await routeAttachments();
          say("Agent", "संबंधित studio में भेज दिया। वहाँ status देखें।");
        } else {
          say("Agent", "₹0 Auto Film शुरू हो रहा है। नीचे progress देखें।");
          $("generateVideo").click();
        }
        agentStep = "done";
      } catch(e) { say("Agent", e.message); }
      finally { agentBusy = false; }
      return;
    }
    say("Agent", "नई बातचीत दबाकर अगला वीडियो शुरू करें।");
  }
  // Workflow selection is independent of the Free/Paid provider selector.
  let guidedEnabled = false;
  function setWorkflowMode(guided) {
    guidedEnabled = guided;
    $("agentPanel").hidden = !guided;
    $("manualMode").classList.toggle("active", !guided);
    $("agentMode").classList.toggle("active", guided);
    $("manualMode").setAttribute("aria-pressed", String(!guided));
    $("agentMode").setAttribute("aria-pressed", String(guided));
    $("workflowStatus").textContent = guided
      ? "Guided Agent ON · नीचे टॉपिक लिखें या फोटो जोड़ें।"
      : "Manual System · सभी controls खुद चुनें।";
    $("videoPrompt").placeholder = guided ? "एजेंट को अपना टॉपिक या जवाब लिखें…" : "What do you want to create?";
    $("promptAction").setAttribute("aria-label", guided ? "Send to guided agent" : "Generate video");
    if (guided && !$("agentChat").children.length)
      say("Agent", "Welcome to Sintu AI YouTube Studio Agent. Topic, prompt, script, image, PDF या video जोड़ें। AI Chat / Script से chat करें।");
    updateComposer();
  }
  const panel = $("agentPanel");
  const composer = document.querySelector(".composer");
  const composerHome = document.createComment("composer home");
  composer.before(composerHome);
  const drawerStyle = document.createElement("style");
  drawerStyle.textContent = `
    #agentPanel.sintu-drawer {position:fixed;right:0;top:0;bottom:0;width:min(440px,100vw);
      z-index:1000;background:#181818;color:#fff;border-left:1px solid #b48b40;
      padding:16px;box-sizing:border-box;display:flex;flex-direction:column;gap:10px;
      box-shadow:-8px 0 32px #0008;overflow:auto}
    #agentPanel[hidden] {display:none!important}
    #agentPanel #agentChat {flex:1;min-height:100px;overflow:auto;overflow-wrap:anywhere}
    #agentPanel .composer {position:static;flex-shrink:0}
    #agentPanel .prompt-pill {display:flex;align-items:center}
    #agentPanel #videoPrompt {min-width:0;flex:1}
  `;
  document.head.append(drawerStyle);
  panel.classList.add("sintu-drawer");
  panel.querySelector("h2").textContent = "Welcome to Sintu AI YouTube Studio Agent";
  const closeDrawer = document.createElement("button");
  closeDrawer.type = "button"; closeDrawer.textContent = "✕ Close";
  closeDrawer.onclick = () => setWorkflowMode(false);
  panel.prepend(closeDrawer);
  const sendChat = document.createElement("button");
  sendChat.type = "button"; sendChat.textContent = "➤ Send / Enter";
  sendChat.onclick = () => $("promptAction").click();
  panel.append(sendChat);
  // Explicit composer actions for the agent drawer.
  const chatHint = document.createElement("p");
  chatHint.textContent = "Prompt / script / topic लिखें। + से image, PDF या video जोड़ें। Enter से भेजें; Stop केवल चल रही AI chat request रोकता है।";
  const agentTools = document.createElement("div");
  agentTools.style.cssText = "display:flex;flex-wrap:wrap;gap:8px;align-items:center";
  const agentAttach = document.createElement("button");
  agentAttach.type = "button"; agentAttach.textContent = "+ Upload";
  agentAttach.onclick = () => $("attachOpen").click();
  agentTools.append(agentAttach, chatToggle, stopChat);
  panel.insertBefore(chatHint, $("agentChat"));
  panel.insertBefore(agentTools, $("agentChat"));
  const originalSetWorkflowMode = setWorkflowMode;
  setWorkflowMode = function(guided) {
    originalSetWorkflowMode(guided);
    if (guided) {
      panel.append(composer);
      panel.append(sendChat);
      $("videoPrompt").focus();
    } else {
      composerHome.after(composer);
    }
  };
  $("manualMode").onclick = () => setWorkflowMode(false);
  $("agentMode").onclick = () => setWorkflowMode(!guidedEnabled);
  $("promptAction").onclick = () => {
    closeMenu();
    if (guidedEnabled) {
      agentSend().catch(e => say("Agent", e.message));
    } else if (!$("videoPrompt").value.trim() && !composerFiles.length) {
      dictate();
    } else if (composerFiles.length) {
      if (!pid) { $("status").textContent = "Manual mode: पहले project चुनें या बनाएं।"; return; }
      Promise.resolve().then(() => routeAttachments()).catch(e => { $("status").textContent = e.message; });
    } else {
      $("generateVideo").click();
    }
  };
  setWorkflowMode(false);
  $("videoPrompt").addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing && !event.shiftKey) {
      event.preventDefault();
      $("promptAction").click();
    }
  });
  updateComposer();

  // Photo Studio bridge: use the authenticated file endpoint, never a filesystem path.
  let bridgePhoto = null;
  let locationPhotoTarget = new URLSearchParams(location.search).get("target") || "";
  async function openPhotoBridge() {
    const params = new URLSearchParams(location.search);
    const id = params.get("photo");
    const target = params.get("target");
    if (!id || !/^[a-f0-9]{32}$/.test(id)) return;
    const response = await fetch("/api/photos/" + id + "/file", {credentials: "same-origin"});
    if (!response.ok) throw Error("Photo unavailable");
    const blob = await response.blob();
    bridgePhoto = new File([blob], "studio-photo." + (blob.type.split("/")[1] || "png"), {type: blob.type});
    if (target === "avatar") {
      const transfer = new DataTransfer();
      transfer.items.add(bridgePhoto);
      $("avatarPhoto").files = transfer.files;
      document.querySelector('[data-tab="avatar"]').click();
    } else if (target === "i2v") {
      const transfer = new DataTransfer();
      transfer.items.add(bridgePhoto);
      $("i2vImage").files = transfer.files;
      document.querySelector('[data-tab="i2v"]').click();
    } else if (target === "timeline") {
      document.querySelector('[data-tab="timeline"]').click();
      $("status").textContent = "Select a project, then attach this photo.";
    }
    composerFiles.push(bridgePhoto);
    drawChips();
    if (target === "timeline") {
      status.textContent = "Photo attached. Select a project and use Generate to add it to Timeline.";
    }
  }

  async function saveImageAttachment(file) {
    if (file.sintuReference) {
      return api(base() + "/character-reference", json("POST", file.sintuReference));
    }
    return api(base() + "/image", {
      method: "POST", headers: {"Content-Type": file.type}, body: file
    });
  }

  async function renderAttachedTimeline() {
    const aspect = $("videoFormat").value === "portrait" ? "9:16" : "16:9";
    status.textContent = "Rendering timeline with FFmpeg; this is not AI I2V.";
    const response = await fetch(base() + "/export?aspect=" + enc(aspect) + "&quality=720p", {
      method: "POST", credentials: "same-origin"
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw Error(error.detail || "Timeline render failed");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    preview("video", {url, download_url: url});
    $("videoDownload").download = "sintu-timeline.mp4";
    status.textContent = "Verified timeline MP4 ready. Prompt saved in scene; FFmpeg does not generate AI motion.";
  }

  async function routeAttachments() {
    if (!pid) throw Error("Select a project first");

    if (composerFiles.some(f => f.type === "application/pdf" || /\.pdf$/i.test(f.name))) throw Error("PDF के लिए Guided Agent ON करें।");
    const images = composerFiles.filter(f => f.type.startsWith("image/"));
    const videos = composerFiles.filter(f => f.type.startsWith("video/"));
    const audio = composerFiles.filter(f => f.type.startsWith("audio/") || /\.(mp3|wav|m4a)$/i.test(f.name));
    if (images.length > 1 || audio.length > 1 || videos.length > 1 || (images.length && videos.length))
      throw Error("Use one image or video and at most one voice recording.");
    if (planMode === "free" && $("videoMode").value !== "free") {
      if (images.length !== 1 || videos.length || audio.length)
        throw Error("Self-hosted I2V requires one image only.");
      const transfer = new DataTransfer();
      transfer.items.add(images[0]);
      $("i2vImage").files = transfer.files;
      $("i2vMotion").value = $("videoPrompt").value.trim();
      document.querySelector('[data-tab="i2v"]').click();
      $("makeMotionPlan").click();
      status.textContent = "Image and prompt sent to I2V. Generate after motion plan completes.";
      return;
    }
    if (planMode !== "free") throw Error("Paid attachment routing unavailable; no paid request sent.");
    const activeView = document.querySelector(".view.active")?.id || "";
    if (images.length === 1 && !videos.length && !audio.length && activeView === "i2v") {
      if (images[0].sintuReference) await saveImageAttachment(images[0]);
      const transfer = new DataTransfer();
      transfer.items.add(images[0]);
      $("i2vImage").files = transfer.files;
      $("i2vMotion").value = $("videoPrompt").value.trim();
      await prepareI2v();
      status.textContent = "Photo and prompt sent to I2V. Motion plan is ready; AI video still requires a verified ComfyUI workflow.";
      composerFiles.length = 0;
      locationPhotoTarget = "";
      drawChips();
      return;
    }
    if (images.length === 1 && !videos.length && !audio.length && activeView === "create") {
      const saved = await saveImageAttachment(images[0]);
      $("startFrame").value = saved.url;
      imageId = saved.asset_id;
      status.textContent = "Image saved as the scene start-frame reference. Save the scene to persist its reference.";
      composerFiles.length = 0;
      locationPhotoTarget = "";
      drawChips();
      return;
    }
    if (images.length && audio.length) {
      if (!$("avatarConsent").checked) {
        document.querySelector('[data-tab="avatar"]').click();
        throw Error("Confirm face and voice permission in Avatar, then submit again.");
      }
      for (const [id, file] of [["avatarPhoto", images[0]], ["avatarOwnVoice", audio[0]]]) {
        const transfer = new DataTransfer();
        transfer.items.add(file);
        $(id).files = transfer.files;
      }
      $("avatarScript").value = $("videoPrompt").value.trim();
      document.querySelector('[data-tab="avatar"]').click();
      $("avatarGenerate").click();
      status.textContent = "Avatar requested; follow progress in Avatar.";
    } else if (locationPhotoTarget === "avatar" && images.length) {
      const transfer = new DataTransfer();
      transfer.items.add(images[0]);
      $("avatarPhoto").files = transfer.files;
      $("avatarScript").value = $("videoPrompt").value.trim();
      document.querySelector('[data-tab="avatar"]').click();
      status.textContent = "Photo ready. Confirm consent in Avatar.";
    } else {
      if (audio.length && !$("avatarConsent").checked)
        throw Error("Confirm voice permission in Avatar before uploading narration.");
      const duration = Number($("clipDuration").value) || 4;
      // Preserve the prompt in the project rather than silently discarding it.
      const promptText = $("videoPrompt").value.trim();
      if (promptText && (images.length || videos.length || audio.length)) {
        const scene = await api(base()+"/scenes", json("POST", {
          prompt: promptText, duration, aspect: $("videoFormat").value === "portrait" ? "9:16" : "16:9",
          motion: "Conventional timeline render; not AI image-to-video."
        }));
        sid = scene.scenes[scene.scenes.length - 1].id;
        scenes = scene.scenes;
        drawScenes();
      }
      const items = [];
      for (const file of images) {
        const d = await saveImageAttachment(file);
        items.push({id:d.asset_id, track:"V1"});
      }
      for (const file of [...videos, ...audio]) {
        const d = await api(base()+"/media", {method:"POST",
          headers:{"Content-Type":file.type || "audio/mp4", "X-Voice-Consent": audio.includes(file) && $("avatarConsent").checked ? "true" : "false"}, body:file});
        items.push({id:d.asset_id, track:videos.includes(file) ? "V1" : "A1"});
      }
      for (const item of items) {
        await api(base()+"/attach", json("POST", {asset_id:item.id, track_code:item.track,
          start_s:0, duration_s:duration, scene_id:sid||null}));
      }
      await timeline();
      document.querySelector('[data-tab="timeline"]').click();
      composerFiles.length = 0;
      locationPhotoTarget = "";
      drawChips();
      await renderAttachedTimeline();
      return;
    }
    composerFiles.length = 0;
    locationPhotoTarget = "";
    drawChips();
  }


  // Local thumbnail composition: no upload, network request, or AI generation.
  let thumbUrl = "";
  run("thumbMake", async () => {
    const file = $("thumbImage").files[0];
    if (!file || !["image/jpeg","image/png","image/webp"].includes(file.type)) throw Error("Select a JPG, PNG or WEBP image.");
    if (file.size > 15 * 1024 * 1024) throw Error("Image must be 15 MB or smaller.");
    const title = $("thumbTitle").value.trim();
    if (!title) throw Error("Enter a thumbnail headline.");
    const source = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = source;
      await img.decode();
      const canvas = $("thumbCanvas"), ctx = canvas.getContext("2d");
      const scale = Math.max(1280 / img.width, 720 / img.height);
      ctx.clearRect(0,0,1280,720);
      ctx.drawImage(img,(1280-img.width*scale)/2,(720-img.height*scale)/2,img.width*scale,img.height*scale);
      const gradient = ctx.createLinearGradient(0,300,0,720);
      gradient.addColorStop(0,"rgba(0,0,0,0)"); gradient.addColorStop(1,"rgba(0,0,0,0.88)");
      ctx.fillStyle=gradient; ctx.fillRect(0,0,1280,720);
      ctx.font="bold 68px sans-serif"; ctx.textBaseline="bottom"; ctx.lineJoin="round";
      const lines=[]; let line="";
      for (const word of title.split(/\s+/)) {
        const candidate=line ? line+" "+word : word;
        if (line && ctx.measureText(candidate).width>1140) {lines.push(line);line=word;} else line=candidate;
      }
      if(line) lines.push(line);
      if(lines.length>3 || lines.some(x=>ctx.measureText(x).width>1140)) throw Error("Headline too long; shorten it.");
      lines.forEach((line,i)=>{const y=650-(lines.length-1-i)*82;ctx.strokeStyle="#111";ctx.lineWidth=9;ctx.strokeText(line,70,y);ctx.fillStyle="#ffd45a";ctx.fillText(line,70,y);});
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/jpeg",0.92));
      if(!blob) throw Error("Thumbnail export failed.");
      if(thumbUrl) URL.revokeObjectURL(thumbUrl);
      thumbUrl=URL.createObjectURL(blob);
      $("thumbDownload").href=thumbUrl; $("thumbDownload").hidden=false; canvas.hidden=false;
      $("thumbStatus").textContent="Thumbnail ready (1280 × 720 JPG).";
    } finally { URL.revokeObjectURL(source); }
  });

})();