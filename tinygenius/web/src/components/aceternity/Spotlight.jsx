import React from 'react';
import { cn } from '../../utils/cn';

/**
 * Aceternity UI Spotlight + BackgroundBeams atmospheric studio layer.
 */
export function Spotlight({ className, fill = 'rgba(99, 102, 241, 0.28)' }) {
  return (
    <svg
      className={cn(
        'animate-spotlight pointer-events-none fixed z-[1] h-[150%] w-[130%] lg:w-[80%] opacity-0',
        className
      )}
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 3787 2842"
      fill="none"
      aria-hidden="true"
    >
      <g filter="url(#tg-spotlight-blur)">
        <ellipse
          cx="1924.71"
          cy="273.501"
          rx="1924.71"
          ry="273.501"
          transform="matrix(-0.822377 -0.568943 -0.568943 0.822377 3631.88 2291.09)"
          fill={fill}
        />
      </g>
      <defs>
        <filter
          id="tg-spotlight-blur"
          x="0.860352"
          y="0.838989"
          width="3785.16"
          height="2840.26"
          filterUnits="userSpaceOnUse"
          colorInterpolationFilters="sRGB"
        >
          <feFlood floodOpacity="0" result="BackgroundImageFix" />
          <feBlend mode="normal" in="SourceGraphic" in2="BackgroundImageFix" result="shape" />
          <feGaussianBlur stdDeviation="151" result="effect1_foregroundBlur_1065_8" />
        </filter>
      </defs>
    </svg>
  );
}

export function BackgroundBeams({ className }) {
  return (
    <div
      className={cn(
        'pointer-events-none absolute inset-0 overflow-hidden [mask-image:radial-gradient(ellipse_at_center,white_25%,transparent_80%)]',
        className
      )}
      aria-hidden="true"
    >
      <svg
        className="h-full w-full opacity-55"
        viewBox="0 0 1200 320"
        fill="none"
        preserveAspectRatio="none"
      >
        <defs>
          <linearGradient id="tg-beam-1" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="rgba(56,189,248,0)" />
            <stop offset="45%" stopColor="rgba(99,102,241,0.55)" />
            <stop offset="75%" stopColor="rgba(16,185,129,0.5)" />
            <stop offset="100%" stopColor="rgba(16,185,129,0)" />
          </linearGradient>
          <linearGradient id="tg-beam-2" x1="100%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="rgba(244,63,94,0)" />
            <stop offset="50%" stopColor="rgba(139,92,246,0.45)" />
            <stop offset="100%" stopColor="rgba(56,189,248,0)" />
          </linearGradient>
        </defs>
        <path
          d="M-40 280 C 260 110, 520 260, 820 120 C 980 40, 1120 90, 1260 20"
          stroke="url(#tg-beam-1)"
          strokeWidth="1.8"
        />
        <path
          d="M-60 120 C 220 290, 580 50, 920 210 C 1060 270, 1180 180, 1280 140"
          stroke="url(#tg-beam-2)"
          strokeWidth="1.4"
        />
        <path
          d="M60 320 C 340 190, 650 300, 1240 60"
          stroke="url(#tg-beam-1)"
          strokeWidth="1.1"
          strokeDasharray="6 8"
        />
      </svg>
    </div>
  );
}
