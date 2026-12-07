(() => {
  const state = {
    overview: null,
    episodes: [],
    logs: { events: [], files: [], tail: "" },
    jobs: [],
    activeJobId: null,
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), 3400);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { raw: text };
    }
    if (!res.ok) {
      throw new Error(data.error || data.message || `HTTP ${res.status}`);
    }
    return data;
  }

  function updateIstClock() {
    try {
      const fmt = new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        dateStyle: "medium",
        timeStyle: "medium",
      });
      $("ist-clock").textContent = `IST ${fmt.format(new Date())}`;
    } catch {
      $("ist-clock").textContent = new Date().toLocaleTimeString();
    }
  }

  function initTabs() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
        if (target === "logs") loadLogs();
      });
    });
  }

  function posterRelPath(ep) {
    if (ep.poster_path) return ep.poster_path;
    const id = String(ep.episode_id).padStart(2, "0");
    return `output/ep_${id}_${ep.slot}_poster.png`;
  }

  function videoRelPath(ep) {
    if (ep.video_path) return ep.video_path;
    const id = String(ep.episode_id).padStart(2, "0");
    return `output/ep_${id}_${ep.slot}.mp4`;
  }

  function mediaUrl(rel) {
    const clean = String(rel || "").replace(/^\/+/, "");
    return `/media/${clean}`;
  }

  function renderOverview() {
    const ov = state.overview || {};
    const counts = ov.counts || ov.status_counts || {};
    $("kpi-uploaded").textContent = counts.uploaded ?? 0;
    $("kpi-scheduled").textContent = counts.scheduled ?? 0;
    $("kpi-generated").textContent = counts.generated ?? 0;
    $("kpi-pending").textContent = counts.pending ?? 0;

    // Weeks
    const weeks = ov.weeks || ov.week_summary || [];
    const weeksArr = Array.isArray(weeks) ? weeks : Object.entries(weeks).map(([k, v]) => ({ week: k, ...v }));
    $("weeks-list").innerHTML = weeksArr
      .map((w) => {
        const total = Math.max(1, Number(w.total || 0));
        const up = Number(w.uploaded || 0);
        const sc = Number(w.scheduled || 0);
        const gn = Number(w.generated || 0);
        const label = w.week_label || `Week ${w.week} (${w.start_date || w.min_date || ""} - ${w.end_date || w.max_date || ""})`;
        return `
          <div class="week-row">
            <div class="week-top">
              <strong>${escapeHtml(label)}</strong>
              <span class="muted">${up} up • ${sc} sched • ${gn} gen • ${w.pending ?? 0} pend</span>
            </div>
            <div class="bar-track">
              <div class="bar-seg uploaded" style="width:${(up / total) * 100}%"></div>
              <div class="bar-seg scheduled" style="width:${(sc / total) * 100}%"></div>
              <div class="bar-seg generated" style="width:${(gn / total) * 100}%"></div>
            </div>
          </div>`;
      })
      .join("") || `<p class="muted">No week summary returned.</p>`;

    // Uploaders & Scheduler
    const up = ov.uploaders || ov.platforms || {};
    const platItems = [
      ["YouTube", Boolean(up.youtube?.ready ?? up.youtube)],
      ["Instagram", Boolean(up.instagram?.ready ?? up.instagram)],
      ["Facebook", Boolean(up.facebook?.ready ?? up.facebook)],
      ["Cloudinary", Boolean(up.cloudinary?.ready ?? up.cloudinary)],
    ];
    $("platforms-grid").innerHTML = platItems
      .map(([name, ok]) => `<span class="status-badge ${ok ? "ok" : "warn"}">${ok ? "✓" : "!"} ${escapeHtml(name)}</span>`)
      .join("");

    const sched = ov.scheduler || ov.windows_scheduler || {};
    if (Array.isArray(sched.tasks)) {
      $("scheduler-tasks").innerHTML = sched.tasks
        .map((t) => `<div><strong>${escapeHtml(t.name)}</strong>: <span class="muted">${escapeHtml(t.state || t.status || "Unknown")}</span></div>`)
        .join("");
    } else if (sched.raw || typeof sched === "string") {
      $("scheduler-tasks").innerHTML = `<pre style="margin:0;white-space:pre-wrap;font-size:0.78rem">${escapeHtml(sched.raw || sched)}</pre>`;
    } else {
      $("scheduler-tasks").innerHTML = `<span class="muted">07:30 &amp; 16:30 Windows Task Scheduler status loaded.</span>`;
    }

    // Series breakdown & YouTube Playlists
    const hasPlScope = Boolean(ov.has_playlist_scope ?? up.youtube?.has_playlist_scope);
    const scopeBadge = $("playlist-scope-badge");
    if (scopeBadge) {
      scopeBadge.className = `status-badge ${hasPlScope ? "ok" : "warn"}`;
      scopeBadge.textContent = hasPlScope ? "✓ Playlist Scope OK" : "! Run youtube_uploader.py --auth for Playlists";
    }
    const series = ov.series || ov.series_breakdown || [];
    const seriesArr = Array.isArray(series) ? series : Object.entries(series).map(([name, val]) => ({ series: name, ...(typeof val === "object" ? val : { total: val }) }));
    $("series-grid").innerHTML = seriesArr
      .map((s) => {
        const plUrl = s.youtube_playlist_url || (s.youtube_playlist_id ? `https://www.youtube.com/playlist?list=${s.youtube_playlist_id}` : "");
        const plLink = plUrl
          ? `<a class="pill pill-link" href="${escapeHtml(plUrl)}" target="_blank" rel="noopener">YT Playlist ↗</a>`
          : `<span class="muted">Not synced yet</span>`;
        const modeTag = s.use_mascot ? "Animated + Mascot" : "Storybook AI";
        const timeTag = s.publish_time_ist ? `${escapeHtml(s.publish_time_ist)} IST • ` : "";
        return `
        <div class="series-item">
          <div style="font-weight:700;font-size:0.88rem">${escapeHtml(s.playlist_name || s.series || s.name)}</div>
          <div class="muted" style="margin-top:4px">${timeTag}${modeTag} • ${s.total ?? 0} eps (${s.uploaded ?? 0} up)</div>
          <div style="margin-top:6px">${plLink}</div>
        </div>`;
      })
      .join("") || `<p class="muted">No series breakdown available.</p>`;

    // Today & Up Next
    const todaySlots = ov.today || ov.today_slots || [];
    const upcomingSlots = ov.upcoming || ov.upcoming_slots || [];
    const combined = [...todaySlots, ...upcomingSlots].slice(0, 8);
    $("upnext-grid").innerHTML = combined
      .map((ep) => {
        const st = ep.status || "pending";
        return `
          <div class="slot-card">
            <div class="slot-meta">
              <span>Day ${ep.day} • ${escapeHtml(ep.scheduled_date || "")} • ${escapeHtml((ep.slot || "").toUpperCase())}</span>
              <span class="pill pill-${escapeHtml(st)}">${escapeHtml(st)}</span>
            </div>
            <div class="slot-title">#${ep.sequence_no ?? ep.episode_id}: ${escapeHtml(ep.title)}</div>
            <div class="btn-group wrap" style="margin-top:auto">
              <button class="btn btn-sm btn-teal" data-action="generate_poster" data-ep="${ep.episode_id}">Poster</button>
              <button class="btn btn-sm btn-ghost" data-action="dry_run_slot" data-ep="${ep.episode_id}" data-day="${ep.day}" data-slot="${ep.slot}">Dry-Run</button>
              <button class="btn btn-sm btn-accent" data-action="run_slot" data-ep="${ep.episode_id}" data-day="${ep.day}" data-slot="${ep.slot}">Run Live</button>
              <button class="btn btn-sm btn-ghost" data-edit="${ep.episode_id}">Edit</button>
            </div>
          </div>`;
      })
      .join("") || `<p class="muted">No upcoming slots found.</p>`;
  }

  function populateSeriesFilter() {
    const sel = $("filter-series");
    const cur = sel.value;
    const unique = [...new Set(state.episodes.map((e) => e.series).filter(Boolean))];
    sel.innerHTML = `<option value="all">All Series</option>` + unique.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
    if (unique.includes(cur)) sel.value = cur;
  }

  function renderEpisodes() {
    const q = $("ep-search").value.trim().toLowerCase();
    const wk = $("filter-week").value;
    const st = $("filter-status").value;
    const sr = $("filter-series").value;
    const sl = $("filter-slot").value;

    const filtered = state.episodes.filter((ep) => {
      if (wk !== "all" && String(ep.week) !== wk) return false;
      if (st !== "all" && ep.status !== st) return false;
      if (sr !== "all" && ep.series !== sr) return false;
      if (sl !== "all" && ep.slot !== sl) return false;
      if (q) {
        const hay = `${ep.episode_id} ${ep.sequence_no} ${ep.title} ${ep.hook} ${ep.takeaway}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    $("ep-count-label").textContent = `${filtered.length} / ${state.episodes.length} episodes`;
    $("episodes-grid").innerHTML = filtered
      .map((ep) => {
        const poster = ep.poster_exists ? `<img src="${mediaUrl(posterRelPath(ep))}" alt="Poster" loading="lazy"/>` : `<span class="muted">No Poster Yet</span>`;
        const links = [
          ep.youtube_url ? `<a class="pill pill-link" href="${escapeHtml(ep.youtube_url)}" target="_blank">YouTube ↗</a>` : "",
          ep.instagram_url ? `<a class="pill pill-link" href="${escapeHtml(ep.instagram_url)}" target="_blank">Instagram ↗</a>` : "",
          ep.facebook_url ? `<a class="pill pill-link" href="${escapeHtml(ep.facebook_url)}" target="_blank">Facebook ↗</a>` : "",
        ].join("");
        return `
          <div class="ep-card">
            <div class="ep-thumb">
              ${poster}
              <span class="ep-seq">Seq ${ep.sequence_no ?? "-"} • Ep ${ep.episode_id}</span>
            </div>
            <div class="ep-body">
              <div class="slot-meta">
                <span>Day ${ep.day} (${escapeHtml(ep.scheduled_date || "")}) • ${escapeHtml((ep.slot || "").toUpperCase())}</span>
                <span class="pill pill-${escapeHtml(ep.status || "pending")}">${escapeHtml(ep.status || "pending")}</span>
              </div>
              <div class="slot-title">${escapeHtml(ep.title)}</div>
              <div class="muted">${escapeHtml((ep.series || "").split(":")[0])} • Playlist #${ep.playlist_order ?? "-"}</div>
              <div class="ep-links">
                ${links}
                <button class="btn btn-sm btn-ghost right-align" data-edit="${ep.episode_id}">Edit / Preview</button>
              </div>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderTravelPreview() {
    const startDate = $("sched-start-date").value;
    const days = Math.max(1, Math.min(30, Number($("sched-days").value || 3)));
    if (!startDate) return;

    const start = new Date(`${startDate}T00:00:00Z`);
    const end = new Date(start.getTime() + (days - 1) * 86400000);
    const endIso = end.toISOString().slice(0, 10);

    const matching = state.episodes.filter((ep) => ep.scheduled_date >= startDate && ep.scheduled_date <= endIso);
    $("sched-preview-count").textContent = `${matching.length} slots (${startDate} → ${endIso})`;
    $("sched-preview-list").innerHTML = matching
      .map((ep) => `
        <div class="slot-card" style="padding:10px 12px">
          <div class="slot-meta">
            <span>${escapeHtml(ep.scheduled_date)} • ${escapeHtml((ep.slot || "").toUpperCase())}</span>
            <span class="pill pill-${escapeHtml(ep.status)}">${escapeHtml(ep.status)}</span>
          </div>
          <div style="font-weight:600;font-size:0.88rem">Ep ${ep.episode_id}: ${escapeHtml(ep.title)}</div>
        </div>`)
      .join("") || `<p class="muted">No episodes scheduled in this date window.</p>`;
  }

  function populateSettingsForm() {
    const ov = state.overview || {};
    const s = ov.settings || {};
    if (s.YOUTUBE_DEFAULT_PRIVACY) $("set-yt-privacy").value = s.YOUTUBE_DEFAULT_PRIVACY;
    if (s.TTS_PROVIDER) $("set-tts-provider").value = s.TTS_PROVIDER;
    if (s.GEMINI_TTS_VOICE) $("set-gemini-voice").value = s.GEMINI_TTS_VOICE;
    if (s.VISUAL_PROVIDER) $("set-visual-provider").value = s.VISUAL_PROVIDER;
    if (s.LAUNCH_START_DATE) $("set-launch-date").value = s.LAUNCH_START_DATE;
    if (s.TIMEZONE) $("set-timezone").value = s.TIMEZONE;
    if (typeof s.FREE_TIER_ONLY !== "undefined") {
      $("set-free-tier").checked = String(s.FREE_TIER_ONLY).toLowerCase() === "true" || s.FREE_TIER_ONLY === true;
    }

    const keys = ov.env_keys || ov.masked_keys || ov.api_keys || s;
    const badgeDefs = [
      ["Gemini TTS", keys.has_gemini_key],
      ["Groq 120B", keys.has_groq_key],
      ["Cloudflare AI", keys.has_cloudflare_ai],
      ["YT Secrets", keys.has_youtube_secrets],
      ["YouTube Token", keys.has_youtube_token],
      ["IG User ID", keys.has_ig_user_id],
      ["FB Page ID", keys.has_fb_page_id],
      ["Meta Token", keys.has_meta_token],
      ["Cloudinary", keys.has_cloudinary_url ?? keys.has_cloudinary],
    ].filter(([, v]) => typeof v !== "undefined");

    $("api-key-badges").innerHTML = badgeDefs
      .map(([k, ok]) => `<span class="status-badge ${ok ? "ok" : "off"}">${ok ? "✓" : "✕"} ${escapeHtml(k)}</span>`)
      .join("");
  }

  function renderLogs() {
    const files = state.logs.files || [];
    const sel = $("log-file-select");
    const prev = sel.value;
    sel.innerHTML = files
      .map((f) => {
        const fname = typeof f === "string" ? f : f.name;
        const label = typeof f === "string" ? f : `${f.name} (${f.size_bytes ?? 0} B)`;
        return `<option value="${escapeHtml(fname)}">${escapeHtml(label)}</option>`;
      })
      .join("");
    const names = files.map((f) => (typeof f === "string" ? f : f.name));
    if (names.includes(prev)) sel.value = prev;
    else if (state.logs.selected_file && names.includes(state.logs.selected_file)) sel.value = state.logs.selected_file;
    $("log-file-tail").textContent = state.logs.tail || "(No log content)";

    const q = $("events-filter").value.trim().toLowerCase();
    const events = (state.logs.events || []).filter((ev) => {
      if (!q) return true;
      return JSON.stringify(ev).toLowerCase().includes(q);
    });
    $("events-tbody").innerHTML = events
      .map((ev) => `
        <tr>
          <td>${escapeHtml(ev.timestamp || "")}</td>
          <td><code>${escapeHtml(ev.event_type || "")}</code></td>
          <td>${ev.episode_id ? `Ep ${ev.episode_id} [${escapeHtml(ev.slot || "")}]` : "global"}</td>
          <td><span class="pill pill-${ev.status === "ok" ? "uploaded" : ev.status === "error" ? "pending" : "generated"}">${escapeHtml(ev.status || "")}</span></td>
          <td class="muted">${escapeHtml(ev.details ? JSON.stringify(ev.details) : "")}</td>
        </tr>`)
      .join("");
  }

  function updateMeters() {
    const tLen = $("m-yt-title").value.length;
    const tEl = $("m-yt-title-meter");
    tEl.textContent = `${tLen} / 75`;
    tEl.classList.toggle("warn", tLen > 75);

    const tags = $("m-yt-tags").value.split(",").map((x) => x.trim()).filter(Boolean);
    const joinedLen = tags.join(",").length;
    const gEl = $("m-yt-tags-meter");
    gEl.textContent = `${tags.length} tags • ${joinedLen} / 460 chars`;
    gEl.classList.toggle("warn", joinedLen > 460 || tags.length < 12 || tags.length > 16);
  }

  function openModal(epId) {
    const ep = state.episodes.find((e) => Number(e.episode_id) === Number(epId));
    if (!ep) return;
    $("m-ep-id").value = ep.episode_id;
    $("modal-heading").textContent = `Ep ${ep.episode_id}: ${ep.title}`;
    $("modal-sub").textContent = `Seq ${ep.sequence_no ?? "-"} • Day ${ep.day} (${ep.scheduled_date || ""}) • ${ep.slot} • ${ep.series}`;

    $("m-title").value = ep.title || "";
    $("m-status").value = ep.status || "pending";
    $("m-date").value = ep.scheduled_date || "";
    $("m-slot").value = ep.slot || "morning";
    $("m-hook").value = ep.hook || "";
    $("m-takeaway").value = ep.takeaway || "";
    $("m-visual").value = ep.visual_idea || "";
    $("m-yt-title").value = ep.youtube_title || "";
    $("m-yt-desc").value = ep.youtube_description || "";
    $("m-yt-tags").value = Array.isArray(ep.youtube_tags) ? ep.youtube_tags.join(", ") : "";
    $("m-ig-caption").value = ep.instagram_caption || "";
    $("m-yt-url").value = ep.youtube_url || "";
    $("m-ig-url").value = ep.instagram_url || "";
    $("m-fb-url").value = ep.facebook_url || "";
    $("modal-save-msg").textContent = "";

    $("modal-video-wrap").innerHTML = ep.video_exists
      ? `<video controls preload="metadata" src="${escapeHtml(ep.video_url || mediaUrl(videoRelPath(ep)))}"></video>`
      : `<div class="muted" style="padding:28px 8px">No video rendered yet</div>`;
    $("modal-poster-wrap").innerHTML = ep.poster_exists
      ? `<img src="${escapeHtml(ep.poster_url || mediaUrl(posterRelPath(ep)))}?t=${Date.now()}" alt="Poster"/>`
      : `<div class="muted" style="padding:18px 8px">No poster generated yet</div>`;

    updateMeters();
    $("ep-modal").classList.remove("hidden");
  }

  async function refreshJobs() {
    const data = await api("/api/jobs");
    state.jobs = Array.isArray(data) ? data : data.jobs || [];
    const sel = $("job-select");
    sel.innerHTML = state.jobs.map((j) => `<option value="${escapeHtml(j.job_id)}">${escapeHtml(j.action)} (${escapeHtml(j.status)})</option>`).join("");
    if (state.activeJobId && state.jobs.some((j) => j.job_id === state.activeJobId)) {
      sel.value = state.activeJobId;
    } else if (state.jobs.length) {
      state.activeJobId = state.jobs[0].job_id;
    }

    const active = state.jobs.find((j) => j.job_id === state.activeJobId) || state.jobs[0];
    const running = state.jobs.find((j) => j.status === "running");
    const pill = $("job-pill");
    pill.classList.remove("idle", "running", "done", "error");

    if (running) {
      pill.classList.add("running");
      $("job-pill-text").textContent = `Running: ${running.action}`;
    } else if (active) {
      pill.classList.add(active.status === "error" || active.status === "failed" ? "error" : "done");
      $("job-pill-text").textContent = `Last: ${active.action} (${active.status})`;
    } else {
      pill.classList.add("idle");
      $("job-pill-text").textContent = "Idle";
    }

    if (active) {
      $("console-job-meta").textContent = `${active.job_id} • ${active.status}${active.exit_code !== undefined && active.exit_code !== null ? ` (exit ${active.exit_code})` : ""}`;
      $("console-output").textContent = active.output_tail || active.output || active.tail || "(No output yet)";
    }

    if (running && !state.pollTimer) {
      state.pollTimer = setInterval(async () => {
        await refreshJobs();
        if (!state.jobs.some((j) => j.status === "running")) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          await loadAll();
        }
      }, 2000);
    }
  }

  async function runAction(action, payload = {}) {
    $("console-drawer").classList.remove("hidden");
    const res = await api("/api/actions/run", {
      method: "POST",
      body: JSON.stringify({ action, ...payload }),
    });
    if (res.job_id) state.activeJobId = res.job_id;
    showToast(`Started: ${action}`);
    await refreshJobs();
  }

  async function loadLogs() {
    const file = $("log-file-select").value;
    const qs = file ? `?file=${encodeURIComponent(file)}` : "";
    const data = await api(`/api/logs${qs}`);
    state.logs = {
      events: data.events || [],
      files: data.files || [],
      selected_file: data.selected_file || "",
      tail: Array.isArray(data.tail) ? data.tail.join("\n") : data.tail || "",
    };
    renderLogs();
  }

  async function loadAll() {
    const [ov, eps] = await Promise.all([api("/api/overview"), api("/api/episodes")]);
    state.overview = ov;
    state.episodes = Array.isArray(eps) ? eps : eps.episodes || [];
    renderOverview();
    populateSeriesFilter();
    renderEpisodes();
    populateSettingsForm();
    if (!$("sched-start-date").value) {
      const firstPending = state.episodes.find((e) => e.status !== "uploaded");
      $("sched-start-date").value = (firstPending && firstPending.scheduled_date) || new Date().toISOString().slice(0, 10);
    }
    renderTravelPreview();
    await refreshJobs();
  }

  function bindEvents() {
    $("btn-refresh").addEventListener("click", () => loadAll().then(() => showToast("Refreshed")));
    $("btn-preflight").addEventListener("click", () => runAction("preflight"));
    $("btn-run-catchup").addEventListener("click", () => runAction("run_catchup"));
    $("btn-dryrun-today").addEventListener("click", () => runAction("dry_run"));
    $("btn-sync-playlists").addEventListener("click", () => runAction("sync_playlists"));
    if ($("btn-replenish-playlists")) $("btn-replenish-playlists").addEventListener("click", () => runAction("replenish_playlists"));
    $("btn-sched-install").addEventListener("click", () => runAction("scheduler_install"));
    $("btn-sched-uninstall").addEventListener("click", () => runAction("scheduler_uninstall"));
    $("job-pill").addEventListener("click", () => $("console-drawer").classList.toggle("hidden"));
    $("btn-close-console").addEventListener("click", () => $("console-drawer").classList.add("hidden"));
    $("job-select").addEventListener("change", (e) => {
      state.activeJobId = e.target.value;
      refreshJobs();
    });

    ["ep-search", "filter-week", "filter-status", "filter-series", "filter-slot"].forEach((id) => {
      $(id).addEventListener("input", renderEpisodes);
      $(id).addEventListener("change", renderEpisodes);
    });

    $("btn-swap").addEventListener("click", async () => {
      const a = Number($("swap-a").value);
      const b = Number($("swap-b").value);
      if (!a || !b || a === b) return showToast("Enter two distinct Episode IDs to swap.");
      try {
        await api("/api/episodes/swap", { method: "POST", body: JSON.stringify({ ep_a: a, ep_b: b }) });
        showToast(`Swapped Ep ${a} ↔ Ep ${b}`);
        await loadAll();
      } catch (err) {
        showToast(`Swap failed: ${err.message}`);
      }
    });

    document.body.addEventListener("click", (e) => {
      const editBtn = e.target.closest("[data-edit]");
      if (editBtn) openModal(editBtn.dataset.edit);

      const actBtn = e.target.closest("[data-action]");
      if (actBtn) {
        const act = actBtn.dataset.action;
        if (act === "generate_poster") runAction("generate_poster", { episode_id: Number(actBtn.dataset.ep) });
        if (act === "run_slot") runAction("run_slot", { day: Number(actBtn.dataset.day), slot: actBtn.dataset.slot, dry_run: false });
        if (act === "dry_run_slot") runAction("run_slot", { day: Number(actBtn.dataset.day), slot: actBtn.dataset.slot, dry_run: true });
      }
    });

    $("btn-close-modal").addEventListener("click", () => $("ep-modal").classList.add("hidden"));
    $("ep-modal").addEventListener("click", (e) => {
      if (e.target === $("ep-modal")) $("ep-modal").classList.add("hidden");
    });
    $("m-yt-title").addEventListener("input", updateMeters);
    $("m-yt-tags").addEventListener("input", updateMeters);

    $("btn-modal-poster").addEventListener("click", () => runAction("generate_poster", { episode_id: Number($("m-ep-id").value) }));
    $("btn-modal-dryrun").addEventListener("click", () => {
      const ep = state.episodes.find((x) => Number(x.episode_id) === Number($("m-ep-id").value));
      if (ep) runAction("run_slot", { day: ep.day, slot: ep.slot, dry_run: true });
    });
    $("btn-modal-live").addEventListener("click", () => {
      const ep = state.episodes.find((x) => Number(x.episode_id) === Number($("m-ep-id").value));
      if (ep) runAction("run_slot", { day: ep.day, slot: ep.slot, dry_run: false });
    });

    $("modal-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const epId = Number($("m-ep-id").value);
      const body = {
        title: $("m-title").value.trim(),
        status: $("m-status").value,
        scheduled_date: $("m-date").value,
        slot: $("m-slot").value,
        hook: $("m-hook").value.trim(),
        takeaway: $("m-takeaway").value.trim(),
        visual_idea: $("m-visual").value.trim(),
        youtube_title: $("m-yt-title").value.trim(),
        youtube_description: $("m-yt-desc").value.trim(),
        youtube_tags: $("m-yt-tags").value.split(",").map((x) => x.trim()).filter(Boolean),
        instagram_caption: $("m-ig-caption").value.trim(),
        youtube_url: $("m-yt-url").value.trim() || null,
        instagram_url: $("m-ig-url").value.trim() || null,
        facebook_url: $("m-fb-url").value.trim() || null,
      };
      try {
        await api(`/api/episodes/${epId}`, { method: "POST", body: JSON.stringify(body) });
        $("modal-save-msg").textContent = "Saved!";
        showToast(`Saved Ep ${epId}`);
        await loadAll();
      } catch (err) {
        $("modal-save-msg").textContent = `Error: ${err.message}`;
      }
    });

    $("sched-start-date").addEventListener("change", renderTravelPreview);
    $("sched-days").addEventListener("input", renderTravelPreview);
    $("travel-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runAction("schedule_days", {
        date: $("sched-start-date").value,
        days: Number($("sched-days").value),
        ig_mode: $("sched-ig-mode").value,
        dry_run: $("sched-dry-run").checked,
      });
    });

    $("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = {
        YOUTUBE_DEFAULT_PRIVACY: $("set-yt-privacy").value,
        TTS_PROVIDER: $("set-tts-provider").value,
        GEMINI_TTS_VOICE: $("set-gemini-voice").value.trim(),
        VISUAL_PROVIDER: $("set-visual-provider").value,
        LAUNCH_START_DATE: $("set-launch-date").value,
        TIMEZONE: $("set-timezone").value.trim(),
        FREE_TIER_ONLY: $("set-free-tier").checked ? "true" : "false",
      };
      try {
        await api("/api/settings", { method: "POST", body: JSON.stringify(body) });
        showToast("Settings saved to .env");
        await loadAll();
      } catch (err) {
        showToast(`Save failed: ${err.message}`);
      }
    });

    $("log-file-select").addEventListener("change", loadLogs);
    $("events-filter").addEventListener("input", renderLogs);
    $("btn-reload-logs").addEventListener("click", loadLogs);
  }

  initTabs();
  bindEvents();
  updateIstClock();
  setInterval(updateIstClock, 1000);
  loadAll().catch((err) => showToast(`Init error: ${err.message}`));
})();
