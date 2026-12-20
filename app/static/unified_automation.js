/* Shared UI wiring for the two persisted automation engine endpoints. */
(function(){
"use strict";
const $=id=>document.getElementById(id);
async function req(url,options){const r=await fetch(url,Object.assign({credentials:"same-origin"},options||{}));let d={};try{d=await r.json()}catch(_){}if(!r.ok)throw Error(d.detail?.message||d.detail||("HTTP "+r.status));return d;}
function bind(prefix){
 const topic=$(prefix+"AutomationTopic"),controls=[
  {id:prefix+"Run21",engine:"21",total:21,progress:prefix+"Progress21",status:prefix+"Status21",noun:"Stage"},
  {id:prefix+"Run61",engine:"61",total:61,progress:prefix+"Progress61",status:prefix+"Status61",noun:"Task"}];
 controls.forEach(c=>{const b=$(c.id),bar=$(c.progress),label=$(c.status);if(!b||!bar||!label)return;
 b.addEventListener("click",async()=>{const value=(topic?.value||window.sintuPhase2Project?.topic||"").trim();if(!value){label.textContent="पहले project topic लिखें।";return;}b.disabled=true;label.textContent="Queue में भेज रहे हैं…";
 try{const started=await req("/api/automation/engines/"+c.engine+"/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({topic:value,format_id:"youtube-long"})});label.textContent="Queued · "+started.run_id;
 const poll=async()=>{try{const d=await req("/api/automation/engines/"+c.engine+"/runs/"+started.run_id);bar.value=Math.min(c.total,Number(d.completed||0));label.textContent=c.noun+" "+bar.value+"/"+c.total+" · "+d.status+(d.blocked?" · blocked "+d.blocked:"");if(["completed","failed","blocked","cancelled","paused"].includes(d.status)){b.disabled=false;return;}setTimeout(poll,2500);}catch(err){label.textContent="Status error: "+err.message;b.disabled=false;}};poll();
 }catch(err){label.textContent="Start failed: "+err.message;b.disabled=false;}});
 });
}
bind("dashboard");bind("flow");
document.addEventListener("sintu:phase2-project-loaded",event=>{const topic=$("flowAutomationTopic");if(topic&&event.detail?.topic)topic.value=event.detail.topic;});
})();
