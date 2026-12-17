export default function ExecutionModeToggle({
  isDryRun,
  onChange,
  liveLabel = 'Live Run',
  dryLabel = 'Dry Run',
  ariaLabel = 'Execution mode',
}) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className="grid grid-cols-2 rounded-xl border border-white/[0.1] bg-[#070B15] p-1 gap-1"
    >
      <button
        type="button"
        role="radio"
        aria-checked={!isDryRun}
        onClick={() => onChange(false)}
        className={`min-h-[34px] rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-all ${
          !isDryRun
            ? 'bg-indigo-500 text-white shadow-[0_0_16px_-4px_rgba(99,102,241,0.75)]'
            : 'text-slate-400 hover:text-slate-200'
        }`}
      >
        {liveLabel}
      </button>
      <button
        type="button"
        role="radio"
        aria-checked={isDryRun}
        onClick={() => onChange(true)}
        className={`min-h-[34px] rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-all ${
          isDryRun
            ? 'bg-emerald-500/20 text-emerald-200 border border-emerald-400/40 shadow-[0_0_16px_-6px_rgba(16,185,129,0.5)]'
            : 'text-slate-400 hover:text-slate-200'
        }`}
      >
        {dryLabel}
      </button>
    </div>
  );
}
