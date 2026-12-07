import React, { useEffect, useMemo, useRef, useState } from 'react';
import { motion as Motion } from 'framer-motion';
import { ArrowUpRight, BarChart3, Percent } from 'lucide-react';
import { cn } from '../utils/cn';

function buildSmoothSplinePath(points) {
  if (!points.length) return '';
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  let d = `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[i === 0 ? i : i - 1];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[i + 2 < points.length ? i + 2 : i + 1];
    const cp1x = p1.x + (p2.x - p0.x) / 6;
    const cp1y = p1.y + (p2.y - p0.y) / 6;
    const cp2x = p2.x - (p3.x - p1.x) / 6;
    const cp2y = p2.y - (p3.y - p1.y) / 6;
    d += ` C ${cp1x.toFixed(2)} ${cp1y.toFixed(2)}, ${cp2x.toFixed(2)} ${cp2y.toFixed(2)}, ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`;
  }
  return d;
}

export default function WeeklyVelocityChart({
  weeks = [],
  onSelectWeek,
  hoveredWeek = null,
  onHoverWeek,
}) {
  const [viewMode, setViewMode] = useState('volume'); // 'volume' | 'rate'
  const [activeIdx, setActiveIdx] = useState(null);
  const [pointerPos, setPointerPos] = useState(null);
  const [containerWidth, setContainerWidth] = useState(0);
  const containerRef = useRef(null);

  useEffect(() => {
    const updateWidth = () => {
      if (containerRef.current) {
        setContainerWidth(containerRef.current.clientWidth);
      }
    };
    updateWidth();
    window.addEventListener('resize', updateWidth);
    return () => window.removeEventListener('resize', updateWidth);
  }, []);

  const chartData = useMemo(() => {
    if (!weeks.length) return [];
    return weeks.map((w) => {
      const uploaded = Number(w.uploaded || 0);
      const scheduled = Number(w.scheduled || 0);
      const generated = Number(w.generated || 0);
      const pending = Number(w.pending || 0);
      const total = Math.max(0, Number(w.total || uploaded + scheduled + generated + pending));
      const activeDone = uploaded + scheduled + generated;
      const shipped = uploaded + scheduled;
      const completionPct = total ? Math.round((shipped / total) * 100) : 0;
      const pipelinePct = total ? Math.round((activeDone / total) * 100) : 0;
      return {
        week: w.week,
        label: `W${w.week}`,
        fullLabel: w.week_label || `Week ${w.week}`,
        uploaded,
        scheduled,
        generated,
        pending,
        total,
        activeDone,
        shipped,
        completionPct,
        pipelinePct,
      };
    });
  }, [weeks]);

  const effectiveIdx = useMemo(() => {
    if (activeIdx != null && chartData[activeIdx]) return activeIdx;
    if (hoveredWeek != null) {
      const idx = chartData.findIndex((d) => Number(d.week) === Number(hoveredWeek));
      if (idx >= 0) return idx;
    }
    return null;
  }, [activeIdx, hoveredWeek, chartData]);

  const maxTotal = useMemo(() => {
    const m = Math.max(10, ...chartData.map((d) => d.total));
    return Math.ceil(m / 5) * 5;
  }, [chartData]);

  const yTicks = useMemo(() => {
    if (viewMode === 'rate') return [0, 25, 50, 75, 100];
    const step = Math.max(5, Math.ceil(maxTotal / 3 / 5) * 5);
    return [0, step, step * 2, step * 3];
  }, [viewMode, maxTotal]);

  const yMax = yTicks[yTicks.length - 1] || 100;

  const svgWidth = 600;
  const svgHeight = 236;
  const padLeft = 40;
  const padRight = 20;
  const padTop = 26;
  const padBottom = 40;
  const plotW = svgWidth - padLeft - padRight;
  const plotH = svgHeight - padTop - padBottom;

  const barSlotW = chartData.length ? plotW / chartData.length : plotW;
  const barW = Math.min(48, Math.max(24, barSlotW * 0.48));

  const splinePoints = useMemo(() => {
    return chartData.map((d, idx) => {
      const cx = padLeft + idx * barSlotW + barSlotW / 2;
      const val = viewMode === 'rate' ? d.completionPct : d.activeDone;
      const cy = padTop + plotH - (val / yMax) * plotH;
      return { x: cx, y: cy };
    });
  }, [chartData, barSlotW, padLeft, padTop, plotH, viewMode, yMax]);

  const splinePath = useMemo(() => buildSmoothSplinePath(splinePoints), [splinePoints]);
  const areaPath = useMemo(() => {
    if (splinePoints.length < 2) return '';
    const baseY = padTop + plotH;
    return `${splinePath} L ${splinePoints[splinePoints.length - 1].x.toFixed(2)} ${baseY} L ${splinePoints[0].x.toFixed(2)} ${baseY} Z`;
  }, [splinePath, splinePoints, padTop, plotH]);

  const hoveredItem = effectiveIdx != null ? chartData[effectiveIdx] : null;

  const handleContainerPointerMove = (e) => {
    if (!containerRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    setContainerWidth(rect.width);
    setPointerPos({
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
      width: rect.width,
      height: rect.height,
    });
  };

  const setWeekFocus = (idx) => {
    if (containerRef.current) {
      setContainerWidth(containerRef.current.clientWidth);
    }
    setActiveIdx(idx);
    if (onHoverWeek) {
      onHoverWeek(idx != null && chartData[idx] ? chartData[idx].week : null);
    }
  };

  const tooltipLeftStyle = useMemo(() => {
    const width = pointerPos?.width || containerWidth;
    if (!width || width < 260) {
      return '50%';
    }
    const tooltipW = Math.min(224, Math.max(180, width - 16));
    const minCenter = tooltipW / 2 + 8;
    const maxCenter = Math.max(minCenter, width - tooltipW / 2 - 8);
    let rawX = width / 2;
    if (pointerPos && pointerPos.width > 0) {
      rawX = pointerPos.x;
    } else if (effectiveIdx != null && chartData.length) {
      rawX = ((effectiveIdx + 0.5) / chartData.length) * width;
    }
    const clampedX = Math.min(maxCenter, Math.max(minCenter, rawX));
    return `${Math.round(clampedX)}px`;
  }, [pointerPos, containerWidth, effectiveIdx, chartData.length]);

  const tooltipTopPx = useMemo(() => {
    if (pointerPos && pointerPos.height > 0) {
      return Math.max(8, Math.min(pointerPos.height - 135, pointerPos.y - 120));
    }
    return 10;
  }, [pointerPos]);

  return (
    <div className="space-y-3">
      {/* Header Controls: View Mode Toggle + Legend */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 text-xs">
        <div
          className="inline-flex items-center gap-1 rounded-xl border border-white/[0.1] bg-[#060A14]/90 p-1"
          role="tablist"
          aria-label="Chart display mode"
        >
          {[
            { id: 'volume', label: 'Volume Stack', icon: BarChart3 },
            { id: 'rate', label: 'Completion Rate', icon: Percent },
          ].map((tab) => {
            const Icon = tab.icon;
            const active = viewMode === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setViewMode(tab.id)}
                className={cn(
                  'relative inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition-colors',
                  active ? 'text-white' : 'text-slate-400 hover:text-slate-200'
                )}
              >
                {active && (
                  <Motion.span
                    layoutId="velocity-chart-mode-pill"
                    transition={{ type: 'spring', stiffness: 420, damping: 30 }}
                    className="absolute inset-0 rounded-lg border border-indigo-400/35 bg-gradient-to-r from-indigo-500/25 via-sky-500/15 to-emerald-500/15 shadow-[0_0_16px_-4px_rgba(99,102,241,0.5)]"
                  />
                )}
                <Icon className="relative z-10 h-3 w-3" />
                <span className="relative z-10">{tab.label}</span>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
          {viewMode === 'volume' ? (
            <>
              <span className="inline-flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-sm bg-gradient-to-t from-emerald-500 to-emerald-300" />
                Uploaded
              </span>
              <span className="inline-flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-sm bg-gradient-to-t from-indigo-500 to-indigo-300" />
                Scheduled
              </span>
              <span className="inline-flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-sm bg-gradient-to-t from-amber-500 to-amber-300" />
                Generated
              </span>
              <span className="inline-flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-sm bg-slate-600" />
                Pending
              </span>
              <span className="inline-flex items-center gap-1.5 text-sky-300">
                <span className="h-0.5 w-3.5 rounded-full bg-sky-400 shadow-[0_0_8px_rgba(56,189,248,0.9)]" />
                Active Pipeline
              </span>
            </>
          ) : (
            <>
              <span className="inline-flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-sm bg-gradient-to-t from-indigo-500 to-emerald-400" />
                Shipped %
              </span>
              <span className="inline-flex items-center gap-1.5 text-sky-300">
                <span className="h-0.5 w-3.5 rounded-full bg-sky-400 shadow-[0_0_8px_rgba(56,189,248,0.9)]" />
                Completion Spline
              </span>
            </>
          )}
        </div>
      </div>

      {/* Interactive SVG Telemetry Canvas + Pointer-Following Glass Tooltip */}
      <div
        ref={containerRef}
        onMouseMove={handleContainerPointerMove}
        onMouseLeave={() => {
          setPointerPos(null);
          setWeekFocus(null);
        }}
        className="relative w-full rounded-xl border border-white/[0.06] bg-[#060A14]/70 p-2 sm:p-3"
      >
        <svg
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="w-full h-56 select-none overflow-visible"
          role="img"
          aria-label="Interactive Weekly Telemetry Chart"
        >
          <defs>
            <linearGradient id="tg-grad-uploaded" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#6ee7b7" />
              <stop offset="100%" stopColor="#10b981" />
            </linearGradient>
            <linearGradient id="tg-grad-scheduled" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#a5b4fc" />
              <stop offset="100%" stopColor="#6366f1" />
            </linearGradient>
            <linearGradient id="tg-grad-generated" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#fde68a" />
              <stop offset="100%" stopColor="#f59e0b" />
            </linearGradient>
            <linearGradient id="tg-grad-pending" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#475569" />
              <stop offset="100%" stopColor="#1e293b" />
            </linearGradient>
            <linearGradient id="tg-grad-rate-bar" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#34d399" />
              <stop offset="55%" stopColor="#6366f1" />
              <stop offset="100%" stopColor="#312e81" />
            </linearGradient>
            <linearGradient id="tg-grad-spline-area" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="rgba(56, 189, 248, 0.28)" />
              <stop offset="100%" stopColor="rgba(56, 189, 248, 0.0)" />
            </linearGradient>
            <filter id="tg-spline-glow" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation="2.5" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>

          {/* Horizontal Grid + Y-Axis Ticks */}
          {yTicks.map((tick) => {
            const y = padTop + plotH - (tick / yMax) * plotH;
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
                  {viewMode === 'rate' ? `${tick}%` : tick}
                </text>
              </g>
            );
          })}

          {/* Spline Area Fill */}
          {chartData.length > 1 && areaPath && (
            <path d={areaPath} fill="url(#tg-grad-spline-area)" pointerEvents="none" />
          )}

          {/* Weekly Bars + Hit Targets */}
          {chartData.map((d, idx) => {
            const cx = padLeft + idx * barSlotW + barSlotW / 2;
            const x = cx - barW / 2;
            const isHighlighted = effectiveIdx === idx;
            const dimmed = effectiveIdx != null && !isHighlighted;

            const segments =
              viewMode === 'volume'
                ? [
                    { key: 'uploaded', value: d.uploaded, fill: 'url(#tg-grad-uploaded)' },
                    { key: 'scheduled', value: d.scheduled, fill: 'url(#tg-grad-scheduled)' },
                    { key: 'generated', value: d.generated, fill: 'url(#tg-grad-generated)' },
                    { key: 'pending', value: d.pending, fill: 'url(#tg-grad-pending)' },
                  ]
                : [
                    {
                      key: 'rate-bg',
                      value: Math.max(0, 100 - d.completionPct),
                      fill: 'rgba(30,41,59,0.55)',
                      isBg: true,
                    },
                    {
                      key: 'rate-fg',
                      value: d.completionPct,
                      fill: 'url(#tg-grad-rate-bar)',
                    },
                  ];

            let currentY = padTop + plotH;
            const topValue = viewMode === 'rate' ? `${d.completionPct}%` : d.total;
            const topBarY =
              viewMode === 'rate'
                ? padTop
                : padTop + plotH - (d.total / yMax) * plotH;

            return (
              <g
                key={d.week}
                tabIndex={0}
                role="button"
                aria-label={`Week ${d.week} (${d.fullLabel}): ${d.uploaded} uploaded, ${d.scheduled} scheduled, ${d.completionPct}% complete. Click to filter Catalog.`}
                onMouseEnter={() => setWeekFocus(idx)}
                onFocus={() => setWeekFocus(idx)}
                onBlur={() => setWeekFocus(null)}
                onClick={() => onSelectWeek?.(d.week)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectWeek?.(d.week);
                  }
                }}
                className="cursor-pointer outline-none"
              >
                {/* Invisible full column hit target */}
                <rect
                  x={padLeft + idx * barSlotW}
                  y={padTop - 8}
                  width={barSlotW}
                  height={plotH + padBottom}
                  fill="transparent"
                />

                {isHighlighted && (
                  <rect
                    x={x - 6}
                    y={padTop - 6}
                    width={barW + 12}
                    height={plotH + 10}
                    rx={8}
                    fill="rgba(99,102,241,0.12)"
                    stroke="rgba(129,140,248,0.35)"
                    strokeWidth="1"
                  />
                )}

                {viewMode === 'volume' ? (
                  segments.map((seg) => {
                    if (seg.value <= 0) return null;
                    const h = Math.max(3, (seg.value / yMax) * plotH);
                    currentY -= h;
                    return (
                      <rect
                        key={seg.key}
                        x={x}
                        y={currentY}
                        width={barW}
                        height={h}
                        rx={3}
                        fill={seg.fill}
                        opacity={dimmed ? 0.45 : 0.96}
                        className="transition-opacity duration-200"
                      />
                    );
                  })
                ) : (
                  <>
                    <rect
                      x={x}
                      y={padTop}
                      width={barW}
                      height={plotH}
                      rx={5}
                      fill="rgba(30,41,59,0.55)"
                      opacity={dimmed ? 0.45 : 0.9}
                    />
                    {d.completionPct > 0 && (
                      <rect
                        x={x}
                        y={padTop + plotH - (d.completionPct / 100) * plotH}
                        width={barW}
                        height={Math.max(4, (d.completionPct / 100) * plotH)}
                        rx={5}
                        fill="url(#tg-grad-rate-bar)"
                        opacity={dimmed ? 0.5 : 0.98}
                        className="transition-opacity duration-200"
                      />
                    )}
                  </>
                )}

                {/* Numeric Value Label above bar */}
                <text
                  x={cx}
                  y={Math.max(12, topBarY - 6)}
                  textAnchor="middle"
                  fill={isHighlighted ? '#f8fafc' : '#94a3b8'}
                  fontSize="10"
                  fontWeight="600"
                  fontFamily="ui-monospace, monospace"
                >
                  {topValue}
                </text>

                {/* X-axis Week Label */}
                <text
                  x={cx}
                  y={padTop + plotH + 16}
                  textAnchor="middle"
                  fill={isHighlighted ? '#e0e7ff' : '#cbd5e1'}
                  fontSize="11"
                  fontWeight="600"
                  fontFamily="ui-monospace, monospace"
                >
                  {d.label}
                </text>
                <text
                  x={cx}
                  y={padTop + plotH + 29}
                  textAnchor="middle"
                  fill={isHighlighted ? '#818cf8' : '#64748b'}
                  fontSize="9.5"
                  fontFamily="ui-monospace, monospace"
                >
                  {d.total} eps
                </text>
              </g>
            );
          })}

          {/* Smooth Cubic Spline Trend Line */}
          {chartData.length > 1 && splinePath && (
            <g pointerEvents="none">
              <path
                d={splinePath}
                fill="none"
                stroke="#38bdf8"
                strokeWidth="2.4"
                strokeLinecap="round"
                filter="url(#tg-spline-glow)"
              />
              {splinePoints.map((pt, idx) => {
                const isHighlighted = effectiveIdx === idx;
                return (
                  <g key={`pt-${chartData[idx].week}`}>
                    {isHighlighted && (
                      <circle
                        cx={pt.x}
                        cy={pt.y}
                        r={8}
                        fill="rgba(56,189,248,0.22)"
                      />
                    )}
                    <circle
                      cx={pt.x}
                      cy={pt.y}
                      r={isHighlighted ? 4.8 : 3.2}
                      fill="#060A14"
                      stroke="#38bdf8"
                      strokeWidth="2"
                    />
                  </g>
                );
              })}
            </g>
          )}
        </svg>

        {/* Pointer-following Floating Glass Tooltip */}
        {hoveredItem && (
          <div
            style={{
              left: tooltipLeftStyle,
              top: `${tooltipTopPx}px`,
            }}
            className="pointer-events-none absolute z-20 w-[min(14rem,calc(100%-16px))] -translate-x-1/2 rounded-xl border border-indigo-400/35 bg-[#080E1E]/92 p-3 text-[11px] backdrop-blur-xl shadow-[0_20px_44px_-12px_rgba(2,6,23,0.95)] transition-all duration-75"
          >
            <div className="flex items-center justify-between gap-2 border-b border-white/[0.08] pb-1.5">
              <div>
                <div className="font-semibold text-white">Week {hoveredItem.week}</div>
                <div className="text-[10px] text-slate-400 truncate max-w-[140px]">
                  {hoveredItem.fullLabel}
                </div>
              </div>
              <span className="rounded-md border border-emerald-400/30 bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-300">
                {hoveredItem.completionPct}%
              </span>
            </div>

            <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 font-mono text-[10px]">
              <span className="text-emerald-300">Uploaded: {hoveredItem.uploaded}</span>
              <span className="text-indigo-300">Scheduled: {hoveredItem.scheduled}</span>
              <span className="text-amber-300">Generated: {hoveredItem.generated}</span>
              <span className="text-slate-400">Pending: {hoveredItem.pending}</span>
            </div>

            {onSelectWeek && (
              <div className="mt-2 flex items-center justify-between border-t border-white/[0.07] pt-1.5 text-[10px] text-sky-300">
                <span>Click to filter Catalog</span>
                <ArrowUpRight className="h-3 w-3" />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
