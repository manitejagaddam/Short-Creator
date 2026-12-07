import React from 'react';
import { motion as Motion } from 'framer-motion';
import {
  BrainCircuit,
  ChevronLeft,
  ChevronRight,
  Film,
  LayoutDashboard,
  Radio,
  Settings,
  X,
} from 'lucide-react';

const NAV_ITEMS = [
  { id: 'overview', label: 'Overview & Scale', shortLabel: 'Overview', icon: LayoutDashboard },
  { id: 'catalog', label: 'Catalog & Studio', shortLabel: 'Catalog', icon: Film },
  { id: 'brain', label: 'AI Content Brain', shortLabel: 'Brain', icon: BrainCircuit },
  { id: 'orchestrator', label: 'Cloud Orchestrator', shortLabel: 'Orchestrator', icon: Radio },
  { id: 'settings', label: 'Connection & Settings', shortLabel: 'Settings', icon: Settings },
];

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
    mode === 'supabase'
      ? { text: 'Supabase Live', dot: 'bg-emerald-400', cls: 'text-emerald-300 border-emerald-500/30 bg-emerald-500/10' }
      : mode === 'github'
      ? { text: 'GitHub API', dot: 'bg-sky-400', cls: 'text-sky-300 border-sky-500/25 bg-sky-500/10' }
      : mode === 'local'
      ? { text: 'Local Studio', dot: 'bg-indigo-400', cls: 'text-indigo-300 border-indigo-500/25 bg-indigo-500/10' }
      : { text: 'Preview Mode', dot: 'bg-amber-400', cls: 'text-amber-300 border-amber-500/25 bg-amber-500/10' };

  const sidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col justify-between bg-[#070B14]/95 backdrop-blur-2xl border-r border-white/[0.08]">
      <div>
        <div className="flex h-16 items-center justify-between border-b border-white/[0.08] px-4">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="relative h-9 w-9 shrink-0 overflow-hidden rounded-xl border border-indigo-400/35 bg-gradient-to-br from-indigo-500/25 to-emerald-500/20 shadow-[0_0_20px_-6px_rgba(99,102,241,0.6)]">
              <img
                src="./brand/tiny_genius_avatar_icon.png"
                alt="Tiny Genius"
                className="h-full w-full object-cover"
              />
            </div>
            {(!collapsed || isMobile) && (
              <div className="min-w-0">
                <div className="truncate bg-gradient-to-r from-white to-indigo-200 bg-clip-text text-sm font-bold tracking-tight text-transparent">
                  Tiny Genius
                </div>
                <div className="truncate font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Studio Console v2.5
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
              title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
            </button>
          )}
        </div>

        <nav className="space-y-1.5 p-3" aria-label="Studio navigation">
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
                    layoutId={isMobile ? 'sidebar-pill-mobile' : 'sidebar-pill-desktop'}
                    transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                    className="absolute inset-0 rounded-xl border border-indigo-400/35 bg-gradient-to-r from-indigo-500/20 via-sky-500/10 to-transparent shadow-[0_0_24px_-8px_rgba(99,102,241,0.55)]"
                  />
                )}
                <Icon
                  className={`relative z-10 h-4 w-4 shrink-0 transition-colors ${
                    active ? 'text-indigo-300' : 'text-slate-400 group-hover:text-slate-200'
                  }`}
                />
                {(!collapsed || isMobile) && (
                  <span className="relative z-10 truncate flex-1">{item.label}</span>
                )}
                {(!collapsed || isMobile) && item.id === 'catalog' && (
                  <span className="relative z-10 rounded-md border border-white/[0.08] bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-200">
                    {episodeCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      <div className="border-t border-white/[0.08] p-3 space-y-2.5">
        {!collapsed || isMobile ? (
          <div className="rounded-xl bg-[#0B1120]/90 border border-white/[0.08] p-3 space-y-2.5 shadow-inner">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <img
                  src="./mascot/waving.png"
                  alt="Tiny Genius Mascot"
                  className="h-6 w-6 rounded-full border border-white/[0.15] bg-[#131C31] object-contain"
                />
                <span className="text-[11px] font-medium text-slate-300">Connection</span>
              </div>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10px] ${modeBadge.cls}`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${modeBadge.dot}`} />
                {modeBadge.text}
              </span>
            </div>
            <div className="truncate font-mono text-[11px] text-slate-300" title={connectedLabel}>
              {connectedLabel}
            </div>
            <div className="flex items-center justify-between pt-1.5 border-t border-white/[0.07] font-mono text-[10px] text-slate-400">
              <span>CADENCE</span>
              <span className="text-slate-200">{dailyQuota}/day · 6 tracks</span>
            </div>
          </div>
        ) : (
          <div className="flex justify-center" title={`${modeBadge.text}: ${connectedLabel}`}>
            <span className={`h-2.5 w-2.5 rounded-full ${modeBadge.dot}`} />
          </div>
        )}
      </div>
    </div>
  );

  return (
    <>
      <aside
        className={`hidden lg:block shrink-0 transition-all duration-200 ${
          collapsed ? 'w-[74px]' : 'w-64'
        }`}
      >
        <div className="sticky top-0 h-screen">{sidebarContent(false)}</div>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/75 backdrop-blur-sm"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <div className="relative z-10 w-64 max-w-[85vw] h-full">{sidebarContent(true)}</div>
        </div>
      )}
    </>
  );
}
