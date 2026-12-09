import {
  BarChart3,
  BrainCircuit,
  CalendarClock,
  Clapperboard,
  Film,
  Home,
  Settings,
} from 'lucide-react';

export const NAV_ITEMS = [
  { id: 'overview', label: 'Home', shortLabel: 'Home', icon: Home },
  { id: 'insights', label: 'Insights', shortLabel: 'Insights', icon: BarChart3 },
  { id: 'orchestrator', label: 'Schedule', shortLabel: 'Schedule', icon: CalendarClock },
  { id: 'storyline', label: 'Storyline', shortLabel: 'Storyline', icon: Clapperboard },
  { id: 'catalog', label: 'Catalog', shortLabel: 'Catalog', icon: Film },
  { id: 'brain', label: 'Brain', shortLabel: 'Brain', icon: BrainCircuit },
  { id: 'settings', label: 'Settings', shortLabel: 'Settings', icon: Settings },
];
