"use strict";
const $ = (id) => document.getElementById(id);
async function api(url, options={}) {
  const response = await fetch(url, {credentials:"same-origin", headers:{"Content-Type":"application/json",...(options.headers||{})}, ...options});
  const body = await response.json().catch(()=>({detail:"Invalid server response"}));
  if (!response.ok) throw new Error(body.detail || "Request failed ("+response.status+")");
  return body;
}
function stat(label,value){const node=document.createElement("div");node.className="phase3-stat";const strong=document.createElement("b");strong.textContent=String(value);const span=document.createElement("span");span.textContent=label;node.append(strong,span);return node;}
async function ownerOverview(){
  const data=await api("/api/phase3/owner/overview");$("ownerStats").replaceChildren(
    stat("Total accounts",data.users.total),stat("Active accounts",data.users.active),
    stat("Phase 1 projects",data.storage.phase1_projects),stat("Phase 2 assets",data.storage.phase2_assets),
    stat("Production projects",data.storage.production_projects),stat("Audit events",data.security.audit_events),
    stat("Tracked Phase 3 requests",data.api_usage.tracked_phase3_requests),stat("Registrations",data.users.registrations)
  );
  $("stopState").textContent="Emergency Stop: "+(data.security.emergency_stop?"ACTIVE":"OFF")+" · Publishing enabled by environment: "+data.publishing.enabled;
  $("requestLog").textContent=JSON.stringify(data.api_usage.recent,null,2);
  $("auditLog").textContent=JSON.stringify(data.security.recent_audit,null,2);
  const root=$("featureManagement");root.replaceChildren();
  for(const account of data.users.accounts.filter(item=>!item.is_owner)){
    const card=document.createElement("div");card.className="phase3-card";
    const heading=document.createElement("h4");heading.textContent=account.username+" · "+account.role+(account.is_active?"":" · inactive");card.append(heading);
    const selected=new Set(account.features||[]);
    for(const feature of data.feature_catalog){
      const label=document.createElement("label");label.style.display="inline-flex";label.style.gap=".45rem";label.style.margin=".35rem";
      const input=document.createElement("input");input.type="checkbox";input.checked=selected.has(feature.key);input.dataset.feature=feature.key;
      const name=document.createElement("span");name.textContent=feature.name;label.append(input,name);card.append(label);
    }
    const save=document.createElement("button");save.type="button";save.textContent="Save feature access";
    save.addEventListener("click",async()=>{save.disabled=true;try{
      const features=[...card.querySelectorAll("input[type=checkbox]:checked")].map(input=>input.dataset.feature);
      await api("/api/admin/users/"+encodeURIComponent(account.id)+"/features",{method:"PUT",body:JSON.stringify({features})});
      $("notice").textContent=account.username+" के feature grants अपडेट हुए।";
    }catch(error){$("notice").textContent=error.message;}finally{save.disabled=false;}});
    card.append(save);root.append(card);
  }
}
async function setStop(enabled){const data=await api("/api/phase3/owner/emergency-stop",{method:"POST",body:JSON.stringify({enabled})});$("notice").textContent="Emergency Stop "+(data.emergency_stop?"सक्रिय":"बंद")+" हुआ।";await ownerOverview();}
async function boot(){
  try{
    const panel=await api("/api/phase3/panel");$("identity").textContent="Logged in: "+panel.username+" · "+panel.panel.toUpperCase();
    if(panel.panel==="owner"){$("panelTitle").textContent="Owner Control Center";$("ownerPanel").hidden=false;await ownerOverview();}
    else if(panel.panel==="admin"){$("panelTitle").textContent="Admin Workspace";$("adminPanel").hidden=false;await refreshQueue();}
    else {$("panelTitle").textContent="User Workspace";$("userPanel").hidden=false;const list=$("userProjects");if(!panel.projects.length)list.textContent="अभी आपके account में कोई project नहीं है। Owner से Projects feature grant माँगें।";else for(const p of panel.projects){const item=document.createElement("p");item.textContent=(p.name||"Project")+" · "+p.id;list.append(item);}}
  }catch(error){$("notice").className="phase3-error";$("notice").textContent=error.message;}
}
async function refreshQueue(){try{$("queueData").textContent=JSON.stringify(await api("/api/phase3/admin/queue"),null,2);}catch(e){$("queueData").textContent=e.message;}}
$("refreshOwner").addEventListener("click",()=>ownerOverview().catch(e=>$("notice").textContent=e.message));
$("emergencyStop").addEventListener("click",()=>setStop(true).catch(e=>$("notice").textContent=e.message));
$("resumeMedia").addEventListener("click",()=>setStop(false).catch(e=>$("notice").textContent=e.message));
$("refreshQueue").addEventListener("click",refreshQueue);
$("logout").addEventListener("click",async()=>{try{await api("/api/auth/logout",{method:"POST"});}finally{location.href="/login";}});
boot();