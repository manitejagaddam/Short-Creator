import React from 'react';
import { motion as Motion } from 'framer-motion';
import { cn } from '../../utils/cn';

export function FloatingDock({ items = [], activeId, onSelect, className }) {
  return (
    <nav
      className={cn(
        'contain-scroll fixed bottom-4 left-1/2 z-40 -translate-x-1/2 flex items-center gap-1 sm:gap-1.5 rounded-2xl border border-white/[0.12] bg-[#080D1B]/92 px-2 sm:px-3 py-2 shadow-[0_20px_50px_-12px_rgba(2,6,23,0.95)] backdrop-blur-xl max-w-[calc(100vw-1.5rem)] overflow-x-auto',
        className
      )}
      aria-label="Zinker Studio navigation"
    >
      {items.map((item) => {
        const Icon = item.icon;
        const isActive = activeId === item.id;
        return (
          <Motion.button
            key={item.id}
            type="button"
            onClick={() => onSelect(item.id)}
            whileTap={{ scale: 0.96 }}
            aria-current={isActive ? 'page' : undefined}
            className={cn(
              'relative flex flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 rounded-xl px-2.5 sm:px-3.5 py-1.5 sm:py-2 text-[10px] sm:text-xs font-medium transition-colors min-w-[52px] sm:min-w-0 shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400/80',
              isActive
                ? 'text-white'
                : 'text-slate-400 hover:text-slate-100 hover:bg-white/[0.06]'
            )}
          >
            {isActive && (
              <Motion.span
                layoutId="zinker-dock-active"
                transition={{ type: 'spring', stiffness: 440, damping: 34 }}
                className="absolute inset-0 rounded-xl border border-orange-400/45 bg-gradient-to-r from-orange-500/25 via-amber-500/15 to-orange-500/10 shadow-[0_0_24px_-8px_rgba(255,107,53,0.6)]"
              />
            )}
            <Icon className={cn('relative z-10 h-4 w-4 shrink-0', isActive ? 'text-orange-300' : 'text-slate-400')} />
            <span className="relative z-10 whitespace-nowrap">{item.shortLabel || item.label}</span>
          </Motion.button>
        );
      })}
    </nav>
  );
}
