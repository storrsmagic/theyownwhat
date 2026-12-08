import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  Building2,
  Check,
  ClipboardList,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileSpreadsheet,
  FileText,
  Gavel,
  Globe,
  Home,
  Info,
  Link2,
  Loader2,
  Newspaper,
  Printer,
  ShieldAlert,
  Sparkles,
  X,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

const dossierMarkdownComponents = {
  h1: ({ node, ...props }) => (
    <h2 className="mt-0 mb-5 border-b border-slate-200 pb-3 text-2xl font-black leading-tight tracking-tight text-slate-950" {...props} />
  ),
  h2: ({ node, ...props }) => (
    <h2 className="mt-6 mb-3 border-b border-slate-100 pb-2.5 text-xl font-black leading-tight tracking-tight text-slate-950" {...props} />
  ),
  h3: ({ node, ...props }) => (
    <h3 className="mt-6 mb-3 text-lg font-black leading-tight tracking-tight text-slate-900" {...props} />
  ),
  h4: ({ node, ...props }) => (
    <h4 className="mt-5 mb-2.5 text-[11.5px] font-black uppercase tracking-[0.14em] text-slate-600" {...props} />
  ),
  p: ({ node, ...props }) => (
    <p className="mb-3.5 last:mb-0 text-[14.5px] leading-relaxed text-slate-700" {...props} />
  ),
  a: ({ node, href, children, ...props }) => {
    const cleanHref = typeof href === 'string' ? href.replace(/^https?:\/\/(https?:\/\/)/i, '$1') : href;
    const external = cleanHref?.startsWith('http');
    return (
      <a
        href={cleanHref}
        target={external ? '_blank' : undefined}
        rel={external ? 'noopener noreferrer' : undefined}
        className="font-semibold text-blue-700 underline decoration-blue-300 underline-offset-3 transition-colors hover:text-blue-950 hover:decoration-blue-600 break-words"
        {...props}
      >
        {children}
        {external && <ExternalLink size={11} aria-hidden="true" className="ml-1 inline-block align-baseline shrink-0" />}
      </a>
    );
  },
  table: ({ node, ...props }) => (
    <div className="my-4 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs">
      <div className="overflow-x-auto">
        <table className="min-w-[640px] w-full border-separate border-spacing-0 text-left text-xs sm:text-[13px]" {...props} />
      </div>
    </div>
  ),
  thead: ({ node, ...props }) => (
    <thead className="bg-slate-100/90" {...props} />
  ),
  th: ({ node, ...props }) => (
    <th
      scope="col"
      className="border-b border-slate-200 px-3.5 py-2.5 text-left text-[10.5px] font-black uppercase tracking-wider text-slate-600"
      {...props}
    />
  ),
  td: ({ node, ...props }) => (
    <td
      className="border-t border-slate-100 px-3.5 py-2.5 align-top text-[12.5px] leading-snug text-slate-700 first:font-semibold first:text-slate-900"
      {...props}
    />
  ),
  ul: ({ node, ...props }) => (
    <ul className="mb-4 mt-1.5 list-disc space-y-1.5 pl-5 text-[14px] leading-relaxed text-slate-700 marker:text-blue-600" {...props} />
  ),
  ol: ({ node, ...props }) => (
    <ol className="mb-4 mt-1.5 list-decimal space-y-1.5 pl-5 text-[14px] leading-relaxed text-slate-700 marker:font-bold marker:text-blue-700" {...props} />
  ),
  li: ({ node, ...props }) => (
    <li className="pl-0.5" {...props} />
  ),
  blockquote: ({ node, ...props }) => (
    <blockquote className="my-4 rounded-r-xl border-l-4 border-amber-400 bg-amber-50/90 px-4 py-2.5 text-xs sm:text-[13px] font-medium leading-relaxed text-amber-950" {...props} />
  ),
  strong: ({ node, ...props }) => (
    <strong className="font-extrabold text-slate-950" {...props} />
  ),
  code: ({ node, ...props }) => (
    <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[12px] font-semibold text-slate-800 border border-slate-200/70" {...props} />
  ),
  hr: ({ node, ...props }) => (
    <hr className="my-6 border-slate-200" {...props} />
  ),
};

const SECTION_META = [
  { match: /executive summary/i, icon: Sparkles, kicker: 'Overview', tone: 'amber' },
  { match: /investigative briefing|external research|public reputation/i, icon: Newspaper, kicker: 'Cited External Research', tone: 'emerald' },
  { match: /corporate shell|principals|lineage/i, icon: Building2, kicker: 'Corporate Graph', tone: 'blue' },
  { match: /eviction|code enforcement|habitability|subsidy/i, icon: Gavel, kicker: 'Accountability Signals', tone: 'rose' },
  { match: /portfolio footprint|key properties/i, icon: Home, kicker: 'Property Ledger', tone: 'indigo' },
  { match: /cited sources|methodology|verification/i, icon: ClipboardList, kicker: 'Sources & Verification', tone: 'slate' },
];

const TONE_CLASSES = {
  amber: 'bg-amber-50 text-amber-700 border-amber-200',
  emerald: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  blue: 'bg-blue-50 text-blue-700 border-blue-200',
  rose: 'bg-rose-50 text-rose-700 border-rose-200',
  indigo: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  slate: 'bg-slate-100 text-slate-700 border-slate-200',
};

function getSectionMeta(title = '') {
  return (
    SECTION_META.find((item) => item.match.test(title)) || {
      icon: BarChart3,
      kicker: 'Section',
      tone: 'slate',
    }
  );
}

function cleanTitle(title = '') {
  return String(title).replace(/^\d+\.\s*/, '').trim();
}

function splitDossierSections(markdown = '') {
  const lines = String(markdown || '').split(/\r?\n/);
  const sections = [];
  let current = { title: 'Overview', body: [] };

  lines.forEach((line) => {
    const m = line.match(/^###\s+(.+?)\s*$/);
    if (m) {
      if (current.body.join('\n').trim() || current.title !== 'Overview') {
        sections.push({ title: current.title, body: current.body.join('\n').trim() });
      }
      current = { title: m[1].trim(), body: [] };
      return;
    }
    current.body.push(line);
  });

  if (current.body.join('\n').trim() || current.title !== 'Overview') {
    sections.push({ title: current.title, body: current.body.join('\n').trim() });
  }

  return sections.filter((s) => s.body);
}

function extractLeadFacts(body = '') {
  const facts = [];
  const rest = [];
  String(body || '')
    .split(/\r?\n/)
    .forEach((line) => {
      const m = line.match(/^\*\*([^*]+?):\*\*\s*(.+?)\s*$/);
      if (m && facts.length < 4) {
        facts.push({ label: m[1].trim(), value: m[2].replace(/`/g, '').trim() });
        return;
      }
      rest.push(line);
    });
  return { facts, body: rest.join('\n').trim() };
}

function fmtNum(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return '—';
  return n.toLocaleString();
}

function fmtCurrency(val) {
  const n = Number(val);
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n >= 1_000_000_000) return `$${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `$${(n / 1_000_000).toFixed(1)}M`;
  return `$${Math.round(n).toLocaleString()}`;
}

export default function InvestigativeDossierModal({
  isOpen,
  onClose,
  jurisdiction,
  networkKey,
  fallbackName = '',
  allowCustomPrompt = false,
  customPromptEntity = '',
  customPromptIsHuman = true,
}) {
  const dialogRef = useRef(null);
  const titleId = useId();
  const baseSectionId = useId();

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [dossier, setDossier] = useState(null);
  const [copiedKind, setCopiedKind] = useState(null); // 'memo' | 'link' | null

  // Optional custom AI focus directive drawer (for tailored follow-up memo)
  const [showCustomBox, setShowCustomBox] = useState(false);
  const [customDirective, setCustomDirective] = useState('');
  const [customLoading, setCustomLoading] = useState(false);
  const [customMarkdown, setCustomMarkdown] = useState(null);

  const jurSlug = String(jurisdiction || 'ct').trim().toLowerCase();
  const keySlug = String(networkKey || fallbackName || '').trim();

  // Open / close native <dialog> via showModal()
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (isOpen) {
      if (!dialog.open) {
        try {
          dialog.showModal();
        } catch {
          dialog.setAttribute('open', '');
        }
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [isOpen]);

  // Progressive-enhancement light-dismiss fallback for browsers without native `closedby="any"`
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || typeof HTMLDialogElement === 'undefined') return undefined;
    if ('closedBy' in HTMLDialogElement.prototype) return undefined;

    let pressedOutside = false;
    const isOutside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const onPointerDown = (e) => {
      pressedOutside = e.target === dialog && isOutside(e);
    };
    const onPointerUp = (e) => {
      if (pressedOutside && e.target === dialog && isOutside(e)) {
        dialog.close();
      }
      pressedOutside = false;
    };
    dialog.addEventListener('pointerdown', onPointerDown);
    dialog.addEventListener('pointerup', onPointerUp);
    return () => {
      dialog.removeEventListener('pointerdown', onPointerDown);
      dialog.removeEventListener('pointerup', onPointerUp);
    };
  }, []);

  // Fetch dossier whenever opened or target changes
  useEffect(() => {
    if (!isOpen || !keySlug) return undefined;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setCustomMarkdown(null);
    setShowCustomBox(false);

    fetch(`/api/dossier/${encodeURIComponent(jurSlug)}/${encodeURIComponent(keySlug)}`, {
      signal: controller.signal,
    })
      .then(async (res) => {
        if (!res.ok) {
          const errBody = await res.json().catch(() => ({}));
          throw new Error(errBody.detail || `Unable to load dossier (${res.status})`);
        }
        return res.json();
      })
      .then((payload) => {
        if (!controller.signal.aborted) {
          setDossier(payload);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err.message || 'Failed to load investigative dossier.');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [isOpen, jurSlug, keySlug]);

  const activeMarkdown = customMarkdown || dossier?.markdown || '';
  const sections = useMemo(() => splitDossierSections(activeMarkdown), [activeMarkdown]);

  const apiExportBase = useMemo(() => {
    const resolvedKey = dossier?.network_key || keySlug;
    const resolvedJur = dossier?.jurisdiction || jurSlug;
    return `/api/dossier/${encodeURIComponent(resolvedJur)}/${encodeURIComponent(resolvedKey)}`;
  }, [dossier, jurSlug, keySlug]);

  const shareUrl = useMemo(() => {
    if (dossier?.share_url) return dossier.share_url;
    if (typeof window === 'undefined') return '';
    const u = new URL(window.location.href);
    u.searchParams.set('network', keySlug);
    u.searchParams.set('dossier', '1');
    return u.toString();
  }, [dossier, keySlug]);

  const triggerCopied = (kind) => {
    setCopiedKind(kind);
    window.setTimeout(() => {
      setCopiedKind((prev) => (prev === kind ? null : prev));
    }, 2200);
  };

  const handleCopyMemo = async () => {
    const text = customMarkdown
      ? `# Investigative Dossier: ${dossier?.title || fallbackName}\n\n${customMarkdown}`
      : (dossier?.export_markdown || activeMarkdown);
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      triggerCopied('memo');
    } catch {
      // Fallback textarea copy
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      triggerCopied('memo');
    }
  };

  const handleCopyLink = async () => {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      triggerCopied('link');
    } catch {
      const ta = document.createElement('textarea');
      ta.value = shareUrl;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      triggerCopied('link');
    }
  };

  const handlePrintPdf = () => {
    window.open(`${apiExportBase}?format=html&print=1`, '_blank', 'noopener,noreferrer');
  };

  const handleDownloadMarkdown = () => {
    if (customMarkdown) {
      const blob = new Blob([`# Investigative Dossier: ${dossier?.title || fallbackName}\n\n${customMarkdown}`], {
        type: 'text/markdown;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${dossier?.filename_slug || 'investigative-dossier'}-custom.md`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      return;
    }
    window.location.assign(`${apiExportBase}?format=md`);
  };

  const handleDownloadWord = () => {
    window.location.assign(`${apiExportBase}?format=doc`);
  };

  const handleRunCustomFocus = async (e) => {
    e.preventDefault();
    const entityTarget = customPromptEntity || dossier?.primary_human || dossier?.title || fallbackName;
    if (!entityTarget) return;
    setCustomLoading(true);
    try {
      const res = await fetch('/api/ai-report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entity: entityTarget,
          entity_type: customPromptIsHuman ? 'owner' : 'business',
          force: true,
          length: 'comprehensive',
          directive: customDirective,
        }),
      });
      const data = await res.json();
      if (!res.ok || data.error) throw new Error(data.detail || data.error || 'Failed to generate custom analysis.');
      setCustomMarkdown(data.content || data.report || '');
      setShowCustomBox(false);
    } catch (err) {
      setError(err.message || 'Custom analysis failed.');
    } finally {
      setCustomLoading(false);
    }
  };

  const metrics = dossier?.metrics || {};
  const headline = dossier?.title || fallbackName || 'Investigative Dossier';
  const subtitle = dossier?.subtitle || `${String(jurisdiction || '').toUpperCase()} Ownership Dossier`;

  return (
    <dialog
      ref={dialogRef}
      closedby="any"
      aria-labelledby={titleId}
      onClose={onClose}
      className="dossier-dialog m-auto w-[calc(100%-1rem)] sm:w-[calc(100%-2.5rem)] max-w-6xl max-h-[92dvh] rounded-2xl border border-slate-200 bg-slate-50 p-0 text-slate-900 shadow-2xl backdrop:bg-slate-950/60 backdrop:backdrop-blur-xs overflow-hidden"
    >
      {/* Top Header & Export Toolbar */}
      <header className="shrink-0 border-b border-slate-200 bg-white px-4 py-3.5 sm:px-6 sm:py-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5 mb-1">
              <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[10.5px] font-black uppercase tracking-wider text-amber-900">
                <FileText size={11} aria-hidden="true" className="text-amber-600 shrink-0" />
                <span>Investigative Dossier</span>
              </span>
              {dossier?.has_grounded_briefing && !customMarkdown && (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[10.5px] font-extrabold uppercase tracking-wider text-emerald-800">
                  <Newspaper size={11} aria-hidden="true" className="text-emerald-600 shrink-0" />
                  <span>Cited External Briefing + Public Records</span>
                </span>
              )}
              {dossier?.owner_typology_label && (
                <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[10.5px] font-bold text-indigo-800">
                  {dossier.owner_typology_label}
                </span>
              )}
              {dossier?.official_website && (
                <a
                  href={dossier.official_website}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 px-2.5 py-0.5 text-[10.5px] font-bold text-blue-700 transition-colors"
                >
                  <Globe size={10} aria-hidden="true" />
                  <span>Official Site</span>
                  <ExternalLink size={9} aria-hidden="true" />
                </a>
              )}
            </div>

            <h1 id={titleId} className="text-lg sm:text-2xl font-black tracking-tight text-slate-950 leading-snug truncate">
              {headline}
            </h1>
            <p className="text-xs sm:text-[13px] font-semibold text-slate-500 truncate">
              {subtitle}
              {dossier?.compiled_date ? ` · Compiled ${dossier.compiled_date}` : ''}
            </p>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close investigative dossier"
            className="shrink-0 rounded-xl border border-slate-200 bg-white p-2 min-h-[38px] min-w-[38px] inline-flex items-center justify-center text-slate-500 hover:bg-slate-100 hover:text-slate-900 transition-colors cursor-pointer"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        {/* Action / Export Bar */}
        {!loading && !error && dossier && (
          <div className="mt-3 pt-2.5 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={handlePrintPdf}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white px-3 py-1.5 min-h-[32px] text-xs font-extrabold shadow-2xs transition-colors cursor-pointer"
              >
                <Printer size={13} aria-hidden="true" className="text-amber-400 shrink-0" />
                <span>Print / Save PDF</span>
              </button>

              <button
                type="button"
                onClick={handleDownloadWord}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-800 px-2.5 py-1.5 min-h-[32px] text-xs font-bold transition-colors cursor-pointer"
              >
                <FileSpreadsheet size={13} aria-hidden="true" className="text-blue-600 shrink-0" />
                <span>Word (.doc)</span>
              </button>

              <button
                type="button"
                onClick={handleDownloadMarkdown}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-800 px-2.5 py-1.5 min-h-[32px] text-xs font-bold transition-colors cursor-pointer"
              >
                <Download size={13} aria-hidden="true" className="text-slate-600 shrink-0" />
                <span>Markdown (.md)</span>
              </button>

              <button
                type="button"
                onClick={handleCopyMemo}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-800 px-2.5 py-1.5 min-h-[32px] text-xs font-bold transition-colors cursor-pointer"
              >
                {copiedKind === 'memo' ? (
                  <>
                    <Check size={13} aria-hidden="true" className="text-emerald-600 shrink-0" />
                    <span className="text-emerald-700">Copied Memo</span>
                  </>
                ) : (
                  <>
                    <Copy size={13} aria-hidden="true" className="text-slate-500 shrink-0" />
                    <span>Copy Text</span>
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={handleCopyLink}
                className="inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50/80 hover:bg-blue-100 text-blue-800 px-2.5 py-1.5 min-h-[32px] text-xs font-extrabold transition-colors cursor-pointer"
              >
                {copiedKind === 'link' ? (
                  <>
                    <Check size={13} aria-hidden="true" className="text-emerald-600 shrink-0" />
                    <span className="text-emerald-800">Link Copied!</span>
                  </>
                ) : (
                  <>
                    <Link2 size={13} aria-hidden="true" className="text-blue-600 shrink-0" />
                    <span>Copy Share Link</span>
                  </>
                )}
              </button>
            </div>

            {allowCustomPrompt && (
              <div className="flex items-center gap-1.5">
                {customMarkdown && (
                  <button
                    type="button"
                    onClick={() => setCustomMarkdown(null)}
                    className="rounded-lg border border-slate-200 bg-white hover:bg-slate-100 px-2.5 py-1.5 min-h-[32px] text-xs font-bold text-slate-700 cursor-pointer"
                  >
                    Back to Standard Dossier
                  </button>
                )}
                <button
                  type="button"
                  aria-expanded={showCustomBox}
                  onClick={() => setShowCustomBox((v) => !v)}
                  className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 hover:bg-amber-100 text-amber-900 px-2.5 py-1.5 min-h-[32px] text-xs font-bold transition-colors cursor-pointer"
                >
                  <Sparkles size={12} aria-hidden="true" className="text-amber-600 shrink-0" />
                  <span>Custom Focus</span>
                </button>
              </div>
            )}
          </div>
        )}

        {/* Live polite announcement for clipboard copy */}
        <div aria-live="polite" className="sr-only">
          {copiedKind === 'memo' ? 'Dossier text copied to clipboard.' : copiedKind === 'link' ? 'Direct dossier share link copied to clipboard.' : ''}
        </div>
      </header>

      {/* Scrollable Dossier Body */}
      <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-5 space-y-4">
        {showCustomBox && allowCustomPrompt && (
          <form onSubmit={handleRunCustomFocus} className="rounded-xl border border-amber-200 bg-amber-50/70 p-4 space-y-2.5">
            <label htmlFor={`${baseSectionId}-directive`} className="block text-xs font-extrabold uppercase tracking-wider text-amber-950">
              Custom Litigation / Research Focus Directive
            </label>
            <p id={`${baseSectionId}-directive-hint`} className="text-xs text-amber-900/80">
              Ask for a tailored memo emphasis (e.g., &ldquo;Focus on eviction volume, habitability violations, and corporate parent control&rdquo;).
            </p>
            <div className="flex flex-col sm:flex-row gap-2">
              <input
                id={`${baseSectionId}-directive`}
                type="text"
                aria-describedby={`${baseSectionId}-directive-hint`}
                value={customDirective}
                onChange={(e) => setCustomDirective(e.target.value)}
                placeholder="Enter custom research focus..."
                className="flex-1 rounded-lg border border-amber-300 bg-white px-3 py-2 text-sm text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-600"
              />
              <button
                type="submit"
                disabled={customLoading}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-amber-300 px-4 py-2 min-h-[38px] text-xs font-black cursor-pointer shrink-0"
              >
                {customLoading ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Sparkles size={14} aria-hidden="true" />}
                <span>{customLoading ? 'Synthesizing...' : 'Run Custom Analysis'}</span>
              </button>
            </div>
          </form>
        )}

        {loading ? (
          <div className="flex flex-col items-center justify-center py-20 gap-3 text-slate-500">
            <Loader2 size={32} className="animate-spin text-blue-600" aria-hidden="true" />
            <p className="text-sm font-bold text-slate-700">Assembling source-backed investigative dossier…</p>
          </div>
        ) : error ? (
          <div role="alert" className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-center max-w-lg mx-auto my-8">
            <ShieldAlert size={28} className="mx-auto text-rose-600 mb-2" aria-hidden="true" />
            <h2 className="text-base font-black text-rose-950">Could Not Load Dossier</h2>
            <p className="mt-1 text-xs text-rose-800 leading-relaxed">{error}</p>
          </div>
        ) : dossier ? (
          <>
            {/* Portfolio Metrics Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
              <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
                <div className="text-[10px] font-black uppercase tracking-wider text-slate-400">Properties</div>
                <div className="mt-0.5 text-base sm:text-lg font-black text-slate-950 tabular-nums">{fmtNum(metrics.properties)}</div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
                <div className="text-[10px] font-black uppercase tracking-wider text-slate-400">Residential Units</div>
                <div className="mt-0.5 text-base sm:text-lg font-black text-slate-950 tabular-nums">
                  {metrics.units ? fmtNum(metrics.units) : '—'}
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
                <div className="text-[10px] font-black uppercase tracking-wider text-slate-400">Linked Entities</div>
                <div className="mt-0.5 text-base sm:text-lg font-black text-slate-950 tabular-nums">{fmtNum(metrics.entities)}</div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
                <div className="text-[10px] font-black uppercase tracking-wider text-slate-400">Eviction Records</div>
                <div className={`mt-0.5 text-base sm:text-lg font-black tabular-nums ${metrics.evictions > 0 ? 'text-rose-700' : 'text-slate-500'}`}>
                  {metrics.evictions > 0 ? fmtNum(metrics.evictions) : '0 / N/A'}
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
                <div className="text-[10px] font-black uppercase tracking-wider text-slate-400">Open Code Cases</div>
                <div className={`mt-0.5 text-base sm:text-lg font-black tabular-nums ${metrics.code_open > 0 ? 'text-rose-700' : 'text-slate-700'}`}>
                  {metrics.code_total > 0 || metrics.code_open > 0 ? fmtNum(metrics.code_open) : '0 / N/A'}
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 shadow-2xs">
                <div className="text-[10px] font-black uppercase tracking-wider text-slate-400">Assessed Value</div>
                <div className="mt-0.5 text-base sm:text-lg font-black text-slate-950 tabular-nums">
                  {fmtCurrency(metrics.assessed_value)}
                </div>
              </div>
            </div>

            {/* Section Cards + Right-Rail Dossier Outline */}
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_225px]">
              <div className="space-y-4 min-w-0">
                {sections.map((sec, idx) => {
                  const meta = getSectionMeta(sec.title);
                  const Icon = meta.icon;
                  const cleanHeading = cleanTitle(sec.title);
                  const isExec = idx === 0 && /executive summary/i.test(sec.title);
                  const parsedExec = isExec ? extractLeadFacts(sec.body) : null;
                  const secDomId = `${baseSectionId}-sec-${idx}`;

                  return (
                    <article
                      key={`${sec.title}-${idx}`}
                      id={secDomId}
                      className="scroll-mt-4 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs"
                    >
                      <div className="flex items-center gap-3 border-b border-slate-100 px-4 py-3.5 sm:px-6">
                        <div className={`rounded-xl border p-2 shrink-0 ${TONE_CLASSES[meta.tone] || TONE_CLASSES.slate}`}>
                          <Icon size={16} aria-hidden="true" />
                        </div>
                        <div className="min-w-0">
                          <div className="text-[10px] font-black uppercase tracking-[0.15em] text-slate-400">
                            {meta.kicker}
                          </div>
                          <h2 className="text-base sm:text-lg font-black tracking-tight text-slate-950 leading-snug">
                            {cleanHeading}
                          </h2>
                        </div>
                      </div>

                      <div className="px-4 py-4 sm:px-6 sm:py-5">
                        {parsedExec?.facts?.length > 0 && (
                          <dl className="mb-4 grid gap-2.5 sm:grid-cols-2">
                            {parsedExec.facts.map((f) => (
                              <div key={f.label} className="rounded-xl border border-slate-200/80 bg-slate-50/80 px-3.5 py-2.5">
                                <dt className="text-[10px] font-black uppercase tracking-wider text-slate-400">{f.label}</dt>
                                <dd className="mt-0.5 text-xs sm:text-[13px] font-bold text-slate-900 break-words">{f.value}</dd>
                              </div>
                            ))}
                          </dl>
                        )}
                        <div className="dossier-markdown min-w-0">
                          <ReactMarkdown remarkPlugins={[remarkGfm]} components={dossierMarkdownComponents}>
                            {parsedExec ? parsedExec.body : sec.body}
                          </ReactMarkdown>
                        </div>
                      </div>
                    </article>
                  );
                })}

                <footer className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500">
                  <div className="flex items-center gap-2">
                    <Info size={14} className="shrink-0 text-amber-600" aria-hidden="true" />
                    <span>
                      Source-disciplined briefing. Always confirm current deed &amp; corporate filings on official government registries before court submission.
                    </span>
                  </div>
                  <Database size={14} className="shrink-0 text-slate-400" aria-hidden="true" />
                </footer>
              </div>

              {sections.length > 1 && (
                <aside className="hidden xl:block">
                  <div className="sticky top-0 rounded-2xl border border-slate-200 bg-white p-3.5 shadow-2xs">
                    <div className="mb-2.5 flex items-center gap-1.5 text-[10.5px] font-black uppercase tracking-[0.14em] text-slate-400">
                      <FileText size={13} aria-hidden="true" />
                      <span>Dossier Outline</span>
                    </div>
                    <nav aria-label="Dossier sections" className="space-y-1">
                      {sections.map((sec, idx) => {
                        const meta = getSectionMeta(sec.title);
                        const Icon = meta.icon;
                        return (
                          <a
                            key={`${sec.title}-outline-${idx}`}
                            href={`#${baseSectionId}-sec-${idx}`}
                            onClick={(e) => {
                              e.preventDefault();
                              document.getElementById(`${baseSectionId}-sec-${idx}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                            }}
                            className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-bold leading-snug text-slate-600 hover:bg-slate-50 hover:text-blue-700 transition-colors"
                          >
                            <Icon size={13} aria-hidden="true" className="shrink-0 text-slate-400" />
                            <span className="line-clamp-2">{cleanTitle(sec.title)}</span>
                          </a>
                        );
                      })}
                    </nav>
                  </div>
                </aside>
              )}
            </div>
          </>
        ) : null}
      </div>
    </dialog>
  );
}
