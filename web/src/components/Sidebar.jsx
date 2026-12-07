import React from 'react';
import {
  Activity,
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
    <div className="flex h-full flex-col justify-between bg-[#0B101B] border-r border-slate-400/15">
      <div>
        <div className="flex h-16 items-center justify-between border-b border-slate-400/15 px-4">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-500/15 border border-indigo-400/30 text-indigo-300">
              <Activity className="h-4 w-4" />
            </div>
            {(!collapsed || isMobile) && (
              <div className="min-w-0">
                <div className="truncate text-sm font-semibold tracking-tight text-slate-100">
                  Tiny Genius
                </div>
                <div className="truncate font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Studio Console v2
                </div>
              </div>
            )}
          </div>
          {isMobile ? (
            <button
              type="button"
              onClick={onCloseMobile}
              className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              aria-label="Close navigation"
            >
              <X className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onToggleCollapse}
              className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800/80 hover:text-slate-100 transition-colors"
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
            </button>
          )}
        </div>

        <nav className="space-y-1 p-3" aria-label="Studio navigation">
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
                className={`group flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm font-medium transition-all ${
                  active
                    ? 'bg-indigo-500/15 text-indigo-200 border border-indigo-400/25 shadow-sm'
                    : 'text-slate-400 border border-transparent hover:bg-slate-800/60 hover:text-slate-100'
                }`}
              >
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    active ? 'text-indigo-300' : 'text-slate-400 group-hover:text-slate-200'
                  }`}
                />
                {(!collapsed || isMobile) && (
                  <span className="truncate flex-1">{item.label}</span>
                )}
                {(!collapsed || isMobile) && item.id === 'catalog' && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {episodeCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      <div className="border-t border-slate-400/15 p-3 space-y-2.5">
        {(!collapsed || isMobile) ? (
          <>
            <div className="rounded-lg bg-[#111827] border border-slate-400/15 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium text-slate-400">Connection</span>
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
              <div className="flex items-center justify-between pt-1 border-t border-slate-400/10 font-mono text-[10px] text-slate-400">
                <span>CADENCE</span>
                <span className="text-slate-200">{dailyQuota}/day · 6 tracks</span>
              </div>
            </div>
          </>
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
          collapsed ? 'w-[72px]' : 'w-64'
        }`}
      >
        <div className="sticky top-0 h-screen">{sidebarContent(false)}</div>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/70 backdrop-blur-xs"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <div className="relative z-10 w-64 max-w-[85vw] h-full">{sidebarContent(true)}</div>
        </div>
      )}
    </>
  );
}
