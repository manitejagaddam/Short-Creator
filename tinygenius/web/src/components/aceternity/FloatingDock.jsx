import React from 'react';
import { motion as Motion } from 'framer-motion';
import { BarChart3, BrainCircuit, CalendarClock, Film, Home, Settings } from 'lucide-react';
import { cn } from '../../utils/cn';

const DOCK_ITEMS = [
  { id: 'overview', label: 'Home', icon: Home, shortcut: '1' },
  { id: 'insights', label: 'Insights', icon: BarChart3, shortcut: '2' },
  { id: 'orchestrator', label: 'Schedule', icon: CalendarClock, shortcut: '3' },
  { id: 'catalog', label: 'Catalog', icon: Film, shortcut: '4' },
  { id: 'brain', label: 'Brain', icon: BrainCircuit, shortcut: '5' },
  { id: 'settings', label: 'Settings', icon: Settings, shortcut: '6' },
];

/**
 * Responsive Aceternity Command Navigation Dock — ergonomic on both mobile & desktop
 * with icons, short labels, Catalog episode badge, keyboard hints, and spring active pill.
 */
export function FloatingDock({
  items = DOCK_ITEMS,
  activeId,
  onSelect,
  episodeCount,
  className,
}) {
  return (
    <div
      className={cn(
        'pointer-events-none fixed inset-x-0 bottom-3 z-40 flex justify-center px-2.5 sm:px-4 pb-[env(safe-area-inset-bottom)]',
        className
      )}
    >
      <nav
        className="pointer-events-auto flex w-full max-w-[560px] sm:w-auto sm:max-w-none items-center justify-between sm:justify-center gap-1 sm:gap-1.5 rounded-2xl border border-white/[0.12] bg-[#070B16]/90 p-1.5 backdrop-blur-2xl shadow-[0_24px_60px_-14px_rgba(0,0,0,0.92),inset_0_1px_0_0_rgba(255,255,255,0.09)]"
        role="navigation"
        aria-label="Studio Command Navigation"
      >
        {items.map((item) => {
          const Icon = item.icon;
          const active = activeId === item.id;
          const showBadge = item.id === 'catalog' && episodeCount != null;

          return (
            <Motion.button
              key={item.id}
              type="button"
              onClick={() => onSelect(item.id)}
              whileTap={{ scale: 0.96 }}
              aria-current={active ? 'page' : undefined}
              aria-label={`${item.label}${item.shortcut ? ` (Shortcut ${item.shortcut})` : ''}`}
              title={`${item.label}${item.shortcut ? ` · Press ${item.shortcut}` : ''}`}
              className={cn(
                'group relative flex flex-1 sm:flex-initial min-h-[44px] flex-col sm:flex-row items-center justify-center gap-0.5 sm:gap-2 rounded-xl px-1.5 sm:px-3.5 py-1.5 text-center transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70',
                active
                  ? 'text-white'
                  : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-100'
              )}
            >
              {active && (
                <Motion.span
                  layoutId="floating-dock-active-pill"
                  transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                  className="absolute inset-0 rounded-xl border border-indigo-400/45 bg-gradient-to-r from-indigo-500/25 via-sky-500/15 to-emerald-500/15 shadow-[0_0_24px_-6px_rgba(99,102,241,0.75)]"
                />
              )}

              {active && (
                <Motion.span
                  layoutId="floating-dock-active-bar"
                  transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                  className="absolute -top-0.5 left-1/2 h-[2px] w-7 -translate-x-1/2 rounded-full bg-gradient-to-r from-indigo-300 via-sky-300 to-emerald-300"
                />
              )}

              <span className="relative z-10 flex items-center justify-center">
                <Icon
                  className={cn(
                    'h-4 w-4 shrink-0 transition-colors',
                    active ? 'text-indigo-200' : 'text-slate-400 group-hover:text-slate-200'
                  )}
                />
                {showBadge && (
                  <span className="sm:hidden absolute -right-3 -top-1.5 rounded-full border border-indigo-400/35 bg-[#0C1428] px-1 font-mono text-[8px] font-semibold leading-tight text-indigo-200">
                    {episodeCount}
                  </span>
                )}
              </span>

              <span className="relative z-10 text-[10px] sm:text-xs font-medium tracking-tight leading-none">
                {item.label}
              </span>

              {showBadge && (
                <span
                  className={cn(
                    'relative z-10 hidden sm:inline-flex items-center rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-semibold leading-none',
                    active
                      ? 'border-indigo-300/35 bg-indigo-400/20 text-indigo-100'
                      : 'border-white/[0.08] bg-white/[0.06] text-slate-300'
                  )}
                >
                  {episodeCount}
                </span>
              )}

              {item.shortcut && (
                <kbd
                  className={cn(
                    'relative z-10 hidden lg:inline-flex h-4 min-w-[16px] items-center justify-center rounded border px-1 font-mono text-[9px] leading-none',
                    active
                      ? 'border-indigo-300/30 bg-indigo-500/20 text-indigo-200'
                      : 'border-white/[0.08] bg-white/[0.03] text-slate-500 group-hover:text-slate-300'
                  )}
                >
                  {item.shortcut}
                </kbd>
              )}
            </Motion.button>
          );
        })}
      </nav>
    </div>
  );
}
