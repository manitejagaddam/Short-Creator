import React, { useState } from 'react';
import { motion as Motion, useMotionTemplate, useMotionValue } from 'framer-motion';
import { cn } from '../../utils/cn';

/**
 * Aceternity UI CardSpotlight — interactive cursor-tracking radial aura + hairline shine.
 */
export function CardSpotlight({
  children,
  className,
  radius = 300,
  spotlightColor = 'rgba(99, 102, 241, 0.22)',
  onClick,
  ...props
}) {
  const mouseX = useMotionValue(0);
  const mouseY = useMotionValue(0);
  const [hovered, setHovered] = useState(false);

  function handleMouseMove(e) {
    const rect = e.currentTarget.getBoundingClientRect();
    mouseX.set(e.clientX - rect.left);
    mouseY.set(e.clientY - rect.top);
  }

  const background = useMotionTemplate`radial-gradient(${radius}px circle at ${mouseX}px ${mouseY}px, ${spotlightColor}, transparent 80%)`;

  return (
    <div
      onMouseMove={handleMouseMove}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onClick={onClick}
      className={cn(
        'group relative overflow-hidden rounded-2xl border border-white/[0.08] bg-[#0B1120]/85 backdrop-blur-xl transition-all duration-300',
        'shadow-[0_18px_40px_-24px_rgba(2,6,23,0.95),inset_0_1px_0_0_rgba(255,255,255,0.06)]',
        'hover:border-white/[0.18]',
        onClick && 'cursor-pointer',
        className
      )}
      {...props}
    >
      <Motion.div
        className="pointer-events-none absolute -inset-px rounded-2xl transition-opacity duration-300"
        style={{
          opacity: hovered ? 1 : 0,
          background,
        }}
      />
      <div
        className={cn(
          'pointer-events-none absolute inset-0 rounded-2xl bg-dot-white transition-opacity duration-300',
          hovered ? 'opacity-[0.14]' : 'opacity-0'
        )}
      />
      <div className="relative z-10 h-full">{children}</div>
    </div>
  );
}
