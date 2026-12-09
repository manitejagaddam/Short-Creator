import React, { useEffect, useMemo, useState } from 'react';
import {
  BookOpenCheck,
  Check,
  Copy,
  Download,
  Eye,
  EyeOff,
  Printer,
  Sparkles,
  X,
} from 'lucide-react';
import { shortSeriesName } from '../utils/formatters';

function buildCompanionCardData(episodes, selectedWeek, trackFilter) {
  const wkNum = Number(selectedWeek || 1);
  const weekEps = (Array.isArray(episodes) ? episodes : []).filter((ep) => {
    if (Number(ep.week || 1) !== wkNum) return false;
    if (trackFilter === 'story') return !ep.use_mascot;
    if (trackFilter === 'stem') return Boolean(ep.use_mascot);
    if (trackFilter && trackFilter !== 'all') return ep.series_key === trackFilter;
    return true;
  });

  const sorted = [...weekEps].sort(
    (a, b) => Number(a.sequence_no || a.episode_id || 0) - Number(b.sequence_no || b.episode_id || 0)
  );

  // Pick 5 diverse episodes across tracks when possible for 5 Fun Facts ($0, zero LLM)
  const pickedFacts = [];
  const usedSeries = new Set();
  for (const ep of sorted) {
    if (pickedFacts.length >= 5) break;
    const sk = ep.series_key || ep.series || '';
    if (!usedSeries.has(sk)) {
      usedSeries.add(sk);
      pickedFacts.push(ep);
    }
  }
  for (const ep of sorted) {
    if (pickedFacts.length >= 5) break;
    if (!pickedFacts.some((x) => x.episode_id === ep.episode_id)) {
      pickedFacts.push(ep);
    }
  }

  const funFacts = pickedFacts.map((ep, idx) => ({
    num: idx + 1,
    episode_id: ep.episode_id,
    series: shortSeriesName(ep.series),
    title: ep.title,
    fact: ep.takeaway || ep.hook || ep.title,
    date: ep.scheduled_date,
  }));

  // Pick 3 curiosity quiz questions directly from episode hooks/titles ($0, zero LLM)
  const quizPool = sorted.filter((ep) => (ep.hook || ep.title || '').trim().length > 8);
  const step = Math.max(1, Math.floor(quizPool.length / 3));
  const quizEps = [];
  for (let i = 0; i < quizPool.length && quizEps.length < 3; i += step) {
    quizEps.push(quizPool[i]);
  }
  for (const ep of quizPool) {
    if (quizEps.length >= 3) break;
    if (!quizEps.some((q) => q.episode_id === ep.episode_id)) quizEps.push(ep);
  }

  const quizzes = quizEps.map((ep, idx) => {
    const rawHook = String(ep.hook || '').trim();
    const question = rawHook.includes('?')
      ? rawHook
      : `Episode #${ep.episode_id}: ${ep.title}${String(ep.title).endsWith('?') ? '' : ' — What do you think happened?'}`;
    return {
      num: idx + 1,
      episode_id: ep.episode_id,
      series: shortSeriesName(ep.series),
      question,
      answerHint: ep.takeaway || 'Discuss together as a family or classroom!',
    };
  });

  const weekLabel = sorted[0]?.week_label || `Week ${wkNum}`;
  return { week: wkNum, weekLabel, totalWeekEpisodes: sorted.length, funFacts, quizzes };
}

function formatMarkdownCard(card) {
  const lines = [
    `# Tiny Genius — Weekly Parent & Teacher Companion Card`,
    `**${card.weekLabel}** · ${card.totalWeekEpisodes} Episodes · Ages 4–10`,
    '',
    `## 5 Fun Facts to Share Together`,
    ...card.funFacts.map(
      (f) => `${f.num}. **${f.title}** _(Ep #${f.episode_id} · ${f.series})_\n   - ${f.fact}`
    ),
    '',
    `## 3 Family / Classroom Quiz Questions`,
    ...card.quizzes.map(
      (q) =>
        `${q.num}. **${q.question}** _(Ep #${q.episode_id} · ${q.series})_\n   - _Answer Idea:_ ${q.answerHint}`
    ),
    '',
    `---`,
    `Generated locally at $0 cost from Tiny Genius catalog metadata.`,
  ];
  return lines.join('\n');
}

export default function CompanionCardsModal({ open, onClose, episodes = [], initialWeek = 1 }) {
  const weekOptions = useMemo(() => {
    const wks = [...new Set((episodes || []).map((e) => Number(e.week || 1)).filter(Boolean))];
    return wks.length ? wks.sort((a, b) => a - b) : [1];
  }, [episodes]);

  const [selectedWeek, setSelectedWeek] = useState(() => Number(initialWeek || weekOptions[0] || 1));
  const [trackFilter, setTrackFilter] = useState('all');
  const [showAnswers, setShowAnswers] = useState(true);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (open && initialWeek) {
      setSelectedWeek(Number(initialWeek));
    }
  }, [open, initialWeek]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const card = useMemo(
    () => buildCompanionCardData(episodes, selectedWeek, trackFilter),
    [episodes, selectedWeek, trackFilter]
  );

  if (!open) return null;

  const handleDownloadMarkdown = () => {
    const md = formatMarkdownCard(card);
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `tiny-genius-week-${card.week}-companion-card.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(formatMarkdownCard(card));
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failures in restricted contexts
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-label="Printable Weekly Parent and Teacher Companion Cards"
    >
      <div className="no-print fixed inset-0 bg-black/80 backdrop-blur-sm" onClick={onClose} aria-hidden="true" />

      <div className="relative z-10 flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-white/[0.12] bg-[#0B101B] shadow-2xl">
        {/* Toolbar (hidden on print) */}
        <div className="no-print flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] bg-[#080C16] px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-2.5">
            <BookOpenCheck className="h-5 w-5 text-emerald-400" />
            <div>
              <h2 className="text-sm font-semibold text-white">
                Printable Parent &amp; Teacher Companion Cards ($0)
              </h2>
              <p className="text-[11px] text-slate-400">
                Zero-LLM weekly summary sheet (5 fun facts + 3 quiz questions) built straight from catalog metadata.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.1] bg-white/[0.04] text-slate-300 hover:text-white"
            aria-label="Close companion cards"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Filter & Export Controls (hidden on print) */}
        <div className="no-print flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] bg-[#0D1322] px-4 py-3 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Select Companion Card Week"
              value={selectedWeek}
              onChange={(e) => setSelectedWeek(Number(e.target.value))}
              className="min-h-[34px] rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            >
              {weekOptions.map((wk) => (
                <option key={wk} value={wk}>
                  Week {wk}
                </option>
              ))}
            </select>

            <select
              aria-label="Select Track Scope"
              value={trackFilter}
              onChange={(e) => setTrackFilter(e.target.value)}
              className="min-h-[34px] rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            >
              <option value="all">All 6 Tracks</option>
              <option value="story">Storytelling Tracks (1–3)</option>
              <option value="stem">STEM Explainers (4–6)</option>
            </select>

            <button
              type="button"
              onClick={() => setShowAnswers((v) => !v)}
              className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 py-1.5 text-xs text-slate-200 hover:bg-white/[0.09]"
            >
              {showAnswers ? <Eye className="h-3.5 w-3.5 text-emerald-300" /> : <EyeOff className="h-3.5 w-3.5 text-slate-400" />}
              <span>{showAnswers ? 'Answers Shown' : 'Answers Hidden'}</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 py-1.5 text-xs text-slate-200 hover:bg-white/[0.1]"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>
            <button
              type="button"
              onClick={handleDownloadMarkdown}
              className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-100 hover:bg-indigo-500/25"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Export .md</span>
            </button>
            <button
              type="button"
              onClick={() => window.print()}
              className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              <Printer className="h-3.5 w-3.5" />
              <span>Print / PDF</span>
            </button>
          </div>
        </div>

        {/* Printable Sheet Preview */}
        <div className="flex-1 overflow-y-auto overscroll-contain bg-slate-950/60 p-4 sm:p-6">
          <article className="companion-print-sheet mx-auto max-w-3xl rounded-2xl border border-slate-200 bg-white p-6 sm:p-8 text-slate-900 shadow-xl">
            <header className="flex flex-wrap items-start justify-between gap-4 border-b-2 border-indigo-100 pb-4">
              <div>
                <div className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-[11px] font-semibold text-indigo-700">
                  <Sparkles className="h-3.5 w-3.5" />
                  Tiny Genius · Parent &amp; Teacher Companion Card
                </div>
                <h3 className="mt-2 text-xl font-bold tracking-tight text-slate-900">
                  {card.weekLabel}
                </h3>
                <p className="text-xs text-slate-600">
                  Curated family &amp; classroom discussion guide · Ages 4–10 · {card.totalWeekEpisodes} Shorts
                </p>
              </div>
              <div className="text-right font-mono text-[11px] text-slate-500">
                <div>5 Fun Facts</div>
                <div>3 Quiz Prompts</div>
              </div>
            </header>

            <section className="mt-5 space-y-3">
              <h4 className="text-sm font-bold uppercase tracking-wider text-indigo-700">
                5 Fun Facts to Explore Together
              </h4>
              {card.funFacts.length === 0 ? (
                <p className="text-xs text-slate-500">No episodes found for this filter.</p>
              ) : (
                <ol className="space-y-2.5">
                  {card.funFacts.map((fact) => (
                    <li
                      key={fact.episode_id}
                      className="rounded-xl border border-slate-200 bg-slate-50/80 px-4 py-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-bold text-slate-900">
                          {fact.num}. {fact.title}
                        </span>
                        <span className="rounded-md bg-indigo-100 px-2 py-0.5 font-mono text-[10px] font-medium text-indigo-800">
                          Ep #{fact.episode_id} · {fact.series}
                        </span>
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-slate-700">{fact.fact}</p>
                    </li>
                  ))}
                </ol>
              )}
            </section>

            <section className="mt-6 space-y-3">
              <h4 className="text-sm font-bold uppercase tracking-wider text-emerald-700">
                3 Bedtime / Classroom Quiz Questions
              </h4>
              {card.quizzes.length === 0 ? (
                <p className="text-xs text-slate-500">No quiz prompts available for this filter.</p>
              ) : (
                <ol className="space-y-2.5">
                  {card.quizzes.map((q) => (
                    <li
                      key={q.episode_id}
                      className="rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-bold text-slate-900">
                          Q{q.num}. {q.question}
                        </span>
                        <span className="font-mono text-[10px] text-emerald-800">Ep #{q.episode_id}</span>
                      </div>
                      {showAnswers && (
                        <p className="mt-1.5 text-xs text-emerald-900">
                          <span className="font-semibold">Clue / Takeaway:</span> {q.answerHint}
                        </p>
                      )}
                    </li>
                  ))}
                </ol>
              )}
            </section>

            <footer className="mt-6 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3 text-[11px] text-slate-500">
              <span>Tiny Genius Shorts &amp; Studio · Family-Safe Curiosity</span>
              <span>@tiny_genius_001</span>
            </footer>
          </article>
        </div>
      </div>
    </div>
  );
}
