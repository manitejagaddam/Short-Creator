import React from 'react';
import { cn } from '../../utils/cn';

/**
 * Aceternity UI MovingBorder CTA Button — rotating luminous border sweep.
 */
export function MovingBorderButton({
  children,
  className,
  containerClassName,
  borderColorClass = 'from-indigo-400 via-cyan-300 to-emerald-400',
  disabled = false,
  type = 'button',
  onClick,
  ...props
}) {
  return (
    <button
      type={type}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'group relative inline-flex overflow-hidden rounded-xl p-[1px] transition-transform duration-200 active:scale-[0.98] disabled:opacity-50 disabled:pointer-events-none',
        containerClassName
      )}
      {...props}
    >
      <span
        className={cn(
          'pointer-events-none absolute inset-[-140%] animate-border-spin bg-[conic-gradient(from_90deg_at_50%_50%,#6366F1_0%,#22D3EE_25%,#10B981_50%,#312E81_75%,#6366F1_100%)] opacity-85 group-hover:opacity-100 transition-opacity',
          borderColorClass
        )}
      />
      <span
        className={cn(
          'relative inline-flex h-full w-full items-center justify-center gap-2 rounded-[11px] bg-[#090F1E]/95 px-4 py-2 text-xs font-semibold text-slate-100 backdrop-blur-xl transition-colors group-hover:bg-[#0D162B]',
          className
        )}
      >
        {children}
      </span>
    </button>
  );
}

/**
 * Aceternity UI HoverBorderGradient Pill / Secondary Action.
 */
export function HoverBorderGradient({
  children,
  className,
  as = 'button',
  ...props
}) {
  const Comp = as;
  return (
    <Comp
      className={cn(
        'group relative inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-[#0B1222]/90 px-3.5 py-1.5 text-xs font-medium text-slate-200',
        'shadow-[0_0_20px_-10px_rgba(99,102,241,0.5)] transition-all duration-200 hover:border-indigo-400/50 hover:bg-[#111B33] hover:text-white',
        className
      )}
      {...props}
    >
      {children}
    </Comp>
  );
}
