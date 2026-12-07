import React, { useState } from 'react';
import { AnimatePresence, motion as Motion } from 'framer-motion';
import { BrainCircuit, Film, LayoutDashboard, Radio, Settings } from 'lucide-react';
import { cn } from '../../utils/cn';

const DOCK_ITEMS = [
  { id: 'overview', label: 'Overview & Scale', icon: LayoutDashboard },
  { id: 'catalog', label: 'Catalog & Studio', icon: Film },
  { id: 'brain', label: 'AI Content Brain', icon: BrainCircuit },
  { id: 'orchestrator', label: 'Cloud Orchestrator', icon: Radio },
  { id: 'settings', label: 'Connection & Settings', icon: Settings },
];

/**
 * Aceternity UI FloatingDock — tactile spring-magnifying studio switcher dock.
 */
export function FloatingDock({ items = DOCK_ITEMS, activeId, onSelect, className }) {
  const [hoveredIdx, setHoveredIdx] = useState(null);

  return (
    <div
      className={cn(
        'fixed bottom-4 left-1/2 z-40 hidden -translate-x-1/2 md:flex items-center gap-2 rounded-2xl border border-white/[0.1] bg-[#080D1A]/85 px-3 py-2 backdrop-blur-2xl shadow-[0_20px_50px_-15px_rgba(0,0,0,0.85),inset_0_1px_0_0_rgba(255,255,255,0.08)]',
        className
      )}
      role="navigation"
      aria-label="Quick Studio Dock"
    >
      {items.map((item, idx) => {
        const Icon = item.icon;
        const active = activeId === item.id;
        const dist = hoveredIdx === null ? 99 : Math.abs(hoveredIdx - idx);
        const scale = dist === 0 ? 1.24 : dist === 1 ? 1.1 : 1;
        const lift = dist === 0 ? -6 : dist === 1 ? -2 : 0;

        return (
          <Motion.button
            key={item.id}
            type="button"
            onMouseEnter={() => setHoveredIdx(idx)}
            onMouseLeave={() => setHoveredIdx(null)}
            onClick={() => onSelect(item.id)}
            animate={{ scale, y: lift }}
            transition={{ type: 'spring', stiffness: 380, damping: 24 }}
            className={cn(
              'relative flex h-10 w-10 items-center justify-center rounded-xl border transition-colors',
              active
                ? 'border-indigo-400/50 bg-indigo-500/25 text-indigo-200 shadow-[0_0_18px_-4px_rgba(99,102,241,0.65)]'
                : 'border-white/[0.06] bg-white/[0.03] text-slate-400 hover:border-white/[0.16] hover:text-slate-100'
            )}
            aria-label={`Dock ${item.label}`}
          >
            <AnimatePresence>
              {hoveredIdx === idx && (
                <Motion.span
                  initial={{ opacity: 0, y: 6, scale: 0.92 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: 4, scale: 0.92 }}
                  className="pointer-events-none absolute -top-9 whitespace-nowrap rounded-lg border border-white/[0.12] bg-[#0B1120] px-2.5 py-1 text-[11px] font-medium text-slate-100 shadow-xl"
                >
                  {item.label}
                </Motion.span>
              )}
            </AnimatePresence>
            <Icon className="h-4 w-4" />
            {active && (
              <span className="absolute -bottom-1 h-1 w-3 rounded-full bg-indigo-400" />
            )}
          </Motion.button>
        );
      })}
    </div>
  );
}
