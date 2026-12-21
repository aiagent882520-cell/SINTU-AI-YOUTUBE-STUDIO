const $=id=>document.getElementById(id);let current=null;let providerState=null;let chatgptFreeRemaining=Number(localStorage.getItem("sintu_chatgpt_free_remaining")||0);let pendingChatGPTScene=null;const chatgptFreeCompleted=new Set();
async function api(url,options={}){let r;try{r=await fetch(url,{cache:"no-store",...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});}catch(e){throw new Error("Network error: "+(e?.message||"server से संपर्क नहीं हुआ"));}const raw=await r.text().catch(()=> "");let d=null;try{d=raw?JSON.parse(raw):{};}catch(e){const preview=raw.replace(/\\s+/g," ").slice(0,240);throw new Error("HTTP "+r.status+" पर non-JSON response ("+(r.headers.get("content-type")||"unknown content-type")+"): "+(preview||"खाली response"));}if(!r.ok){const detail=d?.detail??d?.message??raw??"कोई server detail नहीं";throw new Error("HTTP "+r.status+": "+(typeof detail==="string"?detail:JSON.stringify(detail)));}if(!d||typeof d!=="object")throw new Error("Server ने valid JSON object नहीं लौटाया (HTTP "+r.status+").");return d;}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
async function copyText(text){try{await navigator.clipboard.writeText(text);return true;}catch(e){const box=document.createElement("textarea");box.value=text;document.body.appendChild(box);box.select();const ok=document.execCommand("copy");box.remove();return ok;}}
function updateChatGPTFreeProgress(){const total=current?.scenes?.length||0;const completed=chatgptFreeCompleted.size;$("chatgptFreeProgress").textContent=total?completed+" / "+total+" scenes में ChatGPT images import हुईं · "+Math.max(0,total-completed)+" बाकी":"Project लोड करें।";$("chatgptFreeRemaining").value=String(chatgptFreeRemaining);document.querySelectorAll("[data-chatgpt-scene]").forEach(button=>{button.disabled=chatgptFreeRemaining<=0||chatgptFreeCompleted.has(Number(button.dataset.chatgptScene));});}
function renderSceneCards(){
  if(!current)return;
  const prompts=Array.isArray(current.storyboard_prompts)?current.storyboard_prompts:[];
  $("sceneCards").innerHTML=current.scenes.map((scene,i)=>{
    const number=scene.scene??(i+1);
    const promptRecord=prompts.find(p=>String(p.scene)===String(number))||{};
    const narration=scene.dialogue_or_narration||scene.narration||"";
    const prompt=scene.image_prompt||scene.visual_prompt||promptRecord.prompt||scene.visual_description||"English visual prompt अभी उपलब्ध नहीं है।";
    const fact=scene.fact_check||{};const factStatus=["verified","uncertain","disputed"].includes(fact.verification_status)?fact.verification_status:"uncertain";const factLabel=factStatus==="verified"?"FACTS VERIFIED":factStatus==="disputed"?"FACTS DISPUTED":"FACT CHECK PENDING";
    return '<article class="result-card scene-card"><h3>Scene '+(i+1)+' · '+esc(scene.purpose||"Visual")+'</h3><small class="fact-check-badge fact-'+factStatus+'">'+factLabel+' · '+(fact.source_urls||[]).length+' sources</small><p class="hint">'+esc(fact.archival_disclaimer||"Generated visuals are illustrative, not archival footage.")+'</p><p><strong>Hindi Voice / Narration:</strong> '+esc(narration)+'</p><p><strong>English Image Prompt:</strong> '+esc(prompt)+'</p><button type="button" data-chatgpt-scene="'+(i+1)+'">ChatGPT Free में Prompt खोलें</button><button type="button" data-copy-scene="'+(i+1)+'">Copy Prompt for ChatGPT / Gemini</button><button type="button" data-open-upload="'+(i+1)+'">Upload Scene Image</button><input hidden type="file" accept="image/png,image/jpeg,image/webp" data-upload-scene="'+(i+1)+'"><small>JPG / PNG / WEBP · अधिकतम 15 MB</small></article>';
  }).join("");
  updateChatGPTFreeProgress();
}
async function loadProjects(){const d=await api("/api/phase2/projects");$("projectSelect").innerHTML='<option value="">प्रोजेक्ट चुनें…</option>'+d.projects.filter(p=>p.id).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.topic)+' · '+esc(p.updated_at||"")+'</option>').join("");}
async function loadSavedImages(){if(!current)return [];const d=await api("/api/phase2/projects/"+current.id+"/assets");$("imageResults").innerHTML=(d.images||[]).map(a=>'<article class="result-card"><h3>Scene '+a.scene+' · Saved image</h3><img loading="lazy" src="'+esc(a.url)+'" alt="Saved scene image"><a href="'+esc(a.download_url)+'">Image डाउनलोड</a><small>'+esc(a.provider)+'</small></article>').join("");return d.images||[];}

async function selectProject(id){if(!id)throw new Error("पहले Phase 1 प्रोजेक्ट चुनें।");current=await api("/api/phase2/projects/"+id);try{const facts=await api("/api/studio-casting/projects/"+id+"/scenes/fact-check");current.scenes=current.scenes.map((scene,i)=>({...scene,fact_check:facts.scenes[String(scene.scene??(i+1))]||{verification_status:"uncertain",source_urls:[],archival_disclaimer:"Generated visuals are illustrative, not archival footage."}}));}catch(e){}window.sintuPhase2Project=current;document.dispatchEvent(new CustomEvent("sintu:phase2-project-loaded",{detail:{id:current.id}}));if($("reviewGateConfirmed"))$("reviewGateConfirmed").checked=false;chatgptFreeCompleted.clear();try{JSON.parse(localStorage.getItem("sintu_chatgpt_free_completed_"+id)||"[]").forEach(n=>chatgptFreeCompleted.add(Number(n)));}catch(e){}$("autoProduce").textContent="1-Click Auto: Voice + Images (₹0) · "+current.scenes.length+" Scenes";$("autoProduce").disabled=!$("reviewGateConfirmed")?.checked;$("projectAutoPanel").hidden=false;$("finalRenderPanel").hidden=false;$("standaloneVoicePanel").hidden=true;$("standaloneImagePanel").hidden=true;$("voicePanel").hidden=false;$("imagePanel").hidden=false;$("phase2VisualStyle").value=current.visual_style||"2d";$("projectAutoSummary").textContent="“"+current.topic+"” · "+current.scenes.length+" scenes · "+($("phase2VisualStyle").value==="3d"?"3D CGI":"2D cinematic")+" style · research source "+(current.research?.sources?.length||0)+"; हर scene की narration और visual prompt Phase 1 से लोड हुई।";$("projectInfo").hidden=false;const scriptText=typeof current.script==="string"?current.script:JSON.stringify(current.script??"",null,2);$("projectInfo").innerHTML="<strong>"+esc(current.topic)+"</strong><p>"+current.scenes.length+" scenes · "+current.character_bible.length+" characters</p><details><summary>Phase 1 Script (पहले से लोड)</summary><pre>"+esc(scriptText)+"</pre></details>";$("projectNotice").textContent="Phase 1 का पूरा scene package Phase 2 में लोड हो गया।";renderSceneCards();const images=await loadSavedImages();document.dispatchEvent(new CustomEvent("sintu:phase2-project-loaded",{detail:{id:current.id,topic:current.topic,scenes:current.scenes,images,audio:d.audio||[],subtitles:d.subtitles||[]}}));}

async function loadSavedVideoLibrary(){
  const box=$("videoLibraryItems"),notice=$("videoLibraryNotice");
  if(!box||!notice)return;
  try{
    const data=await api("/api/phase2/library/videos");
    box.innerHTML=data.videos.map(v=>'<article class="result-card"><h3>'+esc(v.topic)+'</h3><video controls playsinline preload="metadata" style="width:100%;max-height:55vh;background:#000" src="'+esc(v.url)+'"></video><p>'+esc(v.created_at)+' · '+esc(v.visual_style||"2d").toUpperCase()+' · '+esc(Number(v.duration_seconds||0).toFixed(1))+' sec · '+esc(v.aspect||"")+'</p><a href="'+esc(v.download_url)+'" download>MP4 Download</a> <button type="button" data-delete-video="'+esc(v.asset_id)+'">Delete</button></article>').join("")||'<p class="hint">अभी कोई MP4 सेव नहीं है।</p>';
    notice.textContent=data.count+" वीडियो · SQLite + data/videos/";
  }catch(e){notice.textContent="Video Library नहीं खुली: "+e.message;}
}
$("refreshVideoLibrary")?.addEventListener("click",loadSavedVideoLibrary);
$("videoLibraryItems")?.addEventListener("click",async event=>{
  const button=event.target.closest("[data-delete-video]");
  if(!button)return;
  if(!confirm("यह MP4 स्थायी रूप से हटाएँ?"))return;
  button.disabled=true;
  try{await api("/api/phase2/library/videos/"+encodeURIComponent(button.dataset.deleteVideo),{method:"DELETE"});await loadSavedVideoLibrary();}
  catch(e){$("videoLibraryNotice").textContent="Delete असफल: "+e.message;button.disabled=false;}
});
$("reviewGateConfirmed")?.addEventListener("change",()=>{$("autoProduce").disabled=!$("reviewGateConfirmed").checked;});
function showStandaloneImage(data){$("standaloneImageResults").innerHTML='<article class="result-card"><h3>'+esc(data.provider||"Image")+'</h3><img loading="lazy" src="'+esc(data.url)+'" alt="Standalone image"><a href="'+esc(data.download_url)+'">Image डाउनलोड</a><small>'+esc(data.notice||"")+'</small></article>';}
$("makeStandaloneVoice").addEventListener("click",async()=>{const b=$("makeStandaloneVoice"),text=$("standaloneDialogue").value.trim();if(!text){$("standaloneVoiceNotice").textContent="पहले हिंदी Dialogue / Narration लिखें।";return;}b.disabled=true;$("standaloneVoiceNotice").textContent="Hindi MP3 और SRT बन रहे हैं…";$("standaloneVoiceResults").innerHTML="";try{const d=await api("/api/phase2/standalone/voice",{method:"POST",body:JSON.stringify({text,voice:$("standaloneVoice").value,rate:$("standaloneRate").value})});$("standaloneVoiceResults").innerHTML=d.audio.map(a=>'<article class="result-card"><h3>'+esc(d.voice_alias)+' · MP3</h3><audio controls preload="none" src="'+esc(a.url)+'"></audio><a href="'+esc(a.download_url)+'">MP3 डाउनलोड</a></article>').join()+'<article class="result-card"><h3>SRT Subtitles</h3><p>'+esc(d.subtitle.timing)+'</p><a href="'+esc(d.subtitle.download_url)+'">SRT डाउनलोड</a></article>';$("standaloneVoiceNotice").textContent=d.notice;}catch(e){$("standaloneVoiceNotice").textContent="Voice error: "+e.message;}finally{b.disabled=false;}});
$("makeStandaloneImage").addEventListener("click",async()=>{const b=$("makeStandaloneImage"),provider=$("standaloneImageProvider").value;if(provider==="manual_upload"){$("standaloneImageUpload").click();return;}const prompt=$("standaloneImagePrompt").value.trim();if(!prompt){$("standaloneImageNotice").textContent="पहले Image Prompt लिखें।";return;}b.disabled=true;$("standaloneImageNotice").textContent="Image तैयार हो रही है…";try{const d=await api("/api/phase2/standalone/images/"+provider,{method:"POST",body:JSON.stringify({prompt,aspect:$("standaloneAspect").value})});showStandaloneImage(d);$("standaloneImageNotice").textContent=d.notice;}catch(e){$("standaloneImageNotice").textContent="Image तैयार नहीं हुई: "+e.message;}finally{b.disabled=false;}});
$("standaloneImageUpload").addEventListener("change",async()=>{const input=$("standaloneImageUpload"),file=input.files&&input.files[0];if(!file)return;if(file.size>15*1024*1024){$("standaloneImageNotice").textContent="Image 15 MB से छोटी होनी चाहिए।";input.value="";return;}$("standaloneImageNotice").textContent="Image upload हो रही है…";try{const r=await fetch("/api/phase2/standalone/images/upload",{method:"POST",headers:{"Content-Type":file.type},body:file}),d=await r.json().catch(()=>({detail:"Upload response पढ़ा नहीं जा सका"}));if(!r.ok)throw new Error(d.detail||"Upload असफल ("+r.status+")");showStandaloneImage(d);$("standaloneImageNotice").textContent=d.notice;}catch(e){$("standaloneImageNotice").textContent="Upload error: "+e.message;}finally{input.value="";}});

$("loadProject").addEventListener("click",async()=>{try{await selectProject($("projectSelect").value);}catch(e){$("projectNotice").textContent=e.message;}});
$("chatgptFreeRemaining").addEventListener("change",()=>{const value=Number($("chatgptFreeRemaining").value);chatgptFreeRemaining=Number.isInteger(value)?Math.min(100,Math.max(0,value)):0;localStorage.setItem("sintu_chatgpt_free_remaining",String(chatgptFreeRemaining));$("chatgptFreeNotice").textContent="SINTU ने आपकी बताई हुई शेष सीमा "+chatgptFreeRemaining+" सेव की है; यह ChatGPT से सत्यापित नहीं है।";updateChatGPTFreeProgress();});
$("sceneCards").addEventListener("click",async event=>{const bridgeButton=event.target.closest("[data-chatgpt-scene]");if(bridgeButton){const n=Number(bridgeButton.dataset.chatgptScene);if(chatgptFreeRemaining<=0){$("chatgptFreeNotice").textContent="आपकी दर्ज की हुई Free limit 0 है। ChatGPT में limit reset होने पर सही शेष संख्या दर्ज करें।";return;}const tab=window.open("https://chatgpt.com/","_blank");bridgeButton.disabled=true;try{const d=await api("/api/phase2/projects/"+current.id+"/scenes/"+n+"/prompt");const copied=await copyText(d.prompt);pendingChatGPTScene=n;bridgeButton.disabled=false;$("chatgptFreeNotice").textContent="Scene "+n+" का prompt "+(copied?"clipboard में copy हुआ":"copy नहीं हो सका")+". ChatGPT tab में image बनाकर वापस आएँ और इसी scene में upload करें। Limit upload सफल होने पर ही 1 घटेगी।";if(!tab)$("chatgptFreeNotice").textContent+=" Browser ने नया tab block किया; ChatGPT manually खोलें।";}catch(e){if(tab)tab.close();$("chatgptFreeNotice").textContent="Prompt bridge error: "+e.message;bridgeButton.disabled=false;}return;}});
$("sceneCards").addEventListener("click",async event=>{const uploadButton=event.target.closest("[data-open-upload]");if(uploadButton){const n=uploadButton.dataset.openUpload;$("sceneCards").querySelector('[data-upload-scene="'+n+'"]')?.click();return;}const button=event.target.closest("[data-copy-scene]");if(!button)return;const n=button.dataset.copyScene;button.disabled=true;try{const d=await api("/api/phase2/projects/"+current.id+"/scenes/"+n+"/prompt");const ok=await copyText(d.prompt);$("imageNotice").textContent=ok?"Scene "+n+" का consistent prompt clipboard में copy हो गया।":"Clipboard अनुमति नहीं मिली; browser permission जाँचें।";}catch(e){$("imageNotice").textContent=e.message;}finally{button.disabled=false;}});
$("sceneCards").addEventListener("change",async event=>{const input=event.target.closest("[data-upload-scene]");if(!input||!input.files||!input.files[0])return;const file=input.files[0],n=input.dataset.uploadScene;if(file.size>15*1024*1024){$("imageNotice").textContent="Image 15 MB से छोटी होनी चाहिए।";input.value="";return;}$("imageNotice").textContent="Scene "+n+" की image upload हो रही है…";try{const response=await fetch("/api/phase2/projects/"+current.id+"/scenes/"+n+"/upload-image",{method:"POST",headers:{"Content-Type":file.type},body:file});const data=await response.json().catch(()=>({detail:"Upload response पढ़ा नहीं जा सका"}));if(!response.ok)throw new Error(data.detail||"Upload failed");const card=document.createElement("article");card.className="result-card";card.innerHTML='<h3>Scene '+n+' · Uploaded image</h3><img loading="lazy" src="'+esc(data.url)+'" alt="Uploaded scene image"><a href="'+esc(data.download_url)+'">Image डाउनलोड</a><small>'+esc(data.provider)+'</small>'; $("imageResults").prepend(card);if(pendingChatGPTScene===Number(n)){chatgptFreeRemaining=Math.max(0,chatgptFreeRemaining-1);chatgptFreeCompleted.add(Number(n));localStorage.setItem("sintu_chatgpt_free_remaining",String(chatgptFreeRemaining));localStorage.setItem("sintu_chatgpt_free_completed_"+current.id,JSON.stringify([...chatgptFreeCompleted]));pendingChatGPTScene=null;updateChatGPTFreeProgress();$("chatgptFreeNotice").textContent="ChatGPT image Scene "+n+" में attach हुई। दर्ज की हुई शेष limit अब "+chatgptFreeRemaining+" है।";}$("imageNotice").textContent="Image Scene "+n+" में सुरक्षित रूप से attach हो गई।";}catch(e){$("imageNotice").textContent="Upload असफल: "+e.message;}finally{input.value="";}});
$("makeVoice").addEventListener("click",async()=>{if(!current)return;const b=$("makeVoice");b.disabled=true;$("voiceNotice").textContent="Edge TTS से scene-wise audio बन रहा है…";$("audioResults").innerHTML="";try{const d=await api("/api/phase2/projects/"+current.id+"/voice",{method:"POST",body:JSON.stringify({voice:$("voice").value,rate:$("rate").value})});$("audioResults").innerHTML=d.audio.map(a=>'<article class="result-card"><h3>Scene '+a.scene+' · '+esc(a.voice_alias)+'</h3><audio controls preload="none" src="'+esc(a.url)+'"></audio><a href="'+esc(a.download_url)+'">Audio डाउनलोड</a><small>'+esc(a.duration_seconds)+' sec · '+esc(a.duration_method)+'</small></article>').join("")+'<article class="result-card"><h3>SRT Subtitles</h3><p>'+esc(d.subtitle.timing)+'</p><a href="'+esc(d.subtitle.download_url)+'">SRT डाउनलोड</a></article>';$("voiceNotice").textContent=d.notice;}catch(e){$("voiceNotice").textContent="Audio generation असफल: "+e.message;}finally{b.disabled=false;}});


$("renderFinalVideo").addEventListener("click",async()=>{
  const safetyChecks=[...document.querySelectorAll("#copyrightSafetyChecklist .copyright-safety-check")];
  if(safetyChecks.length!==4||safetyChecks.some(box=>!box.checked)){$("renderNotice").textContent="Final Export से पहले Copyright & Monetization Safety के सभी 4 items confirm करें।";return;}
  if(!current){$("renderNotice").textContent="पहले Phase 1 project लोड करें।";return;}
  const button=$("renderFinalVideo");button.disabled=true;
  $("renderNotice").textContent="FFmpeg सभी scene MP3, images और SRT को जोड़कर MP4 बना रहा है। फोन पर कई मिनट लग सकते हैं…";
  $("renderPreview").hidden=true;$("renderPreview").innerHTML="";
  try{
    const savedWorkspace=(()=>{try{return JSON.parse(localStorage.getItem("sintu_flow_studio_v1_"+current.id)||"{}")}catch(e){return {}}})();const timelineDraft=savedWorkspace.scenes||[];await api("/api/phase2/projects/"+current.id+"/flow-workspace",{method:"PUT",body:JSON.stringify({workspace:{scenes:timelineDraft,ingredients:savedWorkspace.ingredients||[],config:savedWorkspace.config||{}}})});const started=await api("/api/phase2/projects/"+current.id+"/render-jobs",{method:"POST",body:JSON.stringify({aspect:($("flowAspect")?.value==="1:1"?"square":$("flowAspect")?.value==="9:16"?"portrait":"landscape"),engine_mode:$("videoEngineMode")?.value||"phone",watermark_text:$("watermarkText")?.value||"SINTU AI",watermark_position:$("watermarkPosition")?.value||"bottom_right",watermark_opacity:Number($("watermarkOpacity")?.value||75)/100,watermark_logo_data:window.sintuWatermarkLogoData||"",camera_moves:timelineDraft.map(s=>s.camera||"Static"),scene_edits:timelineDraft.map((s,i)=>({number:Number(s.sourceNumber||s.number||i+1),trim_in:Number(s.trimIn||0),trim_out:Number(s.trimOut||0),camera:s.camera||"Static",transition:s.transition||"crossfade"}))})});
    let job=started;
    while(job.status==="queued"||job.status==="running"){
      $("renderNotice").textContent="Background Render · "+job.progress+"% · "+job.message;
      await new Promise(resolve=>setTimeout(resolve,1800));
      job=await api("/api/phase2/projects/"+current.id+"/render-jobs/"+started.job_id);
    }
    if(job.status!=="completed")throw new Error(job.error||job.message||"Background render failed");
    const d=job.result;
    $("renderPreview").innerHTML='<article class="result-card"><h3>FFmpeg rendered video · '+esc(d.aspect==='landscape'?'16:9 Long':'9:16 Short')+'</h3><video controls playsinline preload="metadata" style="width:100%;max-height:70vh;background:#000" src="'+esc(d.url)+'"></video><p>'+esc(d.width)+'×'+esc(d.height)+' · '+esc(Number(d.duration_seconds).toFixed(1))+' sec · '+esc(d.codec)+'</p><a href="'+esc(d.download_url)+'" download>MP4 Download</a></article>';
    $("renderPreview").hidden=false;$("renderNotice").textContent=d.notice;await loadSavedVideoLibrary();
  }catch(e){$("renderNotice").textContent="MP4 render असफल: "+e.message;}
  finally{button.disabled=false;}
});
$("watermarkOpacity")?.addEventListener("input",e=>{if($("watermarkOpacityValue"))$("watermarkOpacityValue").textContent=e.target.value+"%";});
$("watermarkLogo")?.addEventListener("change",e=>{const file=e.target.files&&e.target.files[0];if(!file){window.sintuWatermarkLogoData="";return;}if(file.type!=="image/png"||file.size>5*1024*1024){$("renderNotice").textContent="केवल transparent PNG watermark चुनें (अधिकतम 5 MB)।";e.target.value="";window.sintuWatermarkLogoData="";return;}const reader=new FileReader();reader.onload=()=>{window.sintuWatermarkLogoData=String(reader.result||"");$("renderNotice").textContent="PNG watermark इस final render के लिए तैयार है।";};reader.readAsDataURL(file);});
$("videoEngineMode")?.addEventListener("change",e=>{$("videoEngineStatus").textContent=e.target.value==="phone"?"Free ₹0 Phone Mode: Cloudflare FLUX, edge-tts, SRT, -18 dB BGM और FFmpeg.":e.target.value==="self_hosted_gpu"?"Self-Hosted GPU: COMFYUI_BASE_URL + COMFYUI_VIDEO_WORKFLOW_PATH configured होना चाहिए; हर scene के लिए real ComfyUI MP4 motion बनेगा.":"Pro API Mode paid-locked है; owner approval के बिना कोई paid request नहीं जाएगी.";});
$("autoProduce").addEventListener("click",async()=>{
  if(!current){$("autoProduceNotice").textContent="पहले Phase 1 project लोड करें।";return;}
  const b=$("autoProduce");b.disabled=true;
  $("autoProduceNotice").textContent="पहले सभी scenes की Hindi Voice और SRT बन रही है; उसके बाद images अपने आप लगेंगी…";
  $("autoProduceResults").innerHTML="";
  try{
    const d=await api("/api/phase2/projects/"+current.id+"/auto-produce",{
      method:"POST",body:JSON.stringify({voice:$("voice").value,rate:$("rate").value,aspect:"portrait",visual_style:$("phase2VisualStyle").value})
    });
    const audio=d.audio.map(a=>'<article class="result-card"><h3>Scene '+a.scene+' · '+esc(a.voice_alias)+' · '+esc(a.duration_seconds)+' sec</h3><audio controls preload="none" src="'+esc(a.url)+'"></audio><a href="'+esc(a.download_url)+'">MP3 डाउनलोड</a><small>'+esc(a.duration_method)+'</small></article>').join("");
    const images=d.images.map(a=>'<article class="result-card"><h3>Scene '+a.scene+' · '+esc(a.provider)+'</h3><img loading="lazy" src="'+esc(a.url)+'" alt="Auto scene '+a.scene+'"><a href="'+esc(a.download_url)+'">Image डाउनलोड</a><small>'+esc(a.notice||"")+'</small></article>').join("");
    $("autoProduceResults").innerHTML=audio+'<article class="result-card"><h3>SRT Subtitles</h3><a href="'+esc(d.subtitle.download_url)+'">SRT डाउनलोड</a><small>'+esc(d.subtitle.timing)+'</small></article>'+images;
    $("autoProduceNotice").textContent=d.notice;
    await loadSavedImages();
  }catch(e){$("autoProduceNotice").textContent="Auto Produce पूरा नहीं हुआ: "+e.message;}
  finally{b.disabled=false;}
});
$("imageProvider").addEventListener("change",()=>{const ready=providerState?.providers?.some(p=>p.id==="comfyui_local"&&p.status==="available");const localSelected=$("imageProvider").value==="comfyui_local";$("makeImages").disabled=!(ready&&localSelected);$("imageNotice").textContent=localSelected?(ready?"ComfyUI तैयार है; local image generation उपलब्ध है।":"ComfyUI उपलब्ध नहीं है; local generation बंद है।"):"ChatGPT/Gemini ऐप में image बनाएँ और हर scene के Upload Scene Image बटन से जोड़ें।";});
$("makeImages").addEventListener("click",async()=>{if(!current||$("imageProvider").value!=="comfyui_local")return;const b=$("makeImages");b.disabled=true;$("imageNotice").textContent="Local ComfyUI से AI images बन रही हैं…";$("imageResults").innerHTML="";try{const d=await api("/api/phase2/projects/"+current.id+"/images",{method:"POST",body:"{}"});$("imageResults").innerHTML=d.images.map(a=>'<article class="result-card"><h3>Scene '+a.scene+'</h3><img loading="lazy" src="'+esc(a.url)+'" alt="Scene '+a.scene+' AI image"><a href="'+esc(a.download_url)+'">Image डाउनलोड</a><small>'+esc(a.provider)+'</small></article>').join("");$("imageNotice").textContent=d.notice;}catch(e){$("imageNotice").textContent="AI image generation नहीं हुई: "+e.message;}finally{b.disabled=false;}});
(async()=>{
  $("apiState").textContent="API जाँच रहे हैं…";
  const [capsResult,providersResult,i2vResult]=await Promise.allSettled([
    api("/api/phase2/capabilities"),
    api("/api/phase2/image-providers"),
    api("/api/phase2/video-capabilities")
  ]);
  if(capsResult.status==="fulfilled"){
    const caps=capsResult.value;
    $("imageCapability").textContent=caps.local_ai_image_available
      ?"Optional ComfyUI local AI उपलब्ध है।"
      :"Standalone Manual Upload, Wikimedia और Procedural विकल्प उपलब्ध हैं। ComfyUI optional है।";
  }else{
    $("imageCapability").textContent="Image capability status नहीं मिल पाया; Standalone विकल्प चुनकर प्रयास करें।";
  }
  if(providersResult.status==="fulfilled"){
    providerState=providersResult.value;
    $("imageProviders").innerHTML=providerState.providers.map(p=>'<div class="provider-row"><strong>'+esc(p.label)+'</strong><span class="provider-state">'+esc(p.status)+'</span><small>'+esc(p.reason)+'</small></div>').join("");
  }else{
    $("imageProviders").textContent="Provider status नहीं मिल पाया: "+providersResult.reason.message;
  }
  if(i2vResult.status==="fulfilled"){
    const i2v=i2vResult.value.image_to_video;
    $("i2vConnectorStatus").textContent=i2v.available?"Connector configured; paid use still needs explicit owner approval.":"LOCKED · "+i2v.note;
    $("imageToVideoConnector").disabled=!i2v.available;
    $("imageToVideoConnector").options[0].textContent=i2v.available?"Gemini Image-to-Video · Approval required":"Gemini Image-to-Video · Paid gated / locked";
  }else{
    $("i2vConnectorStatus").textContent="I2V capability status unavailable; connector remains locked.";
  }
  $("apiState").textContent=capsResult.status==="fulfilled"&&providersResult.status==="fulfilled"?"API online":"API आंशिक रूप से उपलब्ध";
  try{
    await loadProjects();await loadSavedVideoLibrary();
    const id=new URLSearchParams(location.search).get("project");
    if(id){$("projectSelect").value=id;await selectProject(id);}
  }catch(e){
    $("projectNotice").textContent="Phase 1 project list उपलब्ध नहीं है: "+e.message+" बिना project के Standalone Voice और Image इस्तेमाल कर सकते हैं।";$("projectAutoPanel").hidden=true;$("standaloneVoicePanel").hidden=false;$("standaloneImagePanel").hidden=false;
  }
})();


/* Director mode is a presentation preference only; project data remains untouched. */
(function(){
 const key="sintu_studio_director_mode_v1";
 const auto=document.getElementById("automaticMode"),manual=document.getElementById("manualDirectorMode");
 function setMode(mode){
  document.body.dataset.directorMode=mode;
  if(auto)auto.setAttribute("aria-pressed",String(mode==="automatic"));
  if(manual)manual.setAttribute("aria-pressed",String(mode==="manual"));
  try{localStorage.setItem(key,mode);}catch(e){}
  const status=document.getElementById("flowModeStatus");
  if(status)status.textContent=mode==="manual"?"MANUAL DIRECTOR MODE · All scenes, characters, assets and timeline remain saved.":"AUTOMATIC MODE · Persistent automation runners; approval gates remain active.";
 }
 let mode="automatic";try{mode=localStorage.getItem(key)==="manual"?"manual":"automatic";}catch(e){}
 setMode(mode);auto?.addEventListener("click",()=>setMode("automatic"));manual?.addEventListener("click",()=>setMode("manual"));
 const create=document.getElementById("createCompleteFilm"),label=document.getElementById("createCompleteFilmStatus");
 create?.addEventListener("click",async()=>{
  const topic=(document.getElementById("flowAutomationTopic")?.value||current?.topic||"").trim();
  if(!topic){if(label)label.textContent="पहले project चुनें या topic लिखें।";return;}
  const runButton=document.getElementById("flowRun21");
  if(!runButton){if(label)label.textContent="Automation runner UI उपलब्ध नहीं है।";return;}
  create.disabled=true;if(label)label.textContent="Agent 1 — 21 Automation शुरू हो रहा है…";
  try{
   const started=await api("/api/automation/engines/21/start",{method:"POST",body:JSON.stringify({topic,format_id:"youtube-long"})});
   if(label)label.textContent="Agent 1 queued · "+started.run_id+" · SQLite progress monitor active.";
   let polls=0;
   const poll=async()=>{
    try{
     const d=await api("/api/automation/engines/21/runs/"+started.run_id);
     if(label)label.textContent="Agent 1 · "+d.completed+"/"+d.total+" · "+d.status+" · Stage 16 Owner Review / Stage 19 Publish are approval-gated.";
     if(d.status==="completed"){
      if(label)label.textContent+=" Starting Agent 2 — 61 Full Automation…";
      const second=await api("/api/automation/engines/61/start",{method:"POST",body:JSON.stringify({topic,format_id:"youtube-long"})});
      if(label)label.textContent="Agent 1 complete. Agent 2 queued · "+second.run_id+" · YouTube publish still requires explicit human approval.";
      const poll2=async()=>{const z=await api("/api/automation/engines/61/runs/"+second.run_id);if(label)label.textContent="Agent 2 · "+z.completed+"/"+z.total+" · "+z.status+" · Stage 16/19 approvals are not bypassed.";if(!["completed","failed","blocked","cancelled","paused","awaiting_approval"].includes(z.status)){setTimeout(poll2,2500);}else create.disabled=false;};
      setTimeout(poll2,1500);return;
     }
     if(["failed","blocked","cancelled","paused","awaiting_approval"].includes(d.status)){create.disabled=false;return;}
     if(++polls<240)setTimeout(poll,2500);else{if(label)label.textContent="Progress monitor paused; persisted run remains available in automation dashboard.";create.disabled=false;}
    }catch(e){if(label)label.textContent="Run status error: "+e.message;create.disabled=false;}
   };
   setTimeout(poll,1500);
  }catch(e){if(label)label.textContent="Create Film start failed: "+e.message;create.disabled=false;}
 });
})();


/* Persistent queue controls: actions are written to SQLite by the server. */
(function(){
 const id=()=>String(document.getElementById("studioJobId")?.value||"").trim();
 const status=document.getElementById("studioJobActionStatus");
 async function act(action){
  const job=id();if(!job){if(status)status.textContent="पहले persistent Job ID डालें।";return;}
  const button=document.getElementById(action==="cancel"?"cancelStudioJob":"retryStudioJob");if(button)button.disabled=true;
  try{const result=await api("/api/studio/jobs/"+encodeURIComponent(job)+"/"+action,{method:"POST",body:"{}"});if(status)status.textContent="Job "+job+" · "+result.status+(result.transitions?" · "+result.transitions.join(" → "):"")+" · saved";
  }catch(error){if(status)status.textContent=action+" failed: "+error.message;}
  finally{if(button)button.disabled=false;}
 }
 document.getElementById("cancelStudioJob")?.addEventListener("click",()=>act("cancel"));
 document.getElementById("retryStudioJob")?.addEventListener("click",()=>act("retry"));
})();
