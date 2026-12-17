import { useMemo, useState } from 'react';
import { PIPELINE_STATUS_META } from './pipelineStatus';

function formatCompactNumber(val) {
  const n = Number(val || 0);
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString();
}

export function PipelineDonutChart({ counts, total }) {
  const [activeStatus, setActiveStatus] = useState(null);
  const radius = 58;
  const circumference = 2 * Math.PI * radius;

  const segments = useMemo(() => {
    const safeTotal = Math.max(1, total);
    let offset = 0;
    return PIPELINE_STATUS_META.map((meta) => {
      const value = Number(counts[meta.key] || 0);
      const pct = total > 0 ? Math.round((value / safeTotal) * 100) : 0;
      const arcLength = total > 0 ? (value / safeTotal) * circumference : 0;
      const seg = {
        ...meta,
        value,
        pct,
        arcLength,
        dashOffset: -offset,
      };
      offset += arcLength;
      return seg;
    });
  }, [counts, total, circumference]);

  const focusedSegment = segments.find((s) => s.key === activeStatus) || null;
  const shippedCount = (counts.uploaded || 0) + (counts.scheduled || 0);
  const shippedPct = total > 0 ? Math.round((shippedCount / total) * 100) : 0;

  return (
    <div className="flex flex-col gap-5 sm:flex-row sm:items-center">
      <div className="relative mx-auto flex h-44 w-44 shrink-0 items-center justify-center sm:mx-0">
        <svg
          viewBox="0 0 160 160"
          className="h-44 w-44 -rotate-90 select-none"
          role="img"
          aria-label={`Pipeline status distribution across ${total} episodes: ${counts.uploaded} uploaded, ${counts.scheduled} scheduled, ${counts.generated} generated, ${counts.pending} pending`}
        >
          <title>Catalog Pipeline Status Distribution</title>
          <circle
            cx="80"
            cy="80"
            r={radius}
            fill="none"
            stroke="rgba(30, 41, 59, 0.7)"
            strokeWidth="18"
          />
          {segments.map((seg) => {
            if (seg.value <= 0) return null;
            const isDimmed = activeStatus && activeStatus !== seg.key;
            return (
              <circle
                key={seg.key}
                cx="80"
                cy="80"
                r={radius}
                fill="none"
                stroke={seg.color}
                strokeWidth={activeStatus === seg.key ? 21 : 18}
                strokeDasharray={`${seg.arcLength} ${circumference}`}
                strokeDashoffset={seg.dashOffset}
                strokeLinecap="butt"
                opacity={isDimmed ? 0.35 : 0.96}
                className="cursor-pointer transition-opacity duration-150"
                tabIndex={0}
                role="button"
                aria-label={`${seg.label}: ${seg.value} episodes (${seg.pct}%)`}
                onMouseEnter={() => setActiveStatus(seg.key)}
                onMouseLeave={() => setActiveStatus(null)}
                onFocus={() => setActiveStatus(seg.key)}
                onBlur={() => setActiveStatus(null)}
              />
            );
          })}
        </svg>

        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
          <span className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
            {focusedSegment ? focusedSegment.label : 'Shipped'}
          </span>
          <span className="mt-0.5 font-mono text-2xl font-bold text-white tabular-nums">
            {focusedSegment ? focusedSegment.value : `${shippedPct}%`}
          </span>
          <span className="font-mono text-[10px] text-slate-400 tabular-nums">
            {focusedSegment ? `${focusedSegment.pct}% of ${total}` : `${shippedCount}/${total} eps`}
          </span>
        </div>
      </div>

      <div className="flex-1 space-y-2.5">
        {segments.map((seg) => {
          const isFocused = activeStatus === seg.key;
          return (
            <button
              key={seg.key}
              type="button"
              onMouseEnter={() => setActiveStatus(seg.key)}
              onMouseLeave={() => setActiveStatus(null)}
              onFocus={() => setActiveStatus(seg.key)}
              onBlur={() => setActiveStatus(null)}
              className={`flex w-full items-center justify-between gap-3 rounded-xl border px-3 py-2 text-left transition-colors ${
                isFocused
                  ? 'border-indigo-400/45 bg-indigo-500/10'
                  : 'border-white/[0.07] bg-[#060A14]/75 hover:border-white/[0.16]'
              }`}
            >
              <div className="flex items-center gap-2.5">
                <span className={`h-2.5 w-2.5 rounded-full ${seg.dotClass}`} />
                <span className="text-xs font-medium text-slate-200">{seg.label}</span>
              </div>
              <div className="flex items-center gap-2.5 font-mono text-xs tabular-nums">
                <span className={`font-semibold ${seg.textClass}`}>{seg.value}</span>
                <span className="w-9 text-right text-[11px] text-slate-400">{seg.pct}%</span>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function PlatformBarChart({ platformRows }) {
  const [metric, setMetric] = useState('views'); // 'views' | 'engagement' | 'retention'
  const [activePlatform, setActivePlatform] = useState(null);

  const svgWidth = 540;
  const svgHeight = 228;
  const padLeft = 46;
  const padRight = 24;
  const padTop = 28;
  const padBottom = 42;
  const plotW = svgWidth - padLeft - padRight;
  const plotH = svgHeight - padTop - padBottom;

  const yMax = useMemo(() => {
    if (metric === 'retention') {
      const m = Math.max(100, ...platformRows.map((p) => Number(p.avgRetention || 0)));
      return Math.ceil(m / 20) * 20;
    }
    const vals = platformRows.map((p) =>
      metric === 'views' ? p.views : p.likes + p.comments
    );
    const maxVal = Math.max(10, ...vals);
    const magnitude = 10 ** Math.max(0, Math.floor(Math.log10(maxVal)));
    return Math.ceil((maxVal * 1.15) / (magnitude / 2)) * (magnitude / 2);
  }, [platformRows, metric]);

  const yTicks = useMemo(() => [0, Math.round(yMax * 0.33), Math.round(yMax * 0.66), yMax], [yMax]);

  const slotW = plotW / Math.max(1, platformRows.length);
  const barW = Math.min(68, slotW * 0.44);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div>
          <h3 className="text-sm font-semibold text-white">Platform Performance Comparison</h3>
          <p className="text-xs text-slate-400">
            YouTube Shorts vs Instagram Reels vs Facebook Reels
          </p>
        </div>

        <div
          className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14]/90 p-1 text-[11px]"
          role="tablist"
          aria-label="Platform chart metric"
        >
          {[
            { id: 'views', label: 'Views' },
            { id: 'engagement', label: 'Likes + Comments' },
            { id: 'retention', label: 'Retention %' },
          ].map((tab) => {
            const active = metric === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setMetric(tab.id)}
                className={`rounded-lg px-2.5 py-1 font-medium transition-colors ${
                  active
                    ? 'border border-emerald-400/35 bg-emerald-500/20 text-emerald-100'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="rounded-xl border border-white/[0.07] bg-[#060A14]/75 p-3">
        <svg
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="h-56 w-full select-none overflow-visible"
          role="img"
          aria-label={`Interactive platform comparison bar chart showing ${
            metric === 'views'
              ? 'total views'
              : metric === 'engagement'
              ? 'likes and comments'
              : 'average view percentage'
          } across YouTube Shorts, Instagram Reels, and Facebook Reels`}
        >
          <title>Platform Comparison Chart</title>
          {yTicks.map((tick) => {
            const y = padTop + plotH - (tick / Math.max(1, yMax)) * plotH;
            return (
              <g key={tick}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={svgWidth - padRight}
                  y2={y}
                  stroke="rgba(148,163,184,0.12)"
                  strokeDasharray="3 3"
                />
                <text
                  x={padLeft - 8}
                  y={y + 3.5}
                  textAnchor="end"
                  fill="#64748b"
                  fontSize="10"
                  fontFamily="ui-monospace, monospace"
                >
                  {metric === 'retention' ? `${tick}%` : formatCompactNumber(tick)}
                </text>
              </g>
            );
          })}

          {platformRows.map((p, idx) => {
            const val =
              metric === 'views'
                ? p.views
                : metric === 'engagement'
                ? p.likes + p.comments
                : Number(p.avgRetention || 0);
            const barH = val > 0 ? Math.max(5, (val / Math.max(1, yMax)) * plotH) : 2;
            const cx = padLeft + idx * slotW + slotW / 2;
            const x = cx - barW / 2;
            const y = padTop + plotH - barH;
            const isHighlighted = activePlatform === p.platform;
            const dimmed = activePlatform && !isHighlighted;

            return (
              <g
                key={p.platform}
                tabIndex={0}
                role="button"
                aria-label={`${p.label}: ${p.views.toLocaleString()} views, ${p.likes} likes, ${p.comments} comments${
                  p.avgRetention != null ? `, ${p.avgRetention}% retention` : ''
                }`}
                onMouseEnter={() => setActivePlatform(p.platform)}
                onMouseLeave={() => setActivePlatform(null)}
                onFocus={() => setActivePlatform(p.platform)}
                onBlur={() => setActivePlatform(null)}
                className="cursor-pointer outline-none"
              >
                <rect
                  x={padLeft + idx * slotW}
                  y={padTop - 8}
                  width={slotW}
                  height={plotH + padBottom}
                  fill="transparent"
                />
                {isHighlighted && (
                  <rect
                    x={x - 8}
                    y={padTop - 4}
                    width={barW + 16}
                    height={plotH + 8}
                    rx={10}
                    fill="rgba(255,255,255,0.04)"
                    stroke="rgba(148,163,184,0.28)"
                    strokeWidth="1"
                  />
                )}
                <rect
                  x={x}
                  y={padTop}
                  width={barW}
                  height={plotH}
                  rx={8}
                  fill="rgba(15, 23, 42, 0.55)"
                />
                <rect
                  x={x}
                  y={y}
                  width={barW}
                  height={barH}
                  rx={8}
                  fill={p.color}
                  opacity={dimmed ? 0.42 : 0.94}
                  className="transition-opacity duration-150"
                />
                <text
                  x={cx}
                  y={Math.max(14, y - 7)}
                  textAnchor="middle"
                  fill={isHighlighted ? '#ffffff' : '#e2e8f0'}
                  fontSize="11"
                  fontWeight="600"
                  fontFamily="ui-monospace, monospace"
                >
                  {metric === 'retention'
                    ? p.avgRetention != null
                      ? `${p.avgRetention}%`
                      : '—'
                    : formatCompactNumber(val)}
                </text>
                <text
                  x={cx}
                  y={padTop + plotH + 18}
                  textAnchor="middle"
                  fill={isHighlighted ? '#ffffff' : '#cbd5e1'}
                  fontSize="11"
                  fontWeight="600"
                >
                  {p.shortLabel}
                </text>
                <text
                  x={cx}
                  y={padTop + plotH + 32}
                  textAnchor="middle"
                  fill="#64748b"
                  fontSize="9.5"
                  fontFamily="ui-monospace, monospace"
                >
                  {p.videosCount} tracked
                </text>
              </g>
            );
          })}
        </svg>

        <div className="mt-2 grid grid-cols-1 gap-2 border-t border-white/[0.07] pt-3 sm:grid-cols-3">
          {platformRows.map((p) => (
            <div
              key={p.platform}
              className="rounded-xl border border-white/[0.07] bg-[#0B1120]/85 px-3 py-2 flex items-center justify-between gap-2"
            >
              <div>
                <div className="text-xs font-semibold text-white">{p.shortLabel}</div>
                <div className="font-mono text-[10px] text-slate-400">
                  {p.likes.toLocaleString()} likes · {p.comments.toLocaleString()} cmt
                </div>
              </div>
              <div className="text-right font-mono">
                <div className="text-xs font-bold text-white tabular-nums">
                  {p.views.toLocaleString()}
                </div>
                <div className="text-[10px] text-emerald-300 tabular-nums">
                  {p.avgRetention != null ? `${p.avgRetention}% ret` : `${p.videosCount} vids`}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function SeriesComparisonChart({ seriesTracks, onSelectSeries }) {
  const [mode, setMode] = useState('views'); // 'views' | 'progress'
  const [hoveredKey, setHoveredKey] = useState(null);

  const maxViews = useMemo(
    () => Math.max(100, ...seriesTracks.map((s) => s.views)),
    [seriesTracks]
  );

  const svgWidth = 560;
  const svgHeight = 228;
  const padLeft = 128;
  const padRight = 56;
  const padTop = 12;
  const padBottom = 18;
  const plotW = svgWidth - padLeft - padRight;
  const rowH = (svgHeight - padTop - padBottom) / Math.max(1, seriesTracks.length);
  const barH = Math.min(20, rowH * 0.56);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div>
          <h3 className="text-sm font-semibold text-white">6 Series Track Comparison</h3>
          <p className="text-xs text-slate-400">
            Click any series track to inspect episodes in Catalog
          </p>
        </div>

        <div
          className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14]/90 p-1 text-[11px]"
          role="tablist"
          aria-label="Series comparison metric"
        >
          {[
            { id: 'views', label: 'Views & Likes' },
            { id: 'progress', label: 'Catalog Progress %' },
          ].map((tab) => {
            const active = mode === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setMode(tab.id)}
                className={`rounded-lg px-2.5 py-1 font-medium transition-colors ${
                  active
                    ? 'border border-indigo-400/35 bg-indigo-500/20 text-indigo-100'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="rounded-xl border border-white/[0.07] bg-[#060A14]/75 p-3">
        <svg
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="h-56 w-full select-none overflow-visible"
          role="img"
          aria-label={`Horizontal bar chart comparing all 6 Tiny Genius series tracks by ${
            mode === 'views' ? 'views and likes' : 'catalog completion percentage'
          }`}
        >
          <title>Series Track Comparison Chart</title>
          {seriesTracks.map((track, idx) => {
            const yCenter = padTop + idx * rowH + rowH / 2;
            const yBar = yCenter - barH / 2;
            const ratio =
              mode === 'views'
                ? track.views / Math.max(1, maxViews)
                : track.progressPct / 100;
            const w = Math.max(track.views > 0 || track.progressPct > 0 ? 6 : 2, ratio * plotW);
            const isHighlighted = hoveredKey === track.key;
            const dimmed = hoveredKey && !isHighlighted;
            const valueText =
              mode === 'views'
                ? `${formatCompactNumber(track.views)}v`
                : `${track.progressPct}%`;

            return (
              <g
                key={track.key}
                tabIndex={0}
                role="button"
                aria-label={`${track.label}: ${track.views.toLocaleString()} views, ${track.likes} likes, ${track.progressPct}% shipped (${track.shipped}/${track.total} episodes). Click to filter Catalog.`}
                onMouseEnter={() => setHoveredKey(track.key)}
                onMouseLeave={() => setHoveredKey(null)}
                onFocus={() => setHoveredKey(track.key)}
                onBlur={() => setHoveredKey(null)}
                onClick={() => onSelectSeries?.(track.series)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectSeries?.(track.series);
                  }
                }}
                className="cursor-pointer outline-none"
              >
                <rect
                  x={0}
                  y={padTop + idx * rowH}
                  width={svgWidth}
                  height={rowH}
                  rx={6}
                  fill={isHighlighted ? 'rgba(99,102,241,0.1)' : 'transparent'}
                />
                <text
                  x={padLeft - 10}
                  y={yCenter + 3.5}
                  textAnchor="end"
                  fill={isHighlighted ? '#ffffff' : '#cbd5e1'}
                  fontSize="11"
                  fontWeight={isHighlighted ? '600' : '500'}
                >
                  {track.label}
                </text>
                <rect
                  x={padLeft}
                  y={yBar}
                  width={plotW}
                  height={barH}
                  rx={6}
                  fill="rgba(30, 41, 59, 0.55)"
                />
                <rect
                  x={padLeft}
                  y={yBar}
                  width={w}
                  height={barH}
                  rx={6}
                  fill={track.color}
                  opacity={dimmed ? 0.42 : 0.94}
                  className="transition-opacity duration-150"
                />
                <text
                  x={svgWidth - 4}
                  y={yCenter + 3.5}
                  textAnchor="end"
                  fill={isHighlighted ? '#ffffff' : '#94a3b8'}
                  fontSize="10.5"
                  fontWeight="600"
                  fontFamily="ui-monospace, monospace"
                >
                  {valueText}
                </text>
              </g>
            );
          })}
        </svg>

        <div className="mt-2 grid grid-cols-2 gap-2 border-t border-white/[0.07] pt-3 sm:grid-cols-3">
          {seriesTracks.map((track) => (
            <button
              key={track.key}
              type="button"
              onClick={() => onSelectSeries?.(track.series)}
              className="rounded-xl border border-white/[0.07] bg-[#0B1120]/85 px-2.5 py-2 text-left hover:border-indigo-400/40 transition-colors"
            >
              <div className="flex items-center justify-between gap-1.5">
                <span className="truncate text-[11px] font-semibold text-slate-100">
                  {track.label}
                </span>
                <span
                  className="h-2 w-2 shrink-0 rounded-full"
                  style={{ backgroundColor: track.color }}
                />
              </div>
              <div className="mt-1 flex items-center justify-between font-mono text-[10px] text-slate-400 tabular-nums">
                <span>{track.views.toLocaleString()} views</span>
                <span className="text-emerald-300">{track.progressPct}% done</span>
              </div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
