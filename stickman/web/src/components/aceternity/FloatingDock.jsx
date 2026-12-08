import React from 'react';
import { motion as Motion } from 'framer-motion';
import { cn } from '../../utils/cn';

export function FloatingDock({ items = [], activeId, onSelect, className }) {
  return (
    <div
      className={cn(
        'fixed bottom-4 left-1/2 z-40 -translate-x-1/2 flex items-center gap-1.5 rounded-2xl border border-white/[0.12] bg-[#080D1B]/90 px-2.5 py-2 shadow-[0_20px_50px_-12px_rgba(2,6,23,0.95)] backdrop-blur-xl lg:hidden',
        className
      )}
      role="navigation"
      aria-label="Quick studio navigation"
    >
      {items.map((item) => {
        const Icon = item.icon;
        const isActive = activeId === item.id;
        return (
          <Motion.button
            key={item.id}
            type="button"
            onClick={() => onSelect(item.id)}
            whileTap={{ scale: 0.94 }}
            className={cn(
              'relative flex flex-col items-center justify-center rounded-xl px-2.5 py-1.5 text-[10px] font-medium transition-colors min-w-[52px]',
              isActive
                ? 'bg-orange-500/25 text-white border border-orange-400/40'
                : 'text-slate-400 hover:text-slate-100 hover:bg-white/[0.06]'
            )}
          >
            <Icon className={cn('h-4 w-4 mb-0.5', isActive ? 'text-orange-300' : 'text-slate-400')} />
            <span>{item.shortLabel || item.label}</span>
          </Motion.button>
        );
      })}
    </div>
  );
}
