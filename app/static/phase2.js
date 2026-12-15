const $=id=>document.getElementById(id);let current=null;let providerState=null;
async function api(url,options={}){const r=await fetch(url,{...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});const d=await r.json().catch(()=>({detail:"Server response पढ़ा नहीं जा सका"}));if(!r.ok)throw new Error(d.detail||"Request failed ("+r.status+")");return d;}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
async function copyText(text){try{await navigator.clipboard.writeText(text);return true;}catch(e){const box=document.createElement("textarea");box.value=text;document.body.appendChild(box);box.select();const ok=document.execCommand("copy");box.remove();return ok;}}
function renderSceneCards(){if(!current)return;$("sceneCards").innerHTML=current.scenes.map((scene,i)=>'<article class="result-card scene-card"><h3>Scene '+(i+1)+' · '+esc(scene.purpose||"Visual")+'</h3><p>'+esc(scene.visual_description||"")+'</p><button type="button" data-copy-scene="'+(i+1)+'">Copy Prompt for ChatGPT / Gemini</button><button type="button" data-open-upload="'+(i+1)+'">Upload Scene Image</button><input hidden type="file" accept="image/png,image/jpeg,image/webp" data-upload-scene="'+(i+1)+'"><small>JPG / PNG / WEBP · अधिकतम 15 MB</small></article>').join("");}
async function loadProjects(){const d=await api("/api/phase2/projects");$("projectSelect").innerHTML='<option value="">प्रोजेक्ट चुनें…</option>'+d.projects.filter(p=>p.id).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.topic)+' · '+esc(p.updated_at||"")+'</option>').join("");}
async function loadSavedImages(){if(!current)return;const d=await api("/api/phase2/projects/"+current.id+"/assets");$("imageResults").innerHTML=d.images.map(a=>'<article class="result-card"><h3>Scene '+a.scene+' · Saved image</h3><img loading="lazy" src="'+esc(a.url)+'" alt="Saved scene image"><a href="'+esc(a.download_url)+'">Image डाउनलोड</a><small>'+esc(a.provider)+'</small></article>').join("");}
async function selectProject(id){if(!id)throw new Error("पहले Phase 1 प्रोजेक्ट चुनें।");current=await api("/api/phase2/projects/"+id);$("autoProduce").textContent="1-Click Auto: Voice + Images (₹0) · "+current.scenes.length+" Scenes";$("autoProduce").disabled=false;$("voicePanel").hidden=false;$("imagePanel").hidden=false;$("projectInfo").hidden=false;$("projectInfo").innerHTML="<strong>"+esc(current.topic)+"</strong><p>"+current.scenes.length+" scenes · "+current.character_bible.length+" characters</p>";$("projectNotice").textContent="Phase 1 का पूरा scene package Phase 2 में लोड हो गया।";renderSceneCards();await loadSavedImages();}

function showStandaloneImage(data){$("standaloneImageResults").innerHTML='<article class="result-card"><h3>'+esc(data.provider||"Image")+'</h3><img loading="lazy" src="'+esc(data.url)+'" alt="Standalone image"><a href="'+esc(data.download_url)+'">Image डाउनलोड</a><small>'+esc(data.notice||"")+'</small></article>';}
$("makeStandaloneVoice").addEventListener("click",async()=>{const b=$("makeStandaloneVoice"),text=$("standaloneDialogue").value.trim();if(!text){$("standaloneVoiceNotice").textContent="पहले हिंदी Dialogue / Narration लिखें।";return;}b.disabled=true;$("standaloneVoiceNotice").textContent="Hindi MP3 और SRT बन रहे हैं…";$("standaloneVoiceResults").innerHTML="";try{const d=await api("/api/phase2/standalone/voice",{method:"POST",body:JSON.stringify({text,voice:$("standaloneVoice").value,rate:$("standaloneRate").value})});$("standaloneVoiceResults").innerHTML=d.audio.map(a=>'<article class="result-card"><h3>'+esc(d.voice_alias)+' · MP3</h3><audio controls preload="none" src="'+esc(a.url)+'"></audio><a href="'+esc(a.download_url)+'">MP3 डाउनलोड</a></article>').join()+'<article class="result-card"><h3>SRT Subtitles</h3><p>'+esc(d.subtitle.timing)+'</p><a href="'+esc(d.subtitle.download_url)+'">SRT डाउनलोड</a></article>';$("standaloneVoiceNotice").textContent=d.notice;}catch(e){$("standaloneVoiceNotice").textContent="Voice error: "+e.message;}finally{b.disabled=false;}});
$("makeStandaloneImage").addEventListener("click",async()=>{const b=$("makeStandaloneImage"),provider=$("standaloneImageProvider").value;if(provider==="manual_upload"){$("standaloneImageUpload").click();return;}const prompt=$("standaloneImagePrompt").value.trim();if(!prompt){$("standaloneImageNotice").textContent="पहले Image Prompt लिखें।";return;}b.disabled=true;$("standaloneImageNotice").textContent="Image तैयार हो रही है…";try{const d=await api("/api/phase2/standalone/images/"+provider,{method:"POST",body:JSON.stringify({prompt,aspect:$("standaloneAspect").value})});showStandaloneImage(d);$("standaloneImageNotice").textContent=d.notice;}catch(e){$("standaloneImageNotice").textContent="Image तैयार नहीं हुई: "+e.message;}finally{b.disabled=false;}});
$("standaloneImageUpload").addEventListener("change",async()=>{const input=$("standaloneImageUpload"),file=input.files&&input.files[0];if(!file)return;if(file.size>15*1024*1024){$("standaloneImageNotice").textContent="Image 15 MB से छोटी होनी चाहिए।";input.value="";return;}$("standaloneImageNotice").textContent="Image upload हो रही है…";try{const r=await fetch("/api/phase2/standalone/images/upload",{method:"POST",headers:{"Content-Type":file.type},body:file}),d=await r.json().catch(()=>({detail:"Upload response पढ़ा नहीं जा सका"}));if(!r.ok)throw new Error(d.detail||"Upload असफल ("+r.status+")");showStandaloneImage(d);$("standaloneImageNotice").textContent=d.notice;}catch(e){$("standaloneImageNotice").textContent="Upload error: "+e.message;}finally{input.value="";}});

$("loadProject").addEventListener("click",async()=>{try{await selectProject($("projectSelect").value);}catch(e){$("projectNotice").textContent=e.message;}});
$("sceneCards").addEventListener("click",async event=>{const uploadButton=event.target.closest("[data-open-upload]");if(uploadButton){const n=uploadButton.dataset.openUpload;$("sceneCards").querySelector('[data-upload-scene="'+n+'"]')?.click();return;}const button=event.target.closest("[data-copy-scene]");if(!button)return;const n=button.dataset.copyScene;button.disabled=true;try{const d=await api("/api/phase2/projects/"+current.id+"/scenes/"+n+"/prompt");const ok=await copyText(d.prompt);$("imageNotice").textContent=ok?"Scene "+n+" का consistent prompt clipboard में copy हो गया।":"Clipboard अनुमति नहीं मिली; browser permission जाँचें।";}catch(e){$("imageNotice").textContent=e.message;}finally{button.disabled=false;}});
$("sceneCards").addEventListener("change",async event=>{const input=event.target.closest("[data-upload-scene]");if(!input||!input.files||!input.files[0])return;const file=input.files[0],n=input.dataset.uploadScene;if(file.size>15*1024*1024){$("imageNotice").textContent="Image 15 MB से छोटी होनी चाहिए।";input.value="";return;}$("imageNotice").textContent="Scene "+n+" की image upload हो रही है…";try{const response=await fetch("/api/phase2/projects/"+current.id+"/scenes/"+n+"/upload-image",{method:"POST",headers:{"Content-Type":file.type},body:file});const data=await response.json().catch(()=>({detail:"Upload response पढ़ा नहीं जा सका"}));if(!response.ok)throw new Error(data.detail||"Upload failed");const card=document.createElement("article");card.className="result-card";card.innerHTML='<h3>Scene '+n+' · Uploaded image</h3><img loading="lazy" src="'+esc(data.url)+'" alt="Uploaded scene image"><a href="'+esc(data.download_url)+'">Image डाउनलोड</a><small>'+esc(data.provider)+'</small>'; $("imageResults").prepend(card);$("imageNotice").textContent="Image Scene "+n+" में सुरक्षित रूप से attach हो गई।";}catch(e){$("imageNotice").textContent="Upload असफल: "+e.message;}finally{input.value="";}});
$("makeVoice").addEventListener("click",async()=>{if(!current)return;const b=$("makeVoice");b.disabled=true;$("voiceNotice").textContent="Edge TTS से scene-wise audio बन रहा है…";$("audioResults").innerHTML="";try{const d=await api("/api/phase2/projects/"+current.id+"/voice",{method:"POST",body:JSON.stringify({voice:$("voice").value,rate:$("rate").value})});$("audioResults").innerHTML=d.audio.map(a=>'<article class="result-card"><h3>Scene '+a.scene+' · '+esc(a.voice_alias)+'</h3><audio controls preload="none" src="'+esc(a.url)+'"></audio><a href="'+esc(a.download_url)+'">Audio डाउनलोड</a></article>').join("")+'<article class="result-card"><h3>SRT Subtitles</h3><p>'+esc(d.subtitle.timing)+'</p><a href="'+esc(d.subtitle.download_url)+'">SRT डाउनलोड</a></article>';$("voiceNotice").textContent=d.notice;}catch(e){$("voiceNotice").textContent="Audio generation असफल: "+e.message;}finally{b.disabled=false;}});

$("autoProduce").addEventListener("click",async()=>{
  if(!current){$("autoProduceNotice").textContent="पहले Phase 1 project लोड करें।";return;}
  const b=$("autoProduce");b.disabled=true;
  $("autoProduceNotice").textContent="पहले सभी scenes की Hindi Voice और SRT बन रही है; उसके बाद images अपने आप लगेंगी…";
  $("autoProduceResults").innerHTML="";
  try{
    const d=await api("/api/phase2/projects/"+current.id+"/auto-produce",{
      method:"POST",body:JSON.stringify({voice:$("voice").value,rate:$("rate").value,aspect:"portrait"})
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
  const [capsResult,providersResult]=await Promise.allSettled([
    api("/api/phase2/capabilities"),
    api("/api/phase2/image-providers")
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
  $("apiState").textContent=capsResult.status==="fulfilled"&&providersResult.status==="fulfilled"?"API online":"API आंशिक रूप से उपलब्ध";
  try{
    await loadProjects();
    const id=new URLSearchParams(location.search).get("project");
    if(id){$("projectSelect").value=id;await selectProject(id);}
  }catch(e){
    $("projectNotice").textContent="Phase 1 project list उपलब्ध नहीं है: "+e.message+" Standalone Voice और Image बिना Phase 1 project के इस्तेमाल कर सकते हैं।";
  }
})();
