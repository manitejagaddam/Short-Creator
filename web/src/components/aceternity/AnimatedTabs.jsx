import React from 'react';
import { motion as Motion } from 'framer-motion';
import { cn } from '../../utils/cn';

/**
 * Aceternity UI AnimatedTabs — spring layoutId sliding pill tabs.
 */
export function AnimatedTabs({
  tabs,
  activeValue,
  onChange,
  layoutGroup = 'tg-tabs',
  className,
}) {
  return (
    <div
      className={cn(
        'flex flex-wrap items-center gap-1 rounded-xl border border-white/[0.08] bg-[#070B14]/90 p-1',
        className
      )}
    >
      {tabs.map((t) => {
        const active = activeValue === t.value;
        return (
          <button
            key={t.value}
            type="button"
            onClick={() => onChange(t.value)}
            className={cn(
              'relative rounded-lg px-3 py-1.5 text-xs font-medium transition-colors',
              active ? 'text-white' : 'text-slate-400 hover:text-slate-200'
            )}
          >
            {active && (
              <Motion.span
                layoutId={layoutGroup}
                transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                className="absolute inset-0 rounded-lg border border-indigo-400/35 bg-gradient-to-r from-indigo-500/25 via-sky-500/15 to-emerald-500/20 shadow-[0_0_16px_-4px_rgba(99,102,241,0.5)]"
              />
            )}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              {t.icon && <t.icon className="h-3.5 w-3.5" />}
              <span>{t.label}</span>
              {t.badge != null && (
                <span className="rounded-md bg-white/[0.08] px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {t.badge}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}
