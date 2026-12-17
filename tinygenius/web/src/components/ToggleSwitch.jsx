export default function ToggleSwitch({ checked, onChange, label, tone = 'indigo' }) {
  const activeBg =
    tone === 'amber'
      ? 'border-amber-400/50 bg-amber-500/25'
      : tone === 'emerald'
      ? 'border-emerald-400/50 bg-emerald-500/25'
      : 'border-indigo-400/50 bg-indigo-500/30';
  const knobBg =
    tone === 'amber'
      ? 'bg-amber-300'
      : tone === 'emerald'
      ? 'bg-emerald-300'
      : 'bg-indigo-300';

  return (
    <button
      type="button"
      role="switch"
      aria-checked={Boolean(checked)}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 ${
        checked
          ? `${activeBg} text-white`
          : 'border-white/[0.12] bg-[#0B101B] text-slate-400 hover:text-slate-200'
      }`}
    >
      <span
        className={`relative inline-flex h-4 w-7 items-center rounded-full transition-colors ${
          checked ? 'bg-black/35' : 'bg-slate-800'
        }`}
      >
        <span
          className={`inline-block h-3 w-3 transform rounded-full transition-transform ${
            checked ? `translate-x-3.5 ${knobBg}` : 'translate-x-0.5 bg-slate-400'
          }`}
        />
      </span>
      <span>{label}</span>
    </button>
  );
}
