import {
  BrainCircuit,
  Clapperboard,
  Film,
  LayoutDashboard,
  Radio,
  Settings,
} from 'lucide-react';

export const NAV_ITEMS = [
  { id: 'storyline', label: 'Storyline Studio', shortLabel: 'Create', icon: Clapperboard },
  { id: 'overview', label: 'Overview & Scale', shortLabel: 'Overview', icon: LayoutDashboard },
  { id: 'catalog', label: 'Catalog & Studio', shortLabel: 'Catalog', icon: Film },
  { id: 'brain', label: 'AI Content Brain', shortLabel: 'Brain', icon: BrainCircuit },
  { id: 'orchestrator', label: 'Orchestrator', shortLabel: 'Run', icon: Radio },
  { id: 'settings', label: 'Settings & Locks', shortLabel: 'Settings', icon: Settings },
];
