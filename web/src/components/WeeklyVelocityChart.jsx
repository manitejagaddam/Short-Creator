import React, { useMemo, useState } from 'react';

export default function WeeklyVelocityChart({ weeks = [] }) {
  const [hoveredIdx, setHoveredIdx] = useState(null);

  const chartData = useMemo(() => {
    if (!weeks.length) return [];
    return weeks.map((w) => ({
      week: w.week,
      label: `W${w.week}`,
      fullLabel: w.week_label || `Week ${w.week}`,
      uploaded: Number(w.uploaded || 0),
      scheduled: Number(w.scheduled || 0),
      generated: Number(w.generated || 0),
      pending: Number(w.pending || 0),
      total: Number(w.total || 0),
    }));
  }, [weeks]);

  const maxTotal = useMemo(() => {
    const m = Math.max(10, ...chartData.map((d) => d.total));
    return Math.ceil(m / 5) * 5;
  }, [chartData]);

  const svgWidth = 560;
  const svgHeight = 220;
  const padLeft = 34;
  const padRight = 18;
  const padTop = 18;
  const padBottom = 34;
  const plotW = svgWidth - padLeft - padRight;
  const plotH = svgHeight - padTop - padBottom;

  const barSlotW = chartData.length ? plotW / chartData.length : plotW;
  const barW = Math.min(46, Math.max(22, barSlotW * 0.48));

  const yTicks = [0, Math.round(maxTotal * 0.33), Math.round(maxTotal * 0.66), maxTotal];

  const completionLinePoints = chartData
    .map((d, idx) => {
      const cx = padLeft + idx * barSlotW + barSlotW / 2;
      const activeDone = d.uploaded + d.scheduled + d.generated;
      const cy = padTop + plotH - (activeDone / maxTotal) * plotH;
      return `${cx},${cy}`;
    })
    .join(' ');

  const hovered = hoveredIdx != null ? chartData[hoveredIdx] : null;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 text-slate-300">
            <span className="h-2.5 w-2.5 rounded-sm bg-emerald-400" />
            Uploaded
          </span>
          <span className="inline-flex items-center gap-1.5 text-slate-300">
            <span className="h-2.5 w-2.5 rounded-sm bg-indigo-400" />
            Scheduled
          </span>
          <span className="inline-flex items-center gap-1.5 text-slate-300">
            <span className="h-2.5 w-2.5 rounded-sm bg-amber-400" />
            Generated
          </span>
          <span className="inline-flex items-center gap-1.5 text-slate-300">
            <span className="h-2.5 w-2.5 rounded-sm bg-slate-600" />
            Pending
          </span>
        </div>
        {hovered ? (
          <span className="font-mono text-[11px] text-indigo-300">
            {hovered.label}: {hovered.uploaded} up · {hovered.scheduled} sch · {hovered.generated} gen · {hovered.pending} pend
          </span>
        ) : (
          <span className="font-mono text-[11px] text-slate-400">Hover bar for breakdown</span>
        )}
      </div>

      <div className="w-full overflow-hidden">
        <svg
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="w-full h-52 select-none"
          role="img"
          aria-label="Weekly Velocity and Runway Chart"
        >
          {yTicks.map((tick) => {
            const y = padTop + plotH - (tick / maxTotal) * plotH;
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
                  y={y + 4}
                  textAnchor="end"
                  fill="#64748b"
                  fontSize="10"
                  fontFamily="ui-monospace, monospace"
                >
                  {tick}
                </text>
              </g>
            );
          })}

          {chartData.map((d, idx) => {
            const cx = padLeft + idx * barSlotW + barSlotW / 2;
            const x = cx - barW / 2;
            let currentY = padTop + plotH;

            const segments = [
              { key: 'uploaded', value: d.uploaded, color: '#34d399' },
              { key: 'scheduled', value: d.scheduled, color: '#818cf8' },
              { key: 'generated', value: d.generated, color: '#fbbf24' },
              { key: 'pending', value: d.pending, color: '#334155' },
            ];

            const isHovered = hoveredIdx === idx;

            return (
              <g
                key={d.week}
                onMouseEnter={() => setHoveredIdx(idx)}
                onMouseLeave={() => setHoveredIdx(null)}
                className="cursor-pointer"
              >
                {isHovered && (
                  <rect
                    x={x - 5}
                    y={padTop - 4}
                    width={barW + 10}
                    height={plotH + 8}
                    rx={6}
                    fill="rgba(99,102,241,0.08)"
                  />
                )}
                {segments.map((seg) => {
                  if (seg.value <= 0) return null;
                  const h = Math.max(2, (seg.value / maxTotal) * plotH);
                  currentY -= h;
                  return (
                    <rect
                      key={seg.key}
                      x={x}
                      y={currentY}
                      width={barW}
                      height={h}
                      rx={2}
                      fill={seg.color}
                      opacity={hoveredIdx == null || isHovered ? 0.95 : 0.6}
                    />
                  );
                })}
                <text
                  x={cx}
                  y={padTop + plotH + 16}
                  textAnchor="middle"
                  fill={isHovered ? '#e2e8f0' : '#94a3b8'}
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
                  fill="#64748b"
                  fontSize="9.5"
                  fontFamily="ui-monospace, monospace"
                >
                  {d.total} eps
                </text>
              </g>
            );
          })}

          {chartData.length > 1 && (
            <>
              <polyline
                fill="none"
                stroke="#38bdf8"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                points={completionLinePoints}
              />
              {chartData.map((d, idx) => {
                const cx = padLeft + idx * barSlotW + barSlotW / 2;
                const activeDone = d.uploaded + d.scheduled + d.generated;
                const cy = padTop + plotH - (activeDone / maxTotal) * plotH;
                return (
                  <circle
                    key={`pt-${d.week}`}
                    cx={cx}
                    cy={cy}
                    r={hoveredIdx === idx ? 4.5 : 3}
                    fill="#090D16"
                    stroke="#38bdf8"
                    strokeWidth="2"
                  />
                );
              })}
            </>
          )}
        </svg>
      </div>
    </div>
  );
}
