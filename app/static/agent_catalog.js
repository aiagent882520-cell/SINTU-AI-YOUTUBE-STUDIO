(() => {
 "use strict";
 const $ = id => document.getElementById(id);
 const state = {agents:[], pipeline:[], localConfigured:false, recentRuns:[]};
 const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
 async function api(path, options={}) {
   const response = await fetch(path,{credentials:"same-origin",cache:"no-store",...options,headers:{"Accept":"application/json","Content-Type":"application/json",...(options.headers||{})}});
   const data = await response.json().catch(()=>({}));
   if(!response.ok) throw new Error(data.detail || path+" HTTP "+response.status);
   return data;
 }
 function category(name) {
   const n=name.toLowerCase();
   if(/security|privacy|cyber|copyright|fact checker|qa|quality|compliance/.test(n)) return "security";
   if(/youtube|publisher|social media|scheduler|distribution|analytics|ctr|revenue|sponsorship|affiliate|hashtag|thumbnail|title|description|comment|reply|spam|community/.test(n)) return "publishing";
   if(/voice|narrat|music|sound|audio|subtitle|recording/.test(n)) return "audio";
   if(/video editor|editor|render|editing|color correction|compositing/.test(n)) return "editing";
   if(/motion graphics|visual effects|animation|filmmak|cinemat|image generator|3d|2d|thumbnail designer|visual|graphic|character/.test(n)) return "visual";
   if(/research|fact|trend|competitor|keyword|topic predictor/.test(n)) return "research";
   if(/script|story|language|course|lesson|educational|quiz|content planner|audience|channel strategist/.test(n)) return "writing";
   return "management";
 }
 const labels={research:"Research & Facts",writing:"Writing & Strategy",visual:"Visual & Animation",audio:"Voice & Audio",editing:"Editing & Quality",publishing:"Publishing & Analytics",management:"Management & System",security:"Security & Compliance"};
 function mission(name) {
   const c=category(name);
   const map={
    research:"विषय पर स्रोत, तथ्य और खोज-संबंधी जानकारी जुटाता है।",
    writing:"स्क्रिप्ट, कहानी और दर्शकों के अनुसार सामग्री तैयार करता है।",
    visual:"दृश्य, चित्र, animation और shot की योजना बनाता है।",
    audio:"आवाज़, narration, संगीत, sound और subtitles पर काम करता है।",
    editing:"वीडियो संपादन, गुणवत्ता जाँच और final output की तैयारी करता है।",
    publishing:"YouTube, वितरण, SEO और प्रदर्शन विश्लेषण में सहायता करता है।",
    management:"काम को क्रमबद्ध करता है और production workflow संभालता है।",
    security:"सुरक्षा, privacy, copyright और compliance की जाँच करता है।"
   };
   return map[c];
 }
 function phaseFor(name) {
   const c=category(name);
   if(c==="research") return "/phase1?focus=research";
   if(c==="writing") return "/phase1";
   if(c==="visual"||c==="audio"||c==="editing") return "/phase2";
   if(c==="publishing") return /analytics|ctr|revenue/.test(name.toLowerCase())?"#youtubeAnalyticsPanel":"#youtubeAdminPanel";
   if(c==="security") return "#agentOperationsPanel";
   return "#create";
 }
 function roleStatus(agent) {
   const active=state.recentRuns.some(run=>["running","reviewing"].includes(String(run.status).toLowerCase()) && String(run.current_role||"").toLowerCase()===agent.name.toLowerCase());
   if(active) return ["active","Active"];
   if(agent.external_integration) return ["needs-key","Needs Key"];
   if(!state.localConfigured) return ["needs-key","Needs local model"];
   return ["ready","Ready · on-demand"];
 }
 function renderAgents() {
   const root=$("agentCatalogCards"); if(!root)return;
   const q=($("agentCatalogSearch")?.value||"").trim().toLocaleLowerCase();
   const filter=$("agentCatalogFilter")?.value||"all";
   const rows=state.agents.filter(agent=>{
     const c=category(agent.name);
     return (filter==="all"||filter===c) && (!q||(agent.name+" "+mission(agent.name)+" "+labels[c]).toLocaleLowerCase().includes(q));
   });
   $("agentCatalogCount").textContent=rows.length+" / "+state.agents.length;
   root.innerHTML=rows.map(agent=>{
     const c=category(agent.name),[kind,status]=roleStatus(agent),url=phaseFor(agent.name);
     return '<article class="agent-catalog-card" data-agent-category="'+c+'"><div class="agent-catalog-card-head"><span class="agent-catalog-number">#'+esc(agent.id)+'</span><span class="agent-live '+kind+'">'+esc(status)+'</span></div><h4>'+esc(agent.name)+'</h4><p>'+esc(mission(agent.name))+'</p><small>'+esc(labels[c])+' · On-demand role</small><a class="agent-open-link" href="'+esc(url)+'">Open related workflow →</a></article>';
   }).join("")||'<p class="muted">इस खोज या category में कोई agent नहीं मिला।</p>';
 }
 function stageRoute(stage) {
   const id=String(stage.id||"").toLowerCase();
   if(["research","fact_check","strategy","planning","intake","script","storyboard","character_bible"].includes(id)) return "/phase1?focus=research";
   if(["visual_development","generation","audio","editing","localization","branding","quality","render","package"].includes(id)) return "/phase2";
   if(id==="publishing") return "#youtubeAdminPanel";
   if(id==="analytics_earnings") return "#youtubeAnalyticsPanel";
   return "#agentOperationsPanel";
 }
 function readiness(value) {
   const map={
    owner_approval_required:["locked","Owner approval required"],
    runtime_health_check_required:["verify","Runtime health check required"],
    installation_or_credentials_required:["needs-key","Install / credentials required"],
    provider_unavailable:["blocked","Provider unavailable"],
    ready_without_external_provider:["ready","No external provider required"]
   };
   return map[value]||["unknown",String(value||"Not reported").replaceAll("_"," ")];
 }
 function renderStages() {
   const root=$("agentPipelineStages");if(!root)return;
   const q=($("agentCatalogSearch")?.value||"").trim().toLocaleLowerCase();
   const filter=$("agentCatalogFilter")?.value||"all";
   const rows=state.pipeline.filter(stage=>{
     const text=(stage.name+" "+stage.id+" "+stage.department+" "+(stage.required_capabilities||[]).join(" ")).toLocaleLowerCase();
     const c=category(stage.department||stage.id);
     return (!q||text.includes(q))&&(filter==="all"||filter===c||filter==="management"&&stage.department==="planning");
   });
   root.innerHTML=rows.map(stage=>{
     const [kind,label]=readiness(stage.readiness);
     return '<a class="agent-stage-card" href="'+esc(stageRoute(stage))+'"><div><span>STAGE '+esc(stage.sequence)+'</span><b class="agent-live '+kind+'">'+esc(label)+'</b></div><h4>'+esc(stage.name)+'</h4><p>'+esc(stage.department)+' · '+esc((stage.required_capabilities||[]).join(", ")||"No external capability required")+'</p><small>'+esc(stage.id)+' · '+esc(stage.approval==="owner_required"?"Owner approval gate":"Plan checkpoint")+'</small><strong>Open related workspace →</strong></a>';
   }).join("")||'<p class="muted">इस फ़िल्टर में कोई stage नहीं मिला।</p>';
 }
 async function refreshCatalog() {
   const summary=$("agentCatalogSummary");
   if(summary)summary.textContent="Live agent/provider status जाँचा जा रहा है…";
   const results=await Promise.allSettled([api("/api/agents"),api("/api/providers"),api("/api/admin/agent-system/status")]);
   if(results[0].status!=="fulfilled") throw results[0].reason;
   const agentData=results[0].value;
   state.agents=Array.isArray(agentData.agents)?agentData.agents:[];
   if(results[1].status==="fulfilled")state.localConfigured=Boolean(results[1].value.local?.configured);
   if(results[2].status==="fulfilled")state.recentRuns=results[2].value.recent_runs||[];
   renderAgents();renderStages();void renderProjectRuns();
   if(summary)summary.textContent=state.agents.length+" registered core roles · "+(state.localConfigured?"local model configured":"local model not configured")+
     " · "+state.recentRuns.length+" recent persisted runs. Registered roles run on demand; no background fleet is claimed.";
 }
 async function buildPipeline() {
   const button=$("agentPipelinePlan"),notice=$("agentPipelineNotice");
   const topic=$("agentCatalogTopic").value.trim(),format_id=$("agentCatalogFormat").value;
   if(!topic){notice.textContent="Pipeline plan ke liye topic likhein.";return;}
   button.disabled=true;notice.textContent="Backend se 21-stage plan aur provider readiness aa rahi hai…";
   try{
     const data=await api("/api/production-factory/plan",{method:"POST",body:JSON.stringify({topic,format_id})});
     state.pipeline=Array.isArray(data.stages)?data.stages:[];
     renderStages();
     notice.textContent=(data.pipeline_stage_count||state.pipeline.length)+" stages loaded · "+(data.stage_execution_implemented?"Stage executors reported":"Planning only: all 21 stages are not independently executable yet")+". "+(data.notice||"");
   }catch(error){notice.textContent="Pipeline plan failed: "+error.message;}
   finally{button.disabled=false;}
 }
 async function runCatalog() {
   const button=$("agentCatalogRun"),notice=$("agentCatalogRunNotice"),topic=$("agentCatalogTopic").value.trim();
   if(!topic){notice.textContent="Run start karne ke liye topic likhein.";return;}
   button.disabled=true;notice.textContent="61-agent worker/checker run queue mein save ho raha hai…";
   try{
     const data=await api("/api/admin/agent-catalog/validate",{method:"POST",body:JSON.stringify({topic})});
     const run=data.run||{};
     notice.textContent="Run queued: "+(run.id||"ID unavailable")+" · "+(run.status||"queued")+". Local Ollama unavailable hua to run pause hoga; koi paid fallback nahi.";
     await refreshCatalog();
   }catch(error){notice.textContent="Run start nahi hua: "+error.message;}
   finally{button.disabled=false;}
 }
 async function renderProjectRuns() {
   const root=$("agentCatalogProjectRuns");if(!root)return;
   const catalogRuns=state.recentRuns.filter(run=>run.format_id==="__agent_catalog__").slice(0,5);
   if(!catalogRuns.length){root.innerHTML='<p class="muted">अभी कोई 61-agent catalog run record नहीं है। Run शुरू होने पर SQLite output और checker logs यहाँ दिखेंगे।</p>';return;}
   const details=await Promise.all(catalogRuns.map(async run=>{
     try{
       const data=await api("/api/admin/agent-catalog/runs/"+encodeURIComponent(run.id));
       return {run,steps:Array.isArray(data.run?.steps)?data.run.steps:[]};
     }catch(error){return {run,steps:[],error:error.message};}
   }));
   root.innerHTML=details.map(({run,steps,error})=>{
     const recent=steps.slice(-4).reverse().map(step=>'<div class="agent-project-step"><b>'+esc(step.role||"Agent")+' · '+esc(step.step_type||"step")+' · '+esc(step.status||"unknown")+'</b><p>'+esc(String(step.output_text||step.evidence||step.issues||"No output recorded").slice(0,650))+'</p></div>').join("");
     return '<article class="agent-project-run"><b>'+esc(run.topic||run.id)+'</b><span class="agent-run-state">'+esc(run.status)+'</span><small>'+esc(run.id)+' · '+esc(run.steps_completed||0)+' saved steps · checker PASS '+esc(run.checker_passes||0)+' · FAIL '+esc(run.checker_failures||0)+'</small><small>Current role: '+esc(run.current_role||"—")+(run.error?" · "+esc(run.error):"")+'</small>'+(error?'<small>Step details: '+esc(error)+'</small>':recent||'<small>Worker output pending.</small>')+'<a class="agent-open-link" href="/static/factory.html">Open full production run details →</a></article>';
   }).join("");
 }
 $("agentCatalogSearch")?.addEventListener("input",()=>{renderAgents();renderStages();});
 $("agentCatalogFilter")?.addEventListener("change",()=>{renderAgents();renderStages();});
 $("agentCatalogRefresh")?.addEventListener("click",()=>refreshCatalog().catch(error=>{const n=$("agentCatalogSummary");if(n)n.textContent="Refresh failed: "+error.message;}));
 $("agentPipelinePlan")?.addEventListener("click",buildPipeline);
 $("agentCatalogRun")?.addEventListener("click",runCatalog);
 $("agentProjectRunsRefresh")?.addEventListener("click",()=>refreshCatalog().catch(error=>{const n=$("agentCatalogProjectRuns");if(n)n.textContent="Run history unavailable: "+error.message;}));
 refreshCatalog().catch(error=>{const n=$("agentCatalogSummary");if(n)n.textContent="Agent catalog unavailable: "+error.message;});
 buildPipeline();
})();
