const $=id=>document.getElementById(id);
let activeProject=null,activeOutput={};
async function api(url,options={}){const r=await fetch(url,{...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});const d=await r.json().catch(()=>({detail:"Server response पढ़ा नहीं जा सका"}));if(!r.ok)throw new Error(d.detail||"Request failed ("+r.status+")");return d;}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function section(title,value){return '<article class="output-card"><h3>'+esc(title)+'</h3><pre>'+esc(typeof value==="string"?value:JSON.stringify(value,null,2))+'</pre></article>';}
function researchSection(items,research){const rows=Array.isArray(items)?items:[];const sources=Array.isArray(research?.sources)?research.sources:[];return '<article class="output-card research-card"><h3>Research Outline · शोध रूपरेखा</h3>'+ (rows.length?'<ul class="research-list">'+rows.map((item,i)=>'<li><strong>'+esc(item.question||('शोध प्रश्न '+(i+1)))+'</strong><p>'+esc(item.notes||'')+'</p><span class="research-status">'+(item.verification_needed?'स्रोत से सत्यापन आवश्यक':'सत्यापन चिह्नित नहीं')+'</span></li>').join('')+'</ul>':'<p>अभी शोध रूपरेखा उपलब्ध नहीं है।</p>')+(sources.length?'<h4>Research Sources</h4><ol>'+sources.map(s=>'<li><a href="'+esc(s.url)+'" target="_blank" rel="noopener">'+esc(s.title)+'</a><p>'+esc(s.verification_level||'Secondary reference')+'</p></li>').join('')+'</ol>':'<p>Live research source नहीं मिला।</p>')+'</article>';}
function showProject(p){activeProject=p.id;activeOutput=p.output||{};if(p.topic)$("topic").value=p.topic;if(p.video_format)$("format").value=p.video_format;if(p.language)$("language").value=p.language;if(p.tone)$("tone").value=p.tone;if(p.output?.visual_style)$("visualStyle").value=p.output.visual_style;$("outputPanel").hidden=false;$("phase2Link").href="/phase2?project="+encodeURIComponent(p.id);$("outputTitle").textContent=p.topic;$("provenance").textContent="Provider: "+(p.provider||"—")+" · Model: "+(p.model||"—")+" · SQLite saved";
const o=p.output||{};$("output").innerHTML=researchSection(o.research_outline,o.research)+section("Script",o.script)+section("Scene-by-scene breakdown",o.scenes)+section("Character Bible",o.character_bible)+section("Storyboard prompts",o.storyboard_prompts)+section("Camera direction",o.camera_direction)+section("YouTube SEO",o.seo);
$("outputPanel").scrollIntoView({behavior:"smooth",block:"start"});}
async function loadProjects(){try{const d=await api("/api/phase1/projects");$("projects").innerHTML=d.projects.length?d.projects.map(p=>'<button type="button" class="project-item" data-id="'+esc(p.id)+'"><strong>'+esc(p.topic)+'</strong><small>'+esc(p.video_format)+' · '+esc(p.language)+' · '+esc(p.mode)+' · '+esc(p.provider||"Draft")+'</small></button>').join(""):"अभी कोई सेव प्रोजेक्ट नहीं है।";}catch(e){$("projects").textContent=e.message;}}
$("projects").addEventListener("click",async e=>{const b=e.target.closest("button[data-id]");if(!b)return;try{const p=await api("/api/phase1/projects/"+b.dataset.id);p.output=p.output||{};showProject(p);}catch(err){$("notice").textContent=err.message;}});
$("refreshProjects").addEventListener("click",loadProjects);
$("studioForm").addEventListener("submit",async e=>{e.preventDefault();const b=$("generate");b.disabled=true;$("notice").textContent=$("format").value==="documentary"?"Step 0: Wikipedia/Commons research चल रहा है; research सफल होने के बाद ही script बनेगी…":"AI provider से जवाब माँगा जा रहा है…";try{const selectedMode=$("mode").value;if(selectedMode==="REFINE"&&!Object.keys(activeOutput).length)throw new Error("REFINE के लिए पहले Saved project खोलें ताकि AI को पुराना output मिल सके।");const payload={topic:$("topic").value.trim(),video_format:$("format").value,language:$("language").value,tone:$("tone").value,visual_style:$("visualStyle").value,mode:selectedMode,provider:$("provider").value,refinement:$("refinement").value.trim(),previous_output:selectedMode==="REFINE"?activeOutput:{}};const p=await api("/api/phase1/generate",{method:"POST",body:JSON.stringify(payload)});showProject(p);$("notice").textContent="सफल: वास्तविक "+p.provider+" model response SQLite में save हुआ।";await loadProjects();}catch(err){$("notice").textContent="Generation नहीं हुई: "+err.message;}finally{b.disabled=false;}});

$("autoFilm").addEventListener("click",async()=>{
  const topic=$("topic").value.trim();
  if(topic.length<3){$("notice").textContent="पहले कम से कम 3 अक्षरों का Topic लिखें।";return;}
  const button=$("autoFilm");button.disabled=true;
  $("autoFilmResult").hidden=false;$("autoFilmResult").textContent="Complete Auto Film queue में जा रहा है…";
  try{
    const started=await api("/api/phase2/auto-film",{method:"POST",body:JSON.stringify({
      topic,language:$("language").value,tone:$("tone").value,provider:$("provider").value,
      visual_style:$("visualStyle").value,voice:"pratham",rate:"+0%",aspect:"landscape"
    })});
    let job=started;
    while(job.status==="queued"||job.status==="running"){
      $("autoFilmResult").innerHTML=`<h3>Complete Auto Film · ${esc(job.progress)}%</h3><p>${esc(job.message)}</p><progress max="100" value="${Number(job.progress||0)}"></progress>`;
      await new Promise(resolve=>setTimeout(resolve,1800));
      job=await api("/api/phase2/auto-film/"+started.job_id);
    }
    if(job.status!=="completed")throw new Error(job.error||job.message||"Auto Film pipeline failed");
    const result=job.result,video=result.video;
    $("autoFilmResult").innerHTML=`<h3>Complete Auto Film तैयार</h3><p>${esc(result.research_source_count)} research sources · ${esc(result.visual_style)} style</p><video controls playsinline preload="metadata" style="width:100%;max-height:65vh;background:#000" src="${esc(video.url)}"></video><p>${esc(video.width)}×${esc(video.height)} · ${esc(Number(video.duration_seconds).toFixed(1))} sec · ${esc(video.codec)}</p><p><a href="${esc(video.download_url)}" download>MP4 Download</a> · <a href="${esc(result.project_url)}">Phase 2 Project खोलें</a></p>`;
    $("notice").textContent="Research → original script → voice/images → FFmpeg MP4 pipeline complete.";
    const saved=await api("/api/phase1/projects/"+result.project_id);showProject(saved);await loadProjects();
  }catch(err){
    $("autoFilmResult").innerHTML="<strong>Auto Film पूरा नहीं हुआ:</strong> "+esc(err.message);
    $("notice").textContent="किसी stage पर pipeline रुकी। Error ऊपर देखें; paid fallback नहीं किया गया।";
  }finally{button.disabled=false;}
});

$("downloadJson").addEventListener("click",()=>{if(activeProject)location.href="/api/phase1/projects/"+activeProject+"/export.json";});
$("downloadMd").addEventListener("click",()=>{if(activeProject)location.href="/api/phase1/projects/"+activeProject+"/export.md";});
api("/api/health").then(()=>$("apiState").textContent="API online").catch(()=>$("apiState").textContent="API unavailable");
loadProjects();

// Dashboard topic handoff: safely prefill Phase 1 without changing generation behavior.
(() => {
  const params = new URLSearchParams(location.search);
  const topic = params.get("topic");
  const field = document.getElementById("topic");
  if (topic && field && !field.value.trim()) {
    field.value = topic.slice(0, 4000);
    field.focus();
  }
})();
