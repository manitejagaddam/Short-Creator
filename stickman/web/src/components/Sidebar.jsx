import React from 'react';
import { motion as Motion } from 'framer-motion';
import {
  BrainCircuit,
  ChevronLeft,
  ChevronRight,
  Clapperboard,
  Film,
  LayoutDashboard,
  Radio,
  Settings,
  X,
} from 'lucide-react';

export const NAV_ITEMS = [
  { id: 'storyline', label: 'Storyline Studio', shortLabel: 'Create', icon: Clapperboard },
  { id: 'overview', label: 'Overview & Scale', shortLabel: 'Overview', icon: LayoutDashboard },
  { id: 'catalog', label: 'Catalog & Studio', shortLabel: 'Catalog', icon: Film },
  { id: 'brain', label: 'AI Content Brain', shortLabel: 'Brain', icon: BrainCircuit },
  { id: 'orchestrator', label: 'Orchestrator', shortLabel: 'Run', icon: Radio },
  { id: 'settings', label: 'Settings & Locks', shortLabel: 'Settings', icon: Settings },
];

export function ZinkerBrandMark({ className = 'h-9 w-9' }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-label="Zinker Brand">
      <rect width="64" height="64" rx="16" fill="#0F172A" />
      <circle cx="32" cy="23" r="11" fill="#FCFBF7" stroke="#111318" strokeWidth="3.5" />
      <circle cx="28" cy="22" r="2" fill="#111318" />
      <circle cx="36" cy="22" r="2" fill="#111318" />
      <path d="M27 27 Q32 31 37 27" fill="none" stroke="#111318" strokeWidth="2.4" strokeLinecap="round" />
      <line x1="32" y1="34" x2="32" y2="49" stroke="#FCFBF7" strokeWidth="4" strokeLinecap="round" />
      <path d="M22 36 Q32 33 44 38 L52 34" fill="none" stroke="#FF6B35" strokeWidth="5" strokeLinecap="round" />
      <line x1="32" y1="49" x2="25" y2="57" stroke="#FCFBF7" strokeWidth="3.5" strokeLinecap="round" />
      <line x1="32" y1="49" x2="39" y2="57" stroke="#FCFBF7" strokeWidth="3.5" strokeLinecap="round" />
    </svg>
  );
}

export default function Sidebar({
  activeTab,
  onSelectTab,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  mode,
  connectedLabel,
  episodeCount,
  dailyQuota,
}) {
  const modeBadge =
    mode === 'local'
      ? { text: 'Local Studio :8788', dot: 'bg-emerald-400', cls: 'text-emerald-300 border-emerald-500/30 bg-emerald-500/10' }
      : mode === 'github'
      ? { text: 'GitHub API', dot: 'bg-sky-400', cls: 'text-sky-300 border-sky-500/25 bg-sky-500/10' }
      : { text: 'Preview Mode', dot: 'bg-amber-400', cls: 'text-amber-300 border-amber-500/25 bg-amber-500/10' };

  const sidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col justify-between bg-[#070B14]/95 backdrop-blur-2xl border-r border-white/[0.08]">
      <div>
        <div className="flex h-16 items-center justify-between border-b border-white/[0.08] px-4">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="relative h-9 w-9 shrink-0 overflow-hidden rounded-xl border border-orange-400/40 shadow-[0_0_20px_-6px_rgba(255,107,53,0.6)]">
              <ZinkerBrandMark className="h-full w-full" />
            </div>
            {(!collapsed || isMobile) && (
              <div className="min-w-0">
                <div className="truncate bg-gradient-to-r from-white to-orange-200 bg-clip-text text-sm font-bold tracking-tight text-transparent">
                  Zinker Studio
                </div>
                <div className="truncate font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Stickman Console v1.0
                </div>
              </div>
            )}
          </div>
          {isMobile ? (
            <button
              type="button"
              onClick={onCloseMobile}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.06] hover:text-slate-100"
              aria-label="Close navigation"
            >
              <X className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onToggleCollapse}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.06] hover:text-slate-100 transition-colors"
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
            </button>
          )}
        </div>

        <nav className="space-y-1.5 p-3" aria-label="Zinker navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  onSelectTab(item.id);
                  if (isMobile) onCloseMobile();
                }}
                title={collapsed && !isMobile ? item.label : undefined}
                className={`relative group flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-medium transition-colors ${
                  active ? 'text-white' : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-100'
                }`}
              >
                {active && (
                  <Motion.span
                    layoutId={isMobile ? 'z-pill-mob' : 'z-pill-desk'}
                    transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                    className="absolute inset-0 rounded-xl border border-orange-400/35 bg-gradient-to-r from-orange-500/20 via-indigo-500/10 to-transparent shadow-[0_0_24px_-8px_rgba(255,107,53,0.55)]"
                  />
                )}
                <Icon
                  className={`relative z-10 h-4 w-4 shrink-0 transition-colors ${
                    active ? 'text-orange-300' : 'text-slate-400 group-hover:text-slate-200'
                  }`}
                />
                {(!collapsed || isMobile) && (
                  <span className="relative z-10 truncate flex-1">{item.label}</span>
                )}
                {(!collapsed || isMobile) && item.id === 'catalog' && (
                  <span className="relative z-10 rounded-md bg-white/[0.07] px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {episodeCount}
                  </span>
                )}
                {(!collapsed || isMobile) && item.id === 'storyline' && (
                  <span className="relative z-10 rounded-md bg-orange-500/20 border border-orange-400/30 px-1.5 py-0.5 font-mono text-[9px] text-orange-200">
                    NEW
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {(!collapsed || isMobile) && (
        <div className="space-y-3 border-t border-white/[0.08] p-3">
          <div className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs ${modeBadge.cls}`}>
            <span className={`h-2 w-2 shrink-0 rounded-full ${modeBadge.dot}`} />
            <div className="min-w-0">
              <div className="font-semibold leading-tight">{modeBadge.text}</div>
              <div className="truncate text-[10px] opacity-80">{connectedLabel}</div>
            </div>
          </div>

          <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3 py-2.5 text-[11px] text-slate-400">
            <div className="flex items-center justify-between font-medium text-slate-200">
              <span>Daily Cadence</span>
              <span className="font-mono text-orange-300">{dailyQuota}/day</span>
            </div>
            <div className="mt-1 text-[10px] text-slate-400">
              09:00 Daily (&lt;20s) · 20:00 Comedy
            </div>
          </div>
        </div>
      )}
    </div>
  );

  return (
    <>
      <aside className={`hidden lg:block shrink-0 transition-all duration-200 ${collapsed ? 'w-[76px]' : 'w-64'}`}>
        <div className="sticky top-0 h-screen">{sidebarContent(false)}</div>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <button
            type="button"
            aria-label="Close menu backdrop"
            className="fixed inset-0 bg-black/70 backdrop-blur-sm"
            onClick={onCloseMobile}
          />
          <div className="relative z-10 h-full w-72">{sidebarContent(true)}</div>
        </div>
      )}
    </>
  );
}
