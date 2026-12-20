
(() => {
 const $ = id => document.getElementById(id);
 const setState = (node, state, label) => {
   if (!node) return;
   node.className = "premium-state " + state;
   node.textContent = label;
 };
 const statusOf = (configured, locked=false, running=false) => {
   if (locked) return ["locked","Locked"];
   if (configured) return ["ready","Ready"];
   if (running) return ["unknown","Running · not ready"];
   return ["missing","Missing Key"];
 };
 async function getJSON(path) {
   const response = await fetch(path,{headers:{"Accept":"application/json"},cache:"no-store"});
   if (!response.ok) throw new Error(path+" HTTP "+response.status);
   return response.json();
 }
 function providerCard(name,state,detail) {
   const el=document.querySelector('[data-provider="'+name+'"]');
   if(!el)return;
   setState(el.querySelector(".premium-state"),state[0],state[1]);
   const small=el.querySelector("small");if(small)small.textContent=detail;
 }
 function check(label,state,detail) {
   const el=document.querySelector('[data-check="'+label+'"]');
   if(!el)return;
   const value=el.querySelector("b");if(value)value.textContent=state;
   const hint=el.querySelector("small");if(hint)hint.textContent=detail||"";
 }
 async function refreshDashboardStatus(){
   const health=$("health");
   try{
     await getJSON("/api/health");
     if(health){health.textContent="● Online";health.dataset.live="true";}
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
     providerCard("Groq",statusOf(Boolean(groq.configured)),groq.model||"Server configuration");
     providerCard("Ollama",statusOf(Boolean(local.configured),false,Boolean(local.service_running)),local.backend||"Local model runtime");
     providerCard("Claude",statusOf(Boolean(claude.configured),!paid),paid?"Optional provider":"Paid upgrades disabled");
     providerCard("ChatGPT",statusOf(Boolean(openai.configured),!paid),paid?"OpenAI API configuration":"Manual app bridge; API locked");
     const image=capabilities.image_generation||{};
     const cf=providers.cloudflare||providers.cloudflare_workers_ai||{};
     const cfConfigured=Boolean(cf.configured||image.cloudflare_configured||image.provider==="cloudflare_workers_ai_flux_schnell"||image.provider==="cloudflare");
     providerCard("Cloudflare",statusOf(cfConfigured,!Object.keys(cf).length),cfConfigured?"Workers AI configured":"Provider status is not exposed by the live backend");
     const workflowIds=(workflows.workflows||[]).map(x=>x.id);
     const researchReady=workflowIds.includes("research") && Array.isArray(agents.agents);
     const scriptReady=workflowIds.includes("script") && Boolean(gemini.configured||groq.configured||local.configured);
     const videoReady=Boolean(capabilities.storyboard_renderer&&capabilities.storyboard_renderer.available);
     const uploadLocked=Array.isArray(capabilities.requires_external_integration)&&capabilities.requires_external_integration.includes("youtube_oauth");
     const items=[
       ["Research Bot",researchReady?"Ready":"Unavailable",researchReady?"Research workflow endpoint available":"Research workflow not reported"],
       ["Script Generator",scriptReady?"Ready":"Blocked",scriptReady?"At least one configured text provider":"No configured free text provider"],
       ["Video Builder",videoReady?"Ready":"Blocked",videoReady?"FFmpeg renderer detected":"FFmpeg renderer unavailable"],
       ["Upload Assistant",uploadLocked?"Locked":"Check required",uploadLocked?"YouTube OAuth integration not configured":"Connection status needs verification"]
     ];
     items.forEach(([name,state,detail])=>check(name,state,detail));
     const ready=items.filter(x=>x[1]==="Ready").length;
     const pct=Math.round(ready/items.length*100);
     const ring=$("premiumAutomationRing");if(ring){ring.style.setProperty("--progress",String(pct));}
     const number=$("premiumAutomationPercent");if(number)number.textContent=pct+"%";
   }catch(error){
     ["Gemini","Groq","Ollama","Claude","ChatGPT","Cloudflare"].forEach(name=>providerCard(name,["unknown","Unavailable"],"Status API unavailable"));
     ["Research Bot","Script Generator","Video Builder","Upload Assistant"].forEach(name=>check(name,"Unknown","Backend status could not be verified"));
     const ring=$("premiumAutomationRing");if(ring)ring.style.setProperty("--progress","0");
     const number=$("premiumAutomationPercent");if(number)number.textContent="—";
   }
 }
 document.querySelectorAll("[data-topic]").forEach(link=>{
   link.addEventListener("click",event=>{
     event.preventDefault();
     const topic=link.getAttribute("data-topic")||"";
     location.href="/phase1?topic="+encodeURIComponent(topic);
   });
 });
 const search=$("premiumSearch");
 if(search)search.addEventListener("keydown",event=>{
   if(event.key!=="Enter")return;
   const query=search.value.trim();if(!query)return;
   location.href="/phase1?topic="+encodeURIComponent(query);
 });
 const nav=document.querySelector(".premium-bottom-nav");
 function setMobileTab(tab){
   document.body.classList.toggle("mobile-tools-mode",tab==="tools");
   document.body.classList.toggle("mobile-projects-mode",tab==="projects");
   if(nav)nav.querySelectorAll("a").forEach(a=>a.classList.toggle("active",a.dataset.mobileTab===tab));
 }
 if(nav){
   nav.addEventListener("click",event=>{
     const link=event.target.closest("a[data-mobile-tab]");if(!link)return;
     const tab=link.dataset.mobileTab;
     if(tab==="profile")return;
     event.preventDefault();
     setMobileTab(tab==="projects"?"tools":tab);
     if(tab==="projects"){
       const target=document.getElementById("offlineMediaPanel");
       if(target)window.setTimeout(()=>target.scrollIntoView({behavior:"smooth",block:"start"}),80);
     }else window.scrollTo({top:0,behavior:"smooth"});
   });
 }
 document.querySelectorAll(".premium-action[href^='#']").forEach(link=>{
   link.addEventListener("click",event=>{
     if(!window.matchMedia("(max-width: 767px)").matches)return;
     event.preventDefault();
     setMobileTab("tools");
     const target=document.querySelector(link.getAttribute("href"));
     if(target)window.setTimeout(()=>target.scrollIntoView({behavior:"smooth",block:"start"}),80);
   });
 });
 document.querySelectorAll(".premium-action[href^='/phase']").forEach(link=>{
   link.addEventListener("click",()=>setMobileTab("home"));
 });
 refreshDashboardStatus();
 window.setInterval(refreshDashboardStatus,60000);
})();
