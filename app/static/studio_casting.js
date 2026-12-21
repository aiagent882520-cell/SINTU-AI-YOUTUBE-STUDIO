(()=>{"use strict";
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let projectId=null,characters=[],locations=[];
async function req(url,options={}){const r=await fetch(url,{cache:"no-store",...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});let d={};try{d=await r.json()}catch{}if(!r.ok)throw new Error(d.detail||("HTTP "+r.status));return d;}
function status(id,msg){const n=$(id);if(n)n.textContent=msg;}
async function refresh(){if(!projectId)return;const [c,l]=await Promise.all([req("/api/studio-casting/projects/"+projectId+"/characters"),req("/api/studio-casting/projects/"+projectId+"/locations")]);characters=c.characters;locations=l.locations;render();}
function render(){
 $("castingCharacters").innerHTML=characters.map(c=>'<article class="cast-item"><b>'+esc(c.name)+'</b><small>'+esc(c.role)+' · '+esc(c.voice_identity||"Voice not assigned")+' · v'+c.version+'</small><p>'+esc(c.costume||c.personality||"")+'</p><button type="button" data-del-character="'+esc(c.character_id)+'">Delete</button></article>').join("")||'<p class="cast-muted">अभी कोई character नहीं है।</p>';
 $("castingLocations").innerHTML=locations.map(l=>'<article class="cast-item"><b>'+esc(l.name)+'</b><small>'+esc(l.category)+'</small><p>'+esc(l.environment_notes)+'</p><button type="button" data-del-location="'+esc(l.location_id)+'">Delete</button></article>').join("")||'<p class="cast-muted">अभी कोई location नहीं है।</p>';
 window.sintuSceneLocations=locations;const scenes=window.sintuPhase2Project?.scenes||[];
 $("castingScene").innerHTML=scenes.map((s,i)=>{const n=s.scene??i+1;return '<option value="scene-'+esc(n)+'">Scene '+esc(n)+' · '+esc(s.purpose||"")+'</option>'(()=>{"use strict";
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let projectId=null,characters=[],locations=[];
async function req(url,options={}){const r=await fetch(url,{cache:"no-store",...options,headers:{"Content-Type":"application/json",...(options.headers||{})}});let d={};try{d=await r.json()}catch{}if(!r.ok)throw new Error(d.detail||("HTTP "+r.status));return d;}
function status(id,msg){const n=$(id);if(n)n.textContent=msg;}
async function refresh(){if(!projectId)return;const [c,l]=await Promise.all([req("/api/studio-casting/projects/"+projectId+"/characters"),req("/api/studio-casting/projects/"+projectId+"/locations")]);characters=c.characters;locations=l.locations;render();}
function render(){
 $("castingCharacters").innerHTML=characters.map(c=>'<article class="cast-item"><b>'+esc(c.name)+'</b><small>'+esc(c.role)+' · '+esc(c.voice_identity||"Voice not assigned")+' · v'+c.version+'</small><p>'+esc(c.costume||c.personality||"")+'</p><button type="button" data-del-character="'+esc(c.character_id)+'">Delete</button></article>').join("")||'<p class="cast-muted">अभी कोई character नहीं है।</p>';
 $("castingLocations").innerHTML=locations.map(l=>'<article class="cast-item"><b>'+esc(l.name)+'</b><small>'+esc(l.category)+'</small><p>'+esc(l.environment_notes)+'</p><button type="button" data-del-location="'+esc(l.location_id)+'">Delete</button></article>').join("")||'<p class="cast-muted">अभी कोई location नहीं है।</p>';
 window.sintuSceneLocations=locations;const scenes=window.sintuPhase2Project?.scenes||[];
 $("castingScene").innerHTML=scenes.map((s,i)=>{const n=s.scene??i+1;return '<option value="scene-'+esc(n)+'">Scene '+esc(n)+' · '+esc(s.purpose||"")+'</option>'}).join("");
 renderPerSceneLocationSelectors();
}
async function loadCast(){const scene=$("castingScene").value;if(!scene)return;const d=await req("/api/studio-casting/projects/"+projectId+"/scenes/"+scene+"/cast-list");const selected=new Set(d.characters.map(x=>x.character_id));$("castingMembers").innerHTML=characters.map(c=>'<label class="cast-check"><input type="checkbox" value="'+esc(c.character_id)+'" '+(selected.has(c.character_id)?"checked":"")+'><span>'+esc(c.name)+' <small>('+esc(c.role)+')</small></span></label>').join("")||'<p class="cast-muted">पहले Character Studio में character बनाएं।</p>';}
$("castingCharacterForm")?.addEventListener("submit",async e=>{e.preventDefault();if(!projectId)return status("castingStatus","पहले Phase 2 में project load करें।");const f=e.currentTarget;const data=Object.fromEntries(new FormData(f));data.appearance={description:data.appearance||""};data.relationships={};try{await req("/api/studio-casting/projects/"+projectId+"/characters",{method:"POST",body:JSON.stringify(data)});f.reset();await refresh();status("castingStatus","Character saved.");}catch(err){status("castingStatus",err.message);}});
$("castingLocationForm")?.addEventListener("submit",async e=>{e.preventDefault();if(!projectId)return status("castingStatus","पहले project load करें।");const data=Object.fromEntries(new FormData(e.currentTarget));try{await req("/api/studio-casting/projects/"+projectId+"/locations",{method:"POST",body:JSON.stringify(data)});e.currentTarget.reset();await refresh();status("castingStatus","Location saved.");}catch(err){status("castingStatus",err.message);}});
$("castingCharacters")?.addEventListener("click",async e=>{const id=e.target.dataset.delCharacter;if(!id)return;try{await req("/api/studio-casting/characters/"+id,{method:"DELETE"});await refresh();}catch(err){status("castingStatus",err.message);}});
$("castingLocations")?.addEventListener("click",async e=>{const id=e.target.dataset.delLocation;if(!id)return;try{await req("/api/studio-casting/locations/"+id,{method:"DELETE"});await refresh();}catch(err){status("castingStatus",err.message);}});
$("castingScene")?.addEventListener("change",()=>loadCast().catch(e=>status("castingStatus",e.message)));
$("saveCastingList")?.addEventListener("click",async()=>{if(!projectId)return;const ids=[...document.querySelectorAll("#castingMembers input:checked")].map(x=>x.value);try{const d=await req("/api/studio-casting/projects/"+projectId+"/scenes/"+$("castingScene").value+"/cast-list",{method:"PUT",body:JSON.stringify({characters:ids.map(character_id=>({character_id}))})});status("castingStatus","Cast list saved · "+d.cast_count+" characters.");}catch(err){status("castingStatus",err.message);}});
$("autoExtractCasting")?.addEventListener("click",async()=>{if(!projectId)return;const b=$("autoExtractCasting");b.disabled=true;status("castingStatus","Groq Free से structured characters, locations और scene casting निकाल रहे हैं…");try{const d=await req("/api/studio-casting/projects/"+projectId+"/auto-extract",{method:"POST",body:"{}"});await refresh();await loadCast();status("castingStatus",d.notice+" Characters: "+d.characters_saved+", locations: "+d.locations_saved+", scene assignments: "+d.scene_cast_assignments_saved);}catch(err){status("castingStatus",err.message);}finally{b.disabled=false;}});
document.addEventListener("sintu:phase2-project-loaded",e=>{projectId=e.detail?.id||null;refresh().then(loadCast).catch(err=>status("castingStatus",err.message));});
if(window.sintuPhase2Project){projectId=window.sintuPhase2Project.id;refresh().then(loadCast).catch(err=>status("castingStatus",err.message));}

function renderPerSceneLocationSelectors(){
 const host=$("sceneCards");if(!host||!projectId)return;
 host.querySelectorAll(".scene-card").forEach((card,index)=>{
  const scene=window.sintuPhase2Project?.scenes?.[index];if(!scene)return;
  const sceneId="scene-"+(scene.scene??index+1);let wrap=card.querySelector(".scene-location-assignment");
  if(!wrap){wrap=document.createElement("label");wrap.className="scene-location-assignment";wrap.append("Scene Location ");const select=document.createElement("select");select.dataset.sceneLocation=sceneId;wrap.append(select);card.append(wrap);select.addEventListener("change",async()=>{try{await req("/api/studio-casting/projects/"+projectId+"/scenes/"+encodeURIComponent(sceneId)+"/location",{method:"PUT",body:JSON.stringify({location_id:select.value||null})});status("castingStatus","Scene location saved.");}catch(err){status("castingStatus",err.message);}});}
  const select=wrap.querySelector("select"),old=select.value;select.innerHTML='<option value="">No location assigned</option>'+locations.map(l=>'<option value="'+esc(l.location_id)+'">'+esc(l.name)+'</option>').join("");select.value=old;
  req("/api/studio-casting/projects/"+projectId+"/scenes/"+encodeURIComponent(sceneId)+"/location").then(d=>{select.value=d.location_id||"";}).catch(()=>{});
 });
}
document.addEventListener("sintu:phase2-project-loaded",()=>setTimeout(renderPerSceneLocationSelectors,0));
if($("sceneCards"))new MutationObserver(renderPerSceneLocationSelectors).observe($("sceneCards"),{childList:true,subtree:true});
const i2vUpload=$("i2vUploadButton"),i2vFile=$("i2vImageUpload"),i2vPlan=$("i2vPlanButton"),i2vGenerate=$("i2vGenerateButton");let i2vAssetId=null;
i2vUpload?.addEventListener("click",async()=>{const file=i2vFile?.files?.[0];if(!file){status("i2vStatus","पहले image चुनें।");return;}const form=new FormData();form.append("file",file);try{const response=await fetch("/api/i2v/upload",{method:"POST",body:form}),data=await response.json();if(!response.ok)throw new Error(data.detail||"Upload failed");i2vAssetId=data.asset_id;i2vPlan.disabled=false;i2vGenerate.disabled=false;status("i2vStatus","Original preserved · SHA-256 "+data.sha256);}catch(error){status("i2vStatus",error.message);}});
i2vPlan?.addEventListener("click",async()=>{try{const response=await fetch("/api/i2v/"+i2vAssetId+"/motion-plan",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({intensity:"natural",mode:"whole"})}),data=await response.json();if(!response.ok)throw new Error(data.detail||"Motion Plan failed");$("i2vMotionPlan").textContent=JSON.stringify(data.motion_plan,null,2);status("i2vStatus","Motion Plan generated by "+data.provider);}catch(error){status("i2vStatus",error.message);}});
i2vGenerate?.addEventListener("click",async()=>{try{const response=await fetch("/api/i2v/"+i2vAssetId+"/generate",{method:"POST"}),data=await response.json();status("i2vStatus",data.message+(data.alternative?" · "+data.alternative.label:""));}catch(error){status("i2vStatus",error.message);}});
})();