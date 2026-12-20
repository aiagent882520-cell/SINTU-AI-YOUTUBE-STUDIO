/* Shared UI wiring for the two persisted automation engine endpoints. */
(function(){
"use strict";
const $=id=>document.getElementById(id);
async function req(url,options){const r=await fetch(url,Object.assign({credentials:"same-origin"},options||{}));let d={};try{d=await r.json()}catch(_){}if(!r.ok)throw Error(d.detail?.message||d.detail||("HTTP "+r.status));return d;}
function addLaunchPack(label,runId){
 let button=label.parentNode.querySelector("[data-agent2-launch-pack]");
 if(button)return;
 button=document.createElement("button");button.type="button";button.dataset.agent2LaunchPack=runId;
 button.textContent="Download Launch Pack";button.className="secondary-button";
 button.addEventListener("click",async()=>{button.disabled=true;try{
  const response=await fetch("/api/automation/agent2/"+encodeURIComponent(runId)+"/launch-pack?format=markdown",{credentials:"same-origin"});
  if(!response.ok){let detail="HTTP "+response.status;try{const data=await response.json();detail=data.detail||detail;}catch(_){}throw Error(detail);}
  const blob=await response.blob(),url=URL.createObjectURL(blob),a=document.createElement("a");
  a.href=url;a.download="SINTU-Agent2-"+runId+"-Launch-Pack.md";document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }catch(error){label.textContent="Launch Pack error: "+error.message;}finally{button.disabled=false;}});
 label.parentNode.appendChild(button);
}
function addVideoPreview(label,videoUrl,videoId){
 if(!videoUrl)return;
 const parent=label.parentNode;let box=parent.querySelector("[data-agent-video-preview]");
 if(!box){box=document.createElement("div");box.dataset.agentVideoPreview="1";parent.appendChild(box);}
 box.innerHTML='<video controls playsinline preload="metadata" style="width:100%;max-height:420px;background:#000" src="'+String(videoUrl).replace(/&/g,"&amp;").replace(/"/g,"&quot;")+'"></video><a download href="'+String(videoUrl).replace(/&/g,"&amp;").replace(/"/g,"&quot;')+'">Download MP4</a>';
 if(videoId)box.dataset.videoId=videoId;
}
function bind(prefix){
 const topic=$(prefix+"AutomationTopic"),controls=[
  {id:prefix+"Run21",engine:"21",total:21,progress:prefix+"Progress21",status:prefix+"Status21",noun:"Stage"},
  {id:prefix+"Run61",engine:"61",total:61,progress:prefix+"Progress61",status:prefix+"Status61",noun:"Task"}];
 controls.forEach(c=>{const b=$(c.id),bar=$(c.progress),label=$(c.status);if(!b||!bar||!label)return;
 b.addEventListener("click",async()=>{const value=(topic?.value||window.sintuPhase2Project?.topic||"").trim();if(!value){label.textContent="पहले project topic लिखें।";return;}b.disabled=true;label.textContent="Queue में भेज रहे हैं…";
 try{const started=await req("/api/automation/engines/"+c.engine+"/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({topic:value,format_id:"youtube-long"})});label.textContent="Queued · "+started.run_id;
 const poll=async()=>{try{const d=await req("/api/automation/engines/"+c.engine+"/runs/"+started.run_id);bar.value=Math.min(c.total,Number(d.completed||0));label.textContent=c.noun+" "+bar.value+"/"+c.total+" · "+d.status+(d.blocked?" · blocked "+d.blocked:"");if(d.video_url||d.video_id)addVideoPreview(label,d.video_url||(d.video_id?"/api/videos/"+d.video_id:""),d.video_id);if(["completed","failed","blocked","cancelled","paused","awaiting_approval"].includes(d.status)){b.disabled=false;if(c.engine==="61")addLaunchPack(label,started.run_id);return;}setTimeout(poll,2500);}catch(err){label.textContent="Status error: "+err.message;b.disabled=false;}};poll();
 }catch(err){label.textContent="Start failed: "+err.message;b.disabled=false;}});
 });
}
bind("dashboard");bind("flow");
document.addEventListener("sintu:phase2-project-loaded",event=>{const topic=$("flowAutomationTopic");if(topic&&event.detail?.topic)topic.value=event.detail.topic;});
})();
