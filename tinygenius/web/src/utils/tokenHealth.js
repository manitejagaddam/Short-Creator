/**
 * Parse proactive token expiry & $0 free-tier quota warnings from
 * `studio_config` (`studio_config.config`) and `pipeline_runs` (`localJobs` / `runs`).
 * Never exposes or renders raw tokens or API secrets.
 */

function parseDaysRemaining(expiresAt) {
  if (!expiresAt) return null;
  const ts = Date.parse(String(expiresAt));
  if (Number.isNaN(ts)) return null;
  return Math.ceil((ts - Date.now()) / (1000 * 60 * 60 * 24));
}

export function extractTokenHealthWarnings({ studioConfig = {}, localJobs = [], runs = [] } = {}) {
  const alerts = [];
  const seenIds = new Set();

  const pushAlert = (alert) => {
    if (!alert || !alert.id || seenIds.has(alert.id)) return;
    seenIds.add(alert.id);
    alerts.push(alert);
  };

  const th = studioConfig?.token_health || studioConfig?.health || {};

  // 1. Meta Long-Lived Token Expiration (studio_config)
  const metaCfg = th.meta || {};
  const metaDays =
    metaCfg.days_remaining != null
      ? Number(metaCfg.days_remaining)
      : studioConfig?.meta_token_days_remaining != null
      ? Number(studioConfig.meta_token_days_remaining)
      : parseDaysRemaining(metaCfg.expires_at || studioConfig?.meta_token_expires_at);

  const metaStatus = String(metaCfg.status || studioConfig?.meta_token_status || '').toLowerCase();
  if (metaStatus === 'expired' || metaStatus === 'error' || (metaDays != null && metaDays <= 0)) {
    pushAlert({
      id: 'meta-expired',
      provider: 'Meta Graph (IG / FB)',
      severity: 'critical',
      title: 'Meta access token expired or invalid',
      detail: metaCfg.message || 'Instagram & Facebook Reels uploads will fail until META_ACCESS_TOKEN is refreshed.',
      action: 'Refresh long-lived Meta token and update .env + GitHub Secrets.',
      daysRemaining: metaDays,
    });
  } else if (metaStatus === 'warn' || metaStatus === 'warning' || (metaDays != null && metaDays <= 14)) {
    pushAlert({
      id: 'meta-expiring',
      provider: 'Meta Graph (IG / FB)',
      severity: metaDays != null && metaDays <= 5 ? 'critical' : 'warning',
      title: `Meta long-lived token expires in ${metaDays != null ? `${metaDays}d` : 'soon'}`,
      detail: metaCfg.message || 'Rotate META_ACCESS_TOKEN before expiration to keep 6x/day Reels publishing uninterrupted.',
      action: 'Exchange for a fresh 60-day Meta token in Graph Explorer.',
      daysRemaining: metaDays,
    });
  }

  // 2. YouTube OAuth Refresh Health (studio_config)
  const ytCfg = th.youtube || {};
  const ytStatus = String(ytCfg.status || studioConfig?.youtube_oauth_status || '').toLowerCase();
  const ytValid = ytCfg.token_valid ?? studioConfig?.youtube_token_valid;
  if (ytStatus === 'error' || ytStatus === 'critical' || ytValid === false) {
    pushAlert({
      id: 'yt-oauth-invalid',
      provider: 'YouTube OAuth',
      severity: 'critical',
      title: 'YouTube OAuth refresh token needs re-authorization',
      detail: ytCfg.message || 'YouTube upload or youtube.force-ssl playlist/comment token check failed.',
      action: 'Run `python -m tinygenius.uploaders.youtube_uploader --auth` locally and update token secret.',
    });
  } else if (ytStatus === 'warn' || ytStatus === 'warning' || ytCfg.has_playlist_scope === false) {
    pushAlert({
      id: 'yt-oauth-warn',
      provider: 'YouTube OAuth',
      severity: 'warning',
      title: 'YouTube OAuth scope / refresh warning',
      detail: ytCfg.message || 'Missing youtube.force-ssl scope or approaching refresh check warning.',
      action: 'Verify OAuth consent scopes in Google Cloud Console.',
    });
  }

  // 3. Gemini Free-Tier Quota Warnings (studio_config)
  const gemCfg = th.gemini || {};
  const gemStatus = String(gemCfg.status || studioConfig?.gemini_quota_status || '').toLowerCase();
  const gemPct = gemCfg.usage_pct != null ? Number(gemCfg.usage_pct) : null;
  if (gemStatus === 'exhausted' || gemStatus === 'error' || (gemPct != null && gemPct >= 95)) {
    pushAlert({
      id: 'gemini-quota-exhausted',
      provider: 'Gemini Free Tier',
      severity: 'warning',
      title: 'Gemini daily free-tier quota near/at limit',
      detail: gemCfg.message || 'Pipeline falls back cleanly to Groq + Edge-TTS ($0) until quota resets.',
      action: 'Monitor RPM/RPD or keep edge-tts fallback active ($0).',
    });
  } else if (gemStatus === 'warn' || gemStatus === 'warning' || (gemPct != null && gemPct >= 80)) {
    pushAlert({
      id: 'gemini-quota-warn',
      provider: 'Gemini Free Tier',
      severity: 'warning',
      title: `Gemini free-tier quota at ${gemPct ?? '80+'}%`,
      detail: gemCfg.message || 'Approaching free-tier daily request ceiling.',
      action: 'Avoid unnecessary manual re-runs; let scheduled slots pace requests.',
    });
  }

  // 4. Cloudflare Workers AI 24h Neurons (studio_config)
  const cfCfg = th.cloudflare || {};
  const cfPct = cfCfg.neurons_pct != null ? Number(cfCfg.neurons_pct) : studioConfig?.cloudflare_neurons_pct != null ? Number(studioConfig.cloudflare_neurons_pct) : null;
  if (cfPct != null && cfPct >= 80) {
    pushAlert({
      id: 'cf-neurons-warn',
      provider: 'Cloudflare Workers AI',
      severity: cfPct >= 95 ? 'critical' : 'warning',
      title: `Cloudflare daily free neurons at ${Math.round(cfPct)}%`,
      detail: cfCfg.message || 'Daily 10,000 free neurons budget is running high.',
      action: 'Use Colab T4 batch scene generation to save Workers AI neurons.',
    });
  }

  // 5. Explicit alerts array in studio_config
  const cfgAlerts = Array.isArray(studioConfig?.quota_warnings)
    ? studioConfig.quota_warnings
    : Array.isArray(studioConfig?.alerts)
    ? studioConfig.alerts
    : [];
  for (let i = 0; i < cfgAlerts.length; i += 1) {
    const a = cfgAlerts[i];
    if (!a) continue;
    if (typeof a === 'string') {
      pushAlert({
        id: `cfg-str-${i}`,
        provider: 'Studio Config',
        severity: 'warning',
        title: a,
        detail: 'Reported in studio_config.',
      });
    } else if (typeof a === 'object') {
      pushAlert({
        id: String(a.id || `cfg-obj-${i}`),
        provider: String(a.provider || a.source || 'Studio Config'),
        severity: a.severity === 'critical' || a.level === 'critical' ? 'critical' : 'warning',
        title: String(a.title || a.message || 'Quota / Token warning'),
        detail: String(a.detail || a.remediation || ''),
        action: a.action ? String(a.action) : undefined,
      });
    }
  }

  // 6. Inspect recent pipeline_runs (localJobs / runs) for token_health, preflight, or quota errors
  const recentEvents = [...(Array.isArray(localJobs) ? localJobs : []), ...(Array.isArray(runs) ? runs : [])].slice(0, 20);
  for (const job of recentEvents) {
    const action = String(job.action || job.event_type || job.display_title || '').toLowerCase();
    const status = String(job.status || job.conclusion || '').toLowerCase();
    const details = job.details && typeof job.details === 'object' ? job.details : {};

    if (Array.isArray(details.alerts)) {
      for (let i = 0; i < details.alerts.length; i += 1) {
        const a = details.alerts[i];
        const msg = typeof a === 'string' ? a : a?.message || a?.title;
        if (msg) {
          pushAlert({
            id: `run-alert-${job.job_id || job.id || i}-${i}`,
            provider: String(a?.provider || 'Pipeline Telemetry'),
            severity: a?.severity === 'critical' ? 'critical' : 'warning',
            title: String(msg),
            detail: `Detected in ${job.action || 'pipeline_runs'} (${job.created_at || 'recent'}).`,
          });
        }
      }
    }

    if (details.meta_days_remaining != null && Number(details.meta_days_remaining) <= 14) {
      const days = Number(details.meta_days_remaining);
      pushAlert({
        id: 'run-meta-expiry',
        provider: 'Meta Graph (IG / FB)',
        severity: days <= 5 ? 'critical' : 'warning',
        title: `Meta access token expires in ${days} day(s)`,
        detail: `Flagged by ${job.action || 'preflight'} run.`,
        action: 'Rotate META_ACCESS_TOKEN in .env & GitHub Secrets.',
      });
    }

    if ((action.includes('token') || action.includes('quota') || action.includes('preflight')) && (status === 'failed' || status === 'error' || status === 'failure')) {
      pushAlert({
        id: `run-fail-${job.job_id || job.id || action}`,
        provider: 'Preflight / Token Health',
        severity: 'critical',
        title: `Recent ${job.action || 'preflight'} reported an error`,
        detail: String(details.message || details.error || 'Inspect Orchestrator logs for details.'),
        action: 'Open Dispatch -> Telemetry Logs or Settings to verify credentials.',
      });
    }

    const detailStr = JSON.stringify(details).toLowerCase();
    if (detailStr.includes('quota') && (detailStr.includes('429') || detailStr.includes('exceeded') || detailStr.includes('exhausted'))) {
      pushAlert({
        id: `run-quota-${job.job_id || job.id || '429'}`,
        provider: 'Free-Tier API Quota',
        severity: 'warning',
        title: 'API rate/quota threshold hit in recent pipeline run',
        detail: `${job.action || 'Run'} triggered free-tier fallback.`,
      });
    }
  }

  return {
    alerts,
    criticalCount: alerts.filter((a) => a.severity === 'critical').length,
    warningCount: alerts.filter((a) => a.severity !== 'critical').length,
    healthy: alerts.length === 0,
    metaDaysRemaining: metaDays,
    checkedAt: th.checked_at || studioConfig?.token_health_checked_at || null,
  };
}
