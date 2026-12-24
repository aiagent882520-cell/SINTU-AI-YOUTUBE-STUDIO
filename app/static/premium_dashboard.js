(() => {
 "use strict";
 const $ = id => document.getElementById(id);
 const setState = (node, state, label) => {
   if (!node) return;
   node.className = "premium-state " + state;
   node.textContent = label;
 };
 const statusOf = (configured, locked=false) => locked ? ["locked","Locked"] : configured ? ["ready","Ready"] : ["missing","Missing Key"];
 let latestSummary = "Live status is loading…";
 async function getJSON(path) {
   const response = await fetch(path,{headers:{"Accept":"application/json"},cache:"no-store"});
   if (!response.ok) throw new Error(path+" HTTP "+response.status);
   return response.json();
 }
 function providerCard(name,state,detail) {
   const el=document.querySelector('[data-provider="'+name+'"]');
   if(!el)return;
   setState(el.querySelector(".premium-state"),state[0],state[1]);
   el.title=detail||state[1];
   const small=el.querySelector("small");if(small)small.textContent=detail;
 }
 function check(label,state,detail) {
   const el=document.querySelector('[data-check="'+label+'"]');
   if(!el)return;
   const value=el.querySelector("b");if(value)value.textContent=state;
   const hint=el.querySelector("small");if(hint)hint.textContent=detail||"";
 }
 function setRing(percent) {
   const ring=$("premiumAutomationRing");
   if(ring){const circle=ring.querySelector(".ring-value");if(circle)circle.style.strokeDashoffset=String(314.16-(314.16*percent/100));}
   const number=$("premiumAutomationPercent");if(number)number.textContent=percent+"%";
 }
 function updateNotification(text) {
   latestSummary=text;
   const node=$("premiumNotificationText");if(node)node.textContent=text;
 }
 async function refreshDashboardStatus(){
   const health=$("health");
   let online=false;
   try{
     const data=await getJSON("/api/health");
     online=data.status==="ok";
     if(health){health.textContent=online?"● Online":"● Degraded";health.dataset.live=online?"true":"false";}
   }catch(error){
     if(health){health.textContent="● Offline";health.dataset.live="false";}
   }
   try{
     const [providers,capabilities,workflows,agents]=await Promise.all([
       getJSON("/api/providers"),getJSON("/api/capabilities"),getJSON("/api/workflows"),getJSON("/api/agents")
     ]);
     const paid=Boolean(providers.paid_upgrades_allowed);
     const gemini=providers.gemini||{},groq=providers.groq||{},local=providers.local||{},claude=providers.claude||{},openai=providers.openai||{};
     providerCard("Gemini",statusOf(Boolean(gemini.configured)),gemini.model||"Model not reported by backend");
     providerCard("Groq",statusOf(Boolean(groq.configured)),groq.model||"Configured model not reported");
     providerCard("Ollama",statusOf(Boolean(local.configured)),local.backend||"Local model runtime");
     providerCard("Claude",statusOf(Boolean(claude.configured),!paid),paid?"Optional provider configuration":"Paid upgrades disabled by owner policy");

     providerCard("ChatGPT",statusOf(Boolean(openai.configured),!paid),paid?"OpenAI API configuration":"Manual app bridge · API locked");
     const cf=providers.cloudflare||providers.cloudflare_workers_ai||{};
     const image=capabilities.image_generation||{};
     const cfConfigured=image.cloudflare_configured === true;
     providerCard("Cloudflare",cfConfigured?["ready","Configured (quota unverified)"]:["missing","Missing"],cf.model||"Workers AI configuration from backend");
     const sintuStudioAvailable=Boolean(document.querySelector(".flow-filmmaker-root,#flowFilmmaker"));
     providerCard("SINTU Studio",statusOf(sintuStudioAvailable),sintuStudioAvailable?"Native filmmaker workspace":"Workspace route available at /phase2");
     const readyProviderCount=[gemini.configured,openai.configured,local.configured,sintuStudioAvailable,groq.configured,paid&&claude.configured].filter(Boolean).length;
     const readyCount=$("premiumToolReadyCount");if(readyCount)readyCount.textContent=readyProviderCount+" / 6 Ready";
     const workflowIds=(workflows.workflows||[]).map(x=>x.id);
     const researchReady=workflowIds.includes("research") && Array.isArray(agents.agents);
     const textReady=Boolean(gemini.configured||groq.configured||local.configured);
     const scriptReady=workflowIds.includes("script") && textReady;
     const videoReady=Boolean(capabilities.storyboard_renderer&&capabilities.storyboard_renderer.available);
     const external=Array.isArray(capabilities.requires_external_integration)?capabilities.requires_external_integration:[];
     const uploadCapability=capabilities.youtube_upload||capabilities.upload_assistant||{};
     const uploadReady=Boolean(uploadCapability.available||uploadCapability.configured||capabilities.external_publishing_enabled);
     const uploadLocked=external.includes("youtube_oauth")||!uploadReady;
     const items=[
       ["Research Bot",researchReady?"Ready":"Unavailable",researchReady?"Research workflow and agent catalog verified":"Research workflow not reported by backend"],
       ["Script Generator",scriptReady?"Ready":"Blocked",scriptReady?"Script workflow and configured text provider verified":"No configured free text provider or script workflow"],
       ["Video Builder",videoReady?"Ready":"Blocked",videoReady?"Storyboard / FFmpeg renderer reported available":"Renderer capability unavailable"],
       ["Upload Assistant",uploadReady?"Ready":(uploadLocked?"Locked":"Blocked"),uploadReady?"Upload capability reported by backend":"YouTube OAuth / owner publishing capability is not configured"]
     ];
     items.forEach(([name,state,detail])=>check(name,state,detail));
     const ready=items.filter(x=>x[1]==="Ready").length;
     setRing(Math.round(ready/items.length*100));
     const missing=[["Gemini",gemini.configured],["Groq",groq.configured],["Cloudflare FLUX",cfConfigured]].filter(x=>!x[1]).map(x=>x[0]);
     updateNotification((online?"API online. ":"API unavailable. ")+ready+"/4 automation capabilities verified. "+(missing.length?"Missing configuration: "+missing.join(", ")+".":"Provider configuration checks passed."));
   }catch(error){
     ["Gemini","Groq","Ollama","Claude","ChatGPT","Cloudflare","SINTU Studio"].forEach(name=>providerCard(name,["unknown","Unavailable"],"Status API unavailable"));
     const readyCount=$("premiumToolReadyCount");if(readyCount)readyCount.textContent="— / 6";
     ["Research Bot","Script Generator","Video Builder","Upload Assistant"].forEach(name=>check(name,"Unknown","Backend status could not be verified"));
     setRing(0);
     updateNotification((online?"API online, ":"API offline, ")+"provider and automation status could not be verified.");
   }
 }
 document.querySelectorAll(".premium-topic>img").forEach(img=>img.addEventListener("error",()=>img.remove(),{once:true}));
 document.querySelectorAll("[data-category-open]").forEach(button=>{
   button.addEventListener("click",()=>{
     const id=button.getAttribute("data-category-open");
     const panel=document.querySelector('[data-category-panel="'+id+'"]');
     if(!panel)return;
     document.querySelectorAll("[data-category-panel]").forEach(node=>{if(node!==panel)node.hidden=true;});
     document.querySelectorAll("[data-category-open]").forEach(node=>node.setAttribute("aria-expanded",String(node===button)));
     panel.hidden=false;
     panel.scrollIntoView({behavior:"smooth",block:"nearest"});
   });
 });
 document.querySelectorAll("[data-category-close]").forEach(button=>button.addEventListener("click",()=>{
   const id=button.getAttribute("data-category-close");
   const panel=document.querySelector('[data-category-panel="'+id+'"]');
   if(panel)panel.hidden=true;
   document.querySelectorAll('[data-category-open="'+id+'"]').forEach(node=>node.setAttribute("aria-expanded","false"));
 }));
 document.querySelectorAll("[data-category-topic]").forEach(button=>button.addEventListener("click",()=>{
   const topic=button.getAttribute("data-category-topic")||button.textContent.trim();
   location.href="/phase1?topic="+encodeURIComponent(topic);
 }));
 document.querySelectorAll("[data-topic]").forEach(link=>{
   link.addEventListener("click",event=>{
     event.preventDefault();
     const topic=link.getAttribute("data-topic")||"";
     location.href="/phase1?topic="+encodeURIComponent(topic);
   });
 });
 const search=$("premiumSearch");
 if(search){
   search.addEventListener("input",()=>{
     const query=search.value.trim().toLocaleLowerCase();
     document.querySelectorAll(".premium-topic,.premium-tool,.studio-sidebar nav a").forEach(node=>{
       node.hidden=Boolean(query)&&!node.textContent.toLocaleLowerCase().includes(query);
     });
   });
   search.addEventListener("keydown",event=>{
     if(event.key!=="Enter")return;
     const query=search.value.trim();if(!query)return;
     location.href="/phase1?topic="+encodeURIComponent(query);
   });
 }
 const nav=document.querySelector(".premium-bottom-nav");
 function setMobileTab(tab){
   document.body.classList.toggle("mobile-tools-mode",tab==="tools");
   document.body.classList.toggle("mobile-projects-mode",tab==="projects");
   document.body.classList.toggle("mobile-profile-mode",tab==="profile");
   if(nav)nav.querySelectorAll("a").forEach(a=>a.classList.toggle("active",a.dataset.mobileTab===tab));
 }
 if(nav){
   nav.addEventListener("click",event=>{
     const link=event.target.closest("a[data-mobile-tab]");if(!link)return;
     const tab=link.dataset.mobileTab;
     event.preventDefault();
     setMobileTab(tab);
     const target=tab==="projects"?$("sintuVideoLibrary"):tab==="tools"?$("agentCatalogPanel"):tab==="profile"?$("studioPlanSettings"):null;
     if(target)window.setTimeout(()=>target.scrollIntoView({behavior:"smooth",block:"start"}),80);
     else window.scrollTo({top:0,behavior:"smooth"});
     if(tab==="projects")$("sintuVideoLibraryRefresh")?.click();
   });
 }
 if(window.matchMedia("(max-width: 767px)").matches)setMobileTab("home");
 document.querySelectorAll(".premium-action[href^='#']").forEach(link=>{
   link.addEventListener("click",event=>{
     if(!window.matchMedia("(max-width: 767px)").matches)return;
     event.preventDefault();
     setMobileTab("tools");
     const target=document.querySelector(link.getAttribute("href"));
     if(target)window.setTimeout(()=>target.scrollIntoView({behavior:"smooth",block:"start"}),80);
   });
 });
 document.querySelectorAll(".premium-tool[data-tool-target]").forEach(card=>{
   const open=()=>{
     const target=card.getAttribute("data-tool-target");
     if(window.matchMedia("(max-width: 767px)").matches)setMobileTab("tools");
     const node=document.querySelector(target);
     if(node)node.scrollIntoView({behavior:"smooth",block:"start"});
   };
   card.addEventListener("click",open);
   card.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();open();}});
 });
 document.querySelectorAll("[data-open-tools]").forEach(link=>link.addEventListener("click",event=>{
   if(window.matchMedia("(max-width: 767px)").matches){event.preventDefault();setMobileTab("tools");const target=$("agentCatalogPanel");if(target)window.setTimeout(()=>target.scrollIntoView({behavior:"smooth",block:"start"}),80);}
 }));
 const bell=$("premiumNotify"),notice=$("premiumNotifications");
 if(bell&&notice){
   bell.addEventListener("click",()=>{
     notice.hidden=!notice.hidden;
     bell.setAttribute("aria-expanded",String(!notice.hidden));
     if(!notice.hidden)notice.focus?.();
   });
   document.addEventListener("click",event=>{
     if(!notice.hidden&&!notice.contains(event.target)&&!bell.contains(event.target)){notice.hidden=true;bell.setAttribute("aria-expanded","false");}
   });
 }
 document.querySelector(".studio-sidebar")?.addEventListener("click",event=>{
   const link=event.target.closest('a[href^="#"]');if(!link||window.matchMedia("(max-width: 767px)").matches)return;
   const id=(link.getAttribute("href")||"").slice(1);if(!id)return;
   event.preventDefault();
   document.querySelectorAll("main .desktop-active-panel").forEach(node=>node.classList.remove("desktop-active-panel"));
   if(id==="dashboard"){
     document.body.classList.remove("desktop-panel-mode");
     $("dashboard")?.scrollIntoView({behavior:"smooth",block:"start"});
     return;
   }
   const target=$(id);if(!target)return;
   const parent=target.parentElement;
   const topLevel=parent?.tagName==="MAIN"?target:parent;
   document.body.classList.add("desktop-panel-mode");
   topLevel.classList.add("desktop-active-panel");
   if(target!==topLevel)target.classList.add("desktop-active-panel");
   target.hidden=false;topLevel.hidden=false;
   topLevel.scrollIntoView({behavior:"smooth",block:"start"});
 });
 const toggle=$("sidebarToggle");
 if(toggle)toggle.addEventListener("click",()=>{
   const collapsed=document.body.classList.toggle("sidebar-collapsed");
   toggle.setAttribute("aria-expanded",String(!collapsed));
 });
 // Plan selector is a local UI preference only. Paid APIs stay server-gated.
 const planSelect=$("dashboardPlanSwitch"),planStatus=$("dashboardPlanStatus");
 const approval=$("studioPaidOwnerApproval");
 function refreshPlanUI(){
   const mode=planSelect?.value||"free";
   document.querySelectorAll("[data-plan-card]").forEach(card=>card.classList.toggle("is-active",card.dataset.planCard===mode));
   if(planStatus)planStatus.textContent=mode==="free"?"Free mode active (₹0). No paid requests are made.":"Pro setup selected. Paid calls remain blocked until a valid server-side API key AND explicit Owner approval are verified by the backend.";
 }
 document.querySelectorAll("[data-select-plan]").forEach(button=>button.addEventListener("click",()=>{if(planSelect){planSelect.value=button.dataset.selectPlan;refreshPlanUI();}}));
 planSelect?.addEventListener("change",refreshPlanUI); refreshPlanUI();
 function updateClipEstimate(){
   const total=[...document.querySelectorAll("[data-clip-cost]")].reduce((sum,input)=>sum+(Number(input.value)>0?Number(input.value):0),0);
   const count=[...document.querySelectorAll("[data-clip-cost]")].filter(input=>Number(input.value)>0).length;
   const out=$("studioClipEstimate");if(out)out.textContent="Estimated configured cost: ₹"+total.toFixed(2)+" per clip ("+count+" provider quote(s) entered; estimates are user-entered, not live prices).";
 }
 document.querySelectorAll("[data-clip-cost]").forEach(input=>input.addEventListener("input",updateClipEstimate));
 approval?.addEventListener("change",()=>{if(planStatus)planStatus.textContent=approval.checked?"Owner approval noted in this browser only. Server-side approval and valid API key are still mandatory.":"Paid requests remain blocked unless server-side Owner approval and a valid key are both verified.";});
 refreshDashboardStatus();
 window.setInterval(refreshDashboardStatus,60000);
})();
/* Photo Studio navigation */
document.addEventListener("DOMContentLoaded", () => {
  const nav = document.querySelector("nav");
  if (!nav || nav.querySelector('a[href="/photos"]')) return;
  const link = document.createElement("a");
  link.href = "/photos";
  link.textContent = "Photo Studio";
  nav.append(link);
});
