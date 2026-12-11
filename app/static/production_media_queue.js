/* Owner-scoped durable media queue monitor for the SINTU mobile studio. */
(() => {
  const root = document.getElementById("productionMediaQueuePanel");
  if (!root) return;
  const jobsNode = document.getElementById("productionMediaQueueJobs");
  const healthNode = document.getElementById("productionMediaQueueHealth");
  const refreshButton = document.getElementById("refreshProductionMediaQueue");
  let busy = false;
  let timer = null;
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
  }[char]));
  const when = value => {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
  };
  const statusLabel = value => ({
    queued:"Queue mein", running:"Render chal raha hai", completed:"Complete",
    cancelled:"Cancelled", dead_letter:"Retry limit khatam"
  }[value] || value || "Unknown");
  async function refresh() {
    if (busy || document.hidden) return;
    busy = true;
    refreshButton.disabled = true;
    try {
      const response = await fetch("/api/production/media-jobs?limit=40", {
        credentials:"same-origin", headers:{"Accept":"application/json"}
      });
      const data = await response.json().catch(() => ({}));
      if (response.status === 401 || response.status === 403) {
        healthNode.textContent = "Owner login required. Is panel ka queue data sirf Owner dekh sakta hai.";
        jobsNode.replaceChildren();
        return;
      }
      if (!response.ok) throw new Error(data.detail || "Queue load nahi ho payi.");
      const worker = data.worker || {};
      healthNode.textContent = "Media worker: " + (worker.running ? "running" : "stopped")
        + " · Completed: " + (worker.completed ?? 0)
        + " · Failed/retried: " + (worker.failed_or_retried ?? 0)
        + " · Last poll: " + when(worker.last_poll_at)
        + (worker.last_error ? " · Error: " + worker.last_error : "");
      const jobs = Array.isArray(data.jobs) ? data.jobs : [];
      if (!jobs.length) {
        jobsNode.innerHTML = '<p class="muted">Abhi koi media job nahi hai.</p>';
        return;
      }
      jobsNode.innerHTML = jobs.map(job => {
        const canCancel = ["queued","running"].includes(job.status);
        const issue = job.last_error ? '<p class="muted">Last error: '+esc(job.last_error)+'</p>' : "";
        const attempts = Number(job.attempts || 0) + "/" + Number(job.max_attempts || 0);
        const progress = job.progress || {};
        const sceneProgress = Number(progress.scene_completed || 0);
        const sceneTotal = Number(progress.scene_total || 0);
        const videoSceneProgress = Number(progress.video_scene_completed || 0);
        const videoSceneTotal = Number(progress.video_scene_total || 0);
        const renderPercent = Number.isFinite(Number(progress.render_percent)) ? Math.max(0, Math.min(100, Number(progress.render_percent))) : null;
        const assetLine = progress.asset_type
          ? '<small>'+esc(progress.asset_type === "voice" ? "Voice" : progress.asset_type === "music" ? "Music" : progress.asset_type)
            + ': '+esc(progress.asset_completed || 0)+' / '+esc(progress.asset_total || 1)
            +(progress.asset_reused ? ' · Retry se reused' : '')+'</small>' : '';
        const history = Array.isArray(job.progress_history) ? job.progress_history.slice(-6) : [];
        const timeline = history.length
          ? '<details class="media-progress-history"><summary>Recent activity ('+history.length+')</summary><ol>'
            + history.map(event => '<li><b>'+esc(event.phase || "stage")+'</b> · '+esc(event.detail || "")
              +(event.scene_completed && event.scene_total ? ' <small>Scene '+esc(event.scene_completed)+'/'+esc(event.scene_total)+'</small>' : '')
              +(event.scene_image && event.scene_image.image_id ? ' <small>Image '+esc(String(event.scene_image.image_id).slice(0,8))+' · '+esc(event.scene_image.provider || "provider unavailable")
                +(event.scene_image.reference_image_id ? ' · character ref '+esc(String(event.scene_image.reference_image_id).slice(0,8)) : '')+'</small>' : '')
              +(event.character_consistency_mode ? ' <small>Character consistency: '+esc(event.character_consistency_mode === "reference_image" ? "reference image" : event.character_consistency_mode)+'</small>' : '')
              +(event.camera_direction_mode ? ' <small>Camera direction: '+esc(event.camera_direction_mode)+'</small>' : '')
              +(event.video_scene_completed && event.video_scene_total ? ' <small>AI clips '+esc(event.video_scene_completed)+'/'+esc(event.video_scene_total)+'</small>' : '')
              +(event.video_clip_attempt ? ' <small>Clip attempt '+esc(event.video_clip_attempt)+'/2'+(event.video_clip_retrying ? ' · retrying' : '')+'</small>' : '')
              +(event.scene_continuity_mode ? ' <small>Scene continuity QA: '+esc(event.scene_continuity_mode)+'</small>' : '')
              +(event.scene_transition_mode ? ' <small>Transitions: '+esc(event.scene_transition_mode)+'</small>' : '')
              +(event.clip_boundary_count !== undefined ? ' <small>Decoded clip boundaries: '+esc(event.clip_boundary_count)+' · smoothness '+esc(event.clip_boundary_smoothness || 'not measured')+'</small>' : '')
              +(event.av_sync_passed !== undefined ? ' <small>A/V sync: '+(event.av_sync_passed ? 'verified' : 'failed')+' · start offset '+esc(event.av_start_offset_seconds)+'s · duration delta '+esc(event.av_duration_delta_seconds)+'s</small>' : '')
              +(event.subtitle_cue_count !== undefined ? ' <small>Subtitle cues: '+esc(event.subtitle_cue_count)+' · Devanagari ratio '+esc(event.subtitle_hindi_ratio ?? 'not available')+'</small>' : '')
              +(event.scene_continuity_warnings ? ' <small>Continuity warnings: '+esc(JSON.stringify(event.scene_continuity_warnings))+'</small>' : '')
              +(event.scene_video_clip && event.scene_video_clip.video_id ? ' <small>Clip '+esc(String(event.scene_video_clip.video_id).slice(0,8))+' · '+esc(event.scene_video_clip.provider || "provider unavailable")+'</small>' : '')
              +(event.asset_type ? ' <small>'+esc(event.asset_type)+' '+esc(event.asset_completed || 0)+'/'+esc(event.asset_total || 1)+(event.asset_reused ? ' · reused' : '')+'</small>' : '')
              +(event.render_percent !== undefined ? ' <small>Render '+esc(event.render_percent)+'%</small>' : '')
              +'</li>').join("")+'</ol></details>' : '';
        const progressLine = progress.detail
          ? '<p>'+esc(progress.phase || "Working")+': '+esc(progress.detail)+'</p>'
            + (sceneTotal ? '<small>Scene images: '+esc(sceneProgress)+' / '+esc(sceneTotal)
              +(Number(progress.scene_images_reused || 0) ? ' · Reused on retry: '+esc(progress.scene_images_reused) : '')+'</small>' : '')
            + (progress.character_consistency_mode ? '<small>Character consistency: '+esc(progress.character_consistency_mode === "reference_image" ? "reference-image conditioning" : "shared character-bible prompt")+'</small>' : '')
            + (progress.camera_direction_mode ? '<small>Camera direction: '+esc(progress.camera_direction_mode)+'</small>' : '')
            + (progress.scene_continuity_mode ? '<small>Scene continuity QA: '+esc(progress.scene_continuity_mode)+'</small>' : '')
            + (progress.scene_transition_mode ? '<small>Transitions: '+esc(progress.scene_transition_mode)+'</small>' : '')
            + (progress.clip_boundary_count !== undefined ? '<small>Decoded clip boundaries: '+esc(progress.clip_boundary_count)+' · smoothness '+esc(progress.clip_boundary_smoothness || 'not measured')+'</small>' : '')
            + (progress.av_sync_passed !== undefined ? '<small>A/V sync: '+(progress.av_sync_passed ? 'verified' : 'failed')+' · start offset '+esc(progress.av_start_offset_seconds)+'s · duration delta '+esc(progress.av_duration_delta_seconds)+'s</small>' : '')
            + (progress.subtitle_cue_count !== undefined ? '<small>Subtitle cues: '+esc(progress.subtitle_cue_count)+' · Devanagari ratio '+esc(progress.subtitle_hindi_ratio ?? 'not available')+'</small>' : '')
            + (progress.scene_continuity_warnings ? '<small>Continuity warnings: '+esc(JSON.stringify(progress.scene_continuity_warnings))+'</small>' : '')
            + (progress.video_clip_attempt ? '<small>Current clip attempt: '+esc(progress.video_clip_attempt)+'/2'+(progress.video_clip_retrying ? ' · retrying' : '')+'</small>' : '')
            + (videoSceneTotal ? '<small>AI motion clips: '+esc(videoSceneProgress)+' / '+esc(videoSceneTotal)
              +(Number(progress.video_clips_reused || 0) ? ' · Reused on retry: '+esc(progress.video_clips_reused) : '')
              +(progress.video_clip_mode ? ' · '+esc(progress.video_clip_mode) : '')+'</small>' : '')
            + assetLine
            + (renderPercent !== null ? '<progress max="100" value="'+renderPercent+'"></progress><small>Render '+renderPercent+'%</small>' : '')
            + timeline
          : '<p class="muted">Progress checkpoints abhi shuru nahi hue.</p>';
        return '<article class="local-draft"><b>'+esc(statusLabel(job.status))+'</b>'
          +'<p>Run: '+esc(job.run_id || "—")+'</p>'
          + progressLine
          +'<small>Attempts '+esc(attempts)+' · Updated '+esc(when(progress.updated_at || job.updated_at))+'</small>'
          +issue
          +(job.cancel_requested ? '<p class="muted">Cancellation requested; worker cleanup pending.</p>' : "")
          +(canCancel ? '<div class="actions"><button class="secondary" type="button" data-cancel-media-job="'+esc(job.queue_id)+'">Cancel job</button></div>' : "")
          +'</article>';
      }).join("");
    } catch (error) {
      healthNode.textContent = "Queue unavailable: " + error.message;
    } finally {
      busy = false;
      refreshButton.disabled = false;
    }
  }
  refreshButton.addEventListener("click", refresh);
  jobsNode.addEventListener("click", async event => {
    const button = event.target.closest("[data-cancel-media-job]");
    if (!button) return;
    const jobId = button.dataset.cancelMediaJob;
    if (!jobId || !window.confirm("Is media job ki cancellation request bhejein?")) return;
    button.disabled = true;
    try {
      const response = await fetch("/api/production/media-jobs/"+encodeURIComponent(jobId)+"/cancel", {
        method:"POST", credentials:"same-origin", headers:{"Accept":"application/json"}
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Cancellation failed.");
      healthNode.textContent = data.detail || "Cancellation request recorded.";
      await refresh();
    } catch (error) {
      healthNode.textContent = "Cancellation error: " + error.message;
      button.disabled = false;
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
  refresh();
  timer = window.setInterval(refresh, 12000);
  window.addEventListener("beforeunload", () => {
    if (timer !== null) window.clearInterval(timer);
  }, {once:true});
})();
