/* Tiny Genius Cloud Control Panel — GitHub REST API v3 Frontend */

const STORAGE_CFG_KEY = "tg_cloud_cfg_v1";
const STORAGE_PAT_KEY = "tg_cloud_pat_v1";
const STATUS_FILE_PATH = "data/episodes_status.json";
const PLAYLISTS_FILE_PATH = "data/playlists.json";
const WORKFLOW_FILE = "tiny_genius_pipeline.yml";

const state = {
  owner: "manitejagaddam",
  repo: "tiny-genius-shorts",
  branch: "main",
  pat: "",
  connected: false,
  fileSha: null,
  statusData: null,
  playlistsData: null,
  editingEpId: null,
  runs: [],
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function getIstDateStr() {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Kolkata",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(new Date());
    const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
    return `${map.year}-${map.month}-${map.day}`;
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

function updateClock() {
  const el = $("istClock");
  if (!el) return;
  try {
    const formatted = new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date());
    el.textContent = `IST: ${formatted}`;
  } catch {
    el.textContent = `IST: ${new Date().toISOString().slice(0, 16)}`;
  }
}

function showToast(msg, kind = "ok") {
  const banner = $("toastBanner");
  banner.textContent = msg;
  banner.className = `toast ${kind}`;
  banner.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => banner.classList.add("hidden"), 6000);
}

function setConnPill(text, cls) {
  const pill = $("connPill");
  pill.textContent = text;
  pill.className = `conn-pill ${cls}`;
}

function decodeBase64Utf8(b64) {
  const clean = b64.replace(/\s+/g, "");
  const bin = atob(clean);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return new TextDecoder("utf-8").decode(bytes);
}

function encodeBase64Utf8(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function loadSavedConfig() {
  try {
    const rawCfg = localStorage.getItem(STORAGE_CFG_KEY);
    if (rawCfg) {
      const parsed = JSON.parse(rawCfg);
      if (parsed.owner) state.owner = parsed.owner;
      if (parsed.repo) state.repo = parsed.repo;
      if (parsed.branch) state.branch = parsed.branch;
    }
    state.pat = localStorage.getItem(STORAGE_PAT_KEY) || "";
  } catch {
    // Ignore storage access errors in restricted environments
  }
  $("cfgOwner").value = state.owner;
  $("cfgRepo").value = state.repo;
  $("cfgBranch").value = state.branch;
  $("cfgPat").value = state.pat;
}

function saveConfigFromInputs() {
  state.owner = $("cfgOwner").value.trim() || "manitejagaddam";
  state.repo = $("cfgRepo").value.trim() || "tiny-genius-shorts";
  state.branch = $("cfgBranch").value.trim() || "main";
  state.pat = $("cfgPat").value.trim();
  try {
    localStorage.setItem(
      STORAGE_CFG_KEY,
      JSON.stringify({ owner: state.owner, repo: state.repo, branch: state.branch })
    );
    if (state.pat) {
      localStorage.setItem(STORAGE_PAT_KEY, state.pat);
    }
  } catch {
    // Ignore storage write errors
  }
}

async function ghFetch(apiPath, options = {}) {
  if (!state.pat) {
    throw new Error("Please enter your GitHub Fine-Grained PAT first.");
  }
  const url = `https://api.github.com${apiPath}`;
  const headers = {
    Accept: "application/vnd.github+json",
    Authorization: `Bearer ${state.pat}`,
    "X-GitHub-Api-Version": "2022-11-28",
    ...(options.headers || {}),
  };
  const resp = await fetch(url, { ...options, headers });
  if (resp.status === 204) {
    return null;
  }
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { message: text };
  }
  if (!resp.ok) {
    const msg = (data && data.message) || `GitHub API HTTP ${resp.status}`;
    throw new Error(`${msg} (${resp.status})`);
  }
  return data;
}

async function syncAll() {
  saveConfigFromInputs();
  if (!state.pat) {
    setConnPill("Enter PAT to Sync", "conn-idle");
    showToast("Enter your GitHub Fine-Grained PAT and click Connect & Sync.", "err");
    return;
  }

  setConnPill("Syncing...", "conn-idle");
  try {
    const fileRes = await ghFetch(
      `/repos/${encodeURIComponent(state.owner)}/${encodeURIComponent(state.repo)}/contents/${STATUS_FILE_PATH}?ref=${encodeURIComponent(state.branch)}`
    );
    state.fileSha = fileRes.sha;
    state.statusData = JSON.parse(decodeBase64Utf8(fileRes.content));
    try {
      const plRes = await ghFetch(
        `/repos/${encodeURIComponent(state.owner)}/${encodeURIComponent(state.repo)}/contents/${PLAYLISTS_FILE_PATH}?ref=${encodeURIComponent(state.branch)}`
      );
      state.playlistsData = JSON.parse(decodeBase64Utf8(plRes.content));
    } catch {
      state.playlistsData = null;
    }
    state.connected = true;

    $("onboardingBanner").classList.add("hidden");
    setConnPill(`${state.owner}/${state.repo} (${state.branch})`, "conn-ok");
    renderAll();
    await loadWorkflowRuns();
    showToast(`Synced ${state.statusData.episodes.length} episodes from GitHub.`);
  } catch (err) {
    state.connected = false;
    setConnPill("Sync Failed", "conn-err");
    showToast(`GitHub sync error: ${err.message}`, "err");
  }
}

function getEpisodes() {
  return (state.statusData && Array.isArray(state.statusData.episodes)) ? state.statusData.episodes : [];
}

function renderAll() {
  const eps = getEpisodes();
  renderOverview(eps);
  populateSeriesFilter(eps);
  populateActionEpisodeSelect(eps);
  renderEpisodesTable();
}

function renderOverview(eps) {
  const counts = { pending: 0, generated: 0, scheduled: 0, uploaded: 0 };
  const weeks = {};
  const seriesMap = {};

  for (const ep of eps) {
    const st = ep.status || "pending";
    counts[st] = (counts[st] || 0) + 1;

    const wk = Number(ep.week || 1);
    if (!weeks[wk]) {
      weeks[wk] = {
        week: wk,
        label: ep.week_label || `Week ${wk}`,
        total: 0,
        pending: 0,
        generated: 0,
        scheduled: 0,
        uploaded: 0,
      };
    }
    weeks[wk].total += 1;
    weeks[wk][st] = (weeks[wk][st] || 0) + 1;

    const ser = ep.series || "Other";
    if (!seriesMap[ser]) {
      seriesMap[ser] = { series: ser, total: 0, uploaded: 0, scheduled: 0, generated: 0, pending: 0 };
    }
    seriesMap[ser].total += 1;
    seriesMap[ser][st] = (seriesMap[ser][st] || 0) + 1;
  }

  $("kpiUploaded").textContent = counts.uploaded;
  $("kpiScheduled").textContent = counts.scheduled;
  $("kpiGenerated").textContent = counts.generated;
  $("kpiPending").textContent = counts.pending;
  $("kpiTotalSub").textContent = `${eps.length} total episodes`;

  const startStr = (state.statusData && state.statusData.launch_start_date) || "2026-12-07";
  $("launchStartLabel").textContent = `Start: ${startStr} (2/day)`;

  const weeksEl = $("weeksProgress");
  weeksEl.innerHTML = Object.keys(weeks)
    .sort((a, b) => Number(a) - Number(b))
    .map((wkKey) => {
      const w = weeks[wkKey];
      const pctUp = (w.uploaded / w.total) * 100;
      const pctSch = (w.scheduled / w.total) * 100;
      const pctGen = (w.generated / w.total) * 100;
      return `
        <div class="week-row">
          <div class="week-meta">
            <strong>${escapeHtml(w.label)}</strong>
            <span class="muted">${w.uploaded} up · ${w.scheduled} sch · ${w.generated} gen · ${w.pending} pend (${w.total})</span>
          </div>
          <div class="progress-track">
            <div class="seg-uploaded" style="width:${pctUp}%"></div>
            <div class="seg-scheduled" style="width:${pctSch}%"></div>
            <div class="seg-generated" style="width:${pctGen}%"></div>
          </div>
        </div>
      `;
    })
    .join("");

  const todayIso = getIstDateStr();
  $("todayDateLabel").textContent = `Today: ${todayIso} (IST)`;
  const todaySlots = eps.filter((e) => e.scheduled_date === todayIso);
  const upcoming = eps.filter((e) => (e.scheduled_date || "") > todayIso && e.status !== "uploaded").slice(0, 4);
  const combined = [...todaySlots, ...upcoming];

  const todayEl = $("todayUpNext");
  if (!combined.length) {
    todayEl.innerHTML = `<p class="muted">No pending or today slots found.</p>`;
  } else {
    todayEl.innerHTML = combined
      .map((ep) => {
        const isToday = ep.scheduled_date === todayIso;
        return `
          <div class="slot-mini">
            <div>
              <div class="slot-mini-title">
                ${isToday ? '<span class="pill pill-generated">TODAY</span> ' : ""}
                Ep ${ep.episode_id}: ${escapeHtml(ep.title)}
              </div>
              <div class="muted">Day ${ep.day} · ${escapeHtml(ep.scheduled_date)} · ${escapeHtml(ep.slot)} · <span class="pill pill-${escapeHtml(ep.status)}">${escapeHtml(ep.status)}</span></div>
            </div>
            <div class="slot-mini-actions">
              <button class="btn btn-secondary btn-sm" onclick="openEditModal(${ep.episode_id})" type="button">Edit</button>
              <button class="btn btn-teal btn-sm" onclick="dispatchSingleEpisode(${ep.episode_id}, false)" type="button">Run</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  const plList = (state.playlistsData && Array.isArray(state.playlistsData.playlists)) ? state.playlistsData.playlists : [];
  const plBySeries = {};
  for (const p of plList) {
    if (p.series) plBySeries[p.series] = p;
  }

  $("seriesGrid").innerHTML = Object.values(seriesMap)
    .map((s) => {
      const pl = plBySeries[s.series] || {};
      const plUrl = pl.youtube_playlist_url || (pl.youtube_playlist_id ? `https://www.youtube.com/playlist?list=${pl.youtube_playlist_id}` : "");
      const plLink = plUrl
        ? `<a class="link-pill" href="${escapeHtml(plUrl)}" target="_blank" rel="noopener">YT Playlist ↗</a>`
        : `<span class="muted">Playlist not synced</span>`;
      const modeTag = pl.use_mascot ? "Animated + Mascot" : "Storybook AI";
      const timeTag = pl.publish_time_ist ? `${escapeHtml(pl.publish_time_ist)} IST · ` : "";
      return `
      <div class="series-card">
        <h4>${escapeHtml(pl.playlist_name || s.series)}</h4>
        <div class="muted">${timeTag}${modeTag} · ${s.total} eps · ${s.uploaded} uploaded · ${s.pending} pending</div>
        <div style="margin-top:6px">${plLink}</div>
      </div>
    `;
    })
    .join("");
}

function populateSeriesFilter(eps) {
  const sel = $("filterSeries");
  const cur = sel.value;
  const unique = [...new Set(eps.map((e) => e.series).filter(Boolean))];
  sel.innerHTML = `<option value="">All Series</option>` + unique.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
  sel.value = cur;
}

function populateActionEpisodeSelect(eps) {
  const sel = $("actionEpisodeSelect");
  const cur = sel.value;
  sel.innerHTML = eps
    .map((e) => `<option value="${e.episode_id}">#${e.sequence_no || e.episode_id} | D${e.day} ${e.slot} | Ep ${e.episode_id}: ${escapeHtml(e.title)}</option>`)
    .join("");
  if (cur) sel.value = cur;
}

function renderEpisodesTable() {
  const eps = getEpisodes();
  const tbody = $("episodesTbody");
  if (!eps.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted center-cell">Connect repository to load all 60 episodes.</td></tr>`;
    return;
  }

  const q = $("epSearch").value.trim().toLowerCase();
  const wk = $("filterWeek").value;
  const st = $("filterStatus").value;
  const sl = $("filterSlot").value;
  const ser = $("filterSeries").value;

  const filtered = eps.filter((e) => {
    if (wk && String(e.week) !== wk) return false;
    if (st && e.status !== st) return false;
    if (sl && e.slot !== sl) return false;
    if (ser && e.series !== ser) return false;
    if (q) {
      const hay = `${e.episode_id} ${e.title} ${e.hook} ${e.youtube_title || ""} ${(e.youtube_tags || []).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted center-cell">No episodes match your current filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((e) => {
      const links = [
        e.youtube_url ? `<a class="link-pill" href="${escapeHtml(e.youtube_url)}" target="_blank" rel="noopener">YT</a>` : "",
        e.instagram_url ? `<a class="link-pill" href="${escapeHtml(e.instagram_url)}" target="_blank" rel="noopener">IG</a>` : "",
        e.facebook_url ? `<a class="link-pill" href="${escapeHtml(e.facebook_url)}" target="_blank" rel="noopener">FB</a>` : "",
      ]
        .filter(Boolean)
        .join("");

      return `
        <tr>
          <td><strong>#${e.sequence_no || "-"}</strong><br><span class="muted">Ep ${e.episode_id}</span></td>
          <td>Day ${e.day}<br><span class="muted">${escapeHtml(e.scheduled_date || "")}</span><br><span class="muted">${escapeHtml(e.slot)}</span></td>
          <td><strong>${escapeHtml(e.title)}</strong><br><span class="muted">${escapeHtml((e.hook || "").slice(0, 95))}</span></td>
          <td class="muted">${escapeHtml((e.series || "").split(":").pop().trim())}<br><span class="muted">Playlist #${e.playlist_order || "-"}</span></td>
          <td><span class="pill pill-${escapeHtml(e.status)}">${escapeHtml(e.status)}</span></td>
          <td>${links || '<span class="muted">—</span>'}</td>
          <td>
            <div class="btn-row">
              <button class="btn btn-secondary btn-sm" onclick="openEditModal(${e.episode_id})" type="button">Edit</button>
              <button class="btn btn-teal btn-sm" onclick="dispatchSingleEpisode(${e.episode_id}, false)" type="button">Run</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function updateMeters() {
  const ytTitle = $("edYtTitle").value;
  const tLen = ytTitle.length;
  const tMeter = $("ytTitleMeter");
  tMeter.textContent = `${tLen} / 75`;
  tMeter.className = tLen > 75 ? "meter over" : "meter";

  const tags = $("edYtTags").value
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  const joinedLen = tags.join(",").length;
  const tagMeter = $("ytTagsMeter");
  tagMeter.textContent = `${tags.length} tags · ${joinedLen} / 460 chars`;
  tagMeter.className = joinedLen > 460 ? "meter over" : "meter";
}

window.openEditModal = function openEditModal(epId) {
  const ep = getEpisodes().find((e) => Number(e.episode_id) === Number(epId));
  if (!ep) return;
  state.editingEpId = ep.episode_id;

  $("modalTitle").textContent = `Edit Ep ${ep.episode_id} (#${ep.sequence_no || "-"})`;
  $("modalSub").textContent = `Day ${ep.day} · ${ep.scheduled_date} (${ep.slot}) · ${ep.series}`;
  $("edStatus").value = ep.status || "pending";
  $("edTitle").value = ep.title || "";
  $("edHook").value = ep.hook || "";
  $("edTakeaway").value = ep.takeaway || "";
  $("edYtTitle").value = ep.youtube_title || "";
  $("edYtDesc").value = ep.youtube_description || "";
  $("edYtTags").value = Array.isArray(ep.youtube_tags) ? ep.youtube_tags.join(", ") : (ep.youtube_tags || "");
  $("edIgCaption").value = ep.instagram_caption || "";
  updateMeters();

  $("editModal").classList.remove("hidden");
};

function closeEditModal() {
  $("editModal").classList.add("hidden");
  state.editingEpId = null;
}

async function handleSaveEpisode(evt) {
  evt.preventDefault();
  if (!state.statusData || state.editingEpId == null) return;

  const ytTitle = $("edYtTitle").value.trim();
  if (ytTitle.length > 75) {
    showToast(`YouTube title must be <= 75 chars (currently ${ytTitle.length}).`, "err");
    return;
  }
  const tags = $("edYtTags").value
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  if (tags.join(",").length > 460) {
    showToast(`YouTube tags joined length must be <= 460 chars.`, "err");
    return;
  }

  const btn = $("saveEpisodeBtn");
  btn.disabled = true;
  btn.textContent = "Committing...";

  try {
    const ep = getEpisodes().find((e) => Number(e.episode_id) === Number(state.editingEpId));
    ep.status = $("edStatus").value;
    ep.title = $("edTitle").value.trim();
    ep.hook = $("edHook").value.trim();
    ep.takeaway = $("edTakeaway").value.trim();
    ep.youtube_title = ytTitle;
    ep.youtube_description = $("edYtDesc").value.trim();
    ep.youtube_tags = tags;
    ep.instagram_caption = $("edIgCaption").value.trim();
    ep.updated_at = new Date().toISOString();

    const jsonStr = JSON.stringify(state.statusData, null, 2) + "\n";
    const putRes = await ghFetch(
      `/repos/${encodeURIComponent(state.owner)}/${encodeURIComponent(state.repo)}/contents/${STATUS_FILE_PATH}`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: `Update Ep ${ep.episode_id} metadata via Tiny Genius Cloud UI`,
          content: encodeBase64Utf8(jsonStr),
          sha: state.fileSha,
          branch: state.branch,
        }),
      }
    );

    state.fileSha = putRes.content.sha;
    renderAll();
    closeEditModal();
    showToast(`Committed updates for Ep ${ep.episode_id} to ${state.branch}.`);
  } catch (err) {
    showToast(`Commit failed (try Sync Now if SHA changed): ${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Save & Commit to GitHub";
  }
}

async function dispatchWorkflow(inputs) {
  saveConfigFromInputs();
  if (!state.pat) {
    showToast("Connect with your GitHub PAT first.", "err");
    return;
  }
  try {
    await ghFetch(
      `/repos/${encodeURIComponent(state.owner)}/${encodeURIComponent(state.repo)}/actions/workflows/${WORKFLOW_FILE}/dispatches`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ref: state.branch,
          inputs,
        }),
      }
    );
    showToast(`Dispatched GitHub Action: ${inputs.action} (dry_run=${inputs.dry_run}).`);
    setTimeout(loadWorkflowRuns, 2200);
  } catch (err) {
    showToast(`Dispatch failed: ${err.message}`, "err");
  }
}

window.dispatchSingleEpisode = function dispatchSingleEpisode(epId, dryRun) {
  const ep = getEpisodes().find((e) => Number(e.episode_id) === Number(epId));
  if (!ep) return;
  dispatchWorkflow({
    action: "run_slot",
    day: String(ep.day),
    date: String(ep.scheduled_date || ""),
    slot: String(ep.slot || "morning"),
    schedule_days: "",
    ig_schedule_mode: "queue",
    dry_run: dryRun ? "true" : "false",
  });
};

async function loadWorkflowRuns() {
  if (!state.pat) return;
  const container = $("runsContainer");
  try {
    const res = await ghFetch(
      `/repos/${encodeURIComponent(state.owner)}/${encodeURIComponent(state.repo)}/actions/runs?per_page=12`
    );
    state.runs = (res && res.workflow_runs) || [];
    if (!state.runs.length) {
      container.innerHTML = `<p class="muted">No workflow runs found yet.</p>`;
      return;
    }

    container.innerHTML = state.runs
      .map((r) => {
        const badgeCls =
          r.conclusion === "success"
            ? "pill-uploaded"
            : r.conclusion === "failure" || r.conclusion === "cancelled"
            ? "pill-fail"
            : "pill-scheduled";
        const stateText = r.conclusion || r.status;
        return `
          <div class="run-item">
            <div class="run-head">
              <div>
                <strong>#${r.run_number} ${escapeHtml(r.display_title || r.name)}</strong>
                <div class="muted">${escapeHtml(r.event)} · ${escapeHtml(r.created_at)}</div>
              </div>
              <div class="btn-row">
                <span class="pill ${badgeCls}">${escapeHtml(stateText)}</span>
                <button class="btn btn-secondary btn-sm" onclick="loadArtifacts(${r.id}, this)" type="button">Artifacts</button>
                <a class="btn btn-ghost btn-sm" href="${escapeHtml(r.html_url)}" target="_blank" rel="noopener">Open on GitHub</a>
              </div>
            </div>
            <div id="artifacts-${r.id}" class="artifacts-box hidden"></div>
          </div>
        `;
      })
      .join("");
  } catch (err) {
    container.innerHTML = `<p class="muted">Could not load workflow runs: ${escapeHtml(err.message)}</p>`;
  }
}

window.loadArtifacts = async function loadArtifacts(runId, btn) {
  const box = $(`artifacts-${runId}`);
  if (!box) return;
  btn.disabled = true;
  try {
    const res = await ghFetch(
      `/repos/${encodeURIComponent(state.owner)}/${encodeURIComponent(state.repo)}/actions/runs/${runId}/artifacts`
    );
    const arts = (res && res.artifacts) || [];
    box.classList.remove("hidden");
    if (!arts.length) {
      box.innerHTML = `<span class="muted">No artifacts attached to this run.</span>`;
    } else {
      box.innerHTML = arts
        .map((a) => {
          const mb = (a.size_in_bytes / (1024 * 1024)).toFixed(2);
          const runObj = state.runs.find((x) => x.id === runId);
          const link = runObj ? `${runObj.html_url}#artifacts` : "#";
          return `<a class="link-pill" href="${escapeHtml(link)}" target="_blank" rel="noopener">${escapeHtml(a.name)} (${mb} MB)</a>`;
        })
        .join("");
    }
  } catch (err) {
    box.classList.remove("hidden");
    box.innerHTML = `<span class="muted">Artifact error: ${escapeHtml(err.message)}</span>`;
  } finally {
    btn.disabled = false;
  }
};

function initTabs() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      const panel = $(`tab-${btn.dataset.tab}`);
      if (panel) panel.classList.add("active");
    });
  });
}

function initListeners() {
  $("connectBtn").addEventListener("click", syncAll);
  $("refreshBtn").addEventListener("click", syncAll);
  $("forgetBtn").addEventListener("click", () => {
    state.pat = "";
    state.connected = false;
    state.statusData = null;
    state.fileSha = null;
    $("cfgPat").value = "";
    try {
      localStorage.removeItem(STORAGE_PAT_KEY);
    } catch {
      // Ignore storage errors
    }
    setConnPill("Token Cleared", "conn-idle");
    $("onboardingBanner").classList.remove("hidden");
    renderAll();
    showToast("PAT removed from browser localStorage.");
  });

  ["epSearch", "filterWeek", "filterStatus", "filterSlot", "filterSeries"].forEach((id) => {
    $(id).addEventListener("input", renderEpisodesTable);
    $(id).addEventListener("change", renderEpisodesTable);
  });

  $("closeModalBtn").addEventListener("click", closeEditModal);
  $("cancelModalBtn").addEventListener("click", closeEditModal);
  $("modalBackdrop").addEventListener("click", closeEditModal);
  $("edYtTitle").addEventListener("input", updateMeters);
  $("edYtTags").addEventListener("input", updateMeters);
  $("editForm").addEventListener("submit", handleSaveEpisode);

  document.querySelectorAll("[data-quick-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      dispatchWorkflow({
        action: btn.dataset.quickAction,
        day: "",
        date: getIstDateStr(),
        slot: "all",
        schedule_days: "",
        ig_schedule_mode: "queue",
        dry_run: btn.dataset.dry || "false",
      });
    });
  });

  $("runSingleEpBtn").addEventListener("click", () => {
    const epId = $("actionEpisodeSelect").value;
    if (!epId) return showToast("Sync episodes first to select an episode.", "err");
    dispatchSingleEpisode(Number(epId), $("actionSingleDryRun").checked);
  });

  $("genPosterBtn").addEventListener("click", () => {
    const epId = $("actionEpisodeSelect").value;
    const ep = getEpisodes().find((e) => Number(e.episode_id) === Number(epId));
    if (!ep) return showToast("Sync episodes first to select an episode.", "err");
    dispatchWorkflow({
      action: "generate_poster",
      day: String(ep.day),
      date: String(ep.scheduled_date || ""),
      slot: String(ep.slot || "morning"),
      schedule_days: "",
      ig_schedule_mode: "queue",
      dry_run: "false",
    });
  });

  $("runScheduleDaysBtn").addEventListener("click", () => {
    const startD = $("schedStartDate").value || getIstDateStr();
    const days = String(Math.max(1, Math.min(30, Number($("schedDaysCount").value || 3))));
    const igMode = $("schedIgMode").value || "queue";
    const dry = $("schedDryRun").checked ? "true" : "false";
    dispatchWorkflow({
      action: "schedule_days",
      day: "",
      date: startD,
      slot: "all",
      schedule_days: days,
      ig_schedule_mode: igMode,
      dry_run: dry,
    });
  });

  $("refreshRunsBtn").addEventListener("click", loadWorkflowRuns);
}

document.addEventListener("DOMContentLoaded", () => {
  loadSavedConfig();
  initTabs();
  initListeners();
  updateClock();
  setInterval(updateClock, 30000);
  $("schedStartDate").value = getIstDateStr();

  // Only call GitHub API automatically if the user has already stored a PAT
  if (state.pat) {
    syncAll();
  }
});
