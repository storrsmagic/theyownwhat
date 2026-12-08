import React, { useEffect, useId, useRef } from 'react';
import { Sparkles, Database, GitMerge, RefreshCw, ArrowRight } from 'lucide-react';
import { syncInterestTooltips } from '../utils/interestTooltips';

function formatShortDate(iso) {
  if (!iso) return null;
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return null;
  return dt.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

function formatFullDate(iso) {
  if (!iso) return null;
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return null;
  return dt.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

export default function MajorUpgradeButton({
  onShowUpgrade,
  onShowFreshness,
  lastUpdated = null,
  jurisdictionCount = 20,
  variant = 'header', // 'header' | 'mobile-header' | 'hero'
  className = '',
}) {
  const rawId = useId();
  const tooltipId = `major-upgrade-hint-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const wrapperRef = useRef(null);
  const popoverRef = useRef(null);

  useEffect(() => {
    if (wrapperRef.current) {
      syncInterestTooltips(wrapperRef.current);
    }
  }, [tooltipId]);

  const hidePopover = () => {
    const pop = popoverRef.current;
    if (pop && typeof pop.hidePopover === 'function') {
      try {
        pop.hidePopover();
      } catch {
        // Ignore if not currently open
      }
    }
  };

  const handleClick = () => {
    hidePopover();
    if (onShowUpgrade) {
      onShowUpgrade();
    }
  };

  const handleFreshnessClick = (e) => {
    e.stopPropagation();
    hidePopover();
    if (onShowFreshness) {
      onShowFreshness();
    }
  };

  const shortDate = formatShortDate(lastUpdated);
  const fullDate = formatFullDate(lastUpdated);

  const buttonClasses =
    variant === 'hero'
      ? 'inline-flex items-center gap-1.5 px-3.5 py-1 rounded-full bg-blue-50 hover:bg-blue-100 text-blue-700 border border-blue-200 text-xs font-bold tracking-wide transition-all cursor-pointer whitespace-nowrap'
      : variant === 'mobile-header'
        ? 'md:hidden inline-flex items-center gap-1 min-h-[32px] px-2 py-1 text-[11px] font-semibold text-slate-700 bg-slate-100/90 hover:bg-blue-50 hover:text-blue-700 rounded-lg shrink-0 whitespace-nowrap cursor-pointer transition-colors'
        : 'inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold rounded-lg transition-colors text-slate-600 hover:text-blue-700 hover:bg-blue-50/70 shrink-0 whitespace-nowrap cursor-pointer';

  return (
    <div ref={wrapperRef} className={`upgrade-interest-scope inline-flex items-center shrink-0 ${className}`}>
      <button
        type="button"
        {...{ interestfor: tooltipId }}
        onClick={handleClick}
        aria-label={shortDate ? `What's New — data updated ${shortDate}` : "What's New"}
        className={buttonClasses}
      >
        <Sparkles className="w-3.5 h-3.5 text-blue-600 shrink-0" aria-hidden="true" />
        {variant === 'hero' ? (
          <>
            <span>What&apos;s New</span>
            <span className="rounded-full bg-blue-100 px-1.5 py-0.2 text-[10px] font-extrabold tracking-wider text-blue-800">
              1 &rarr; {jurisdictionCount}
            </span>
          </>
        ) : variant === 'mobile-header' ? (
          <>
            <span>
              <span className="hidden min-[430px]:inline">What&apos;s </span>New
            </span>
            {shortDate && (
              <span className="hidden min-[520px]:inline-flex items-center gap-1 text-[10px] font-semibold text-slate-500 border-l border-slate-200 pl-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
                {shortDate}
              </span>
            )}
          </>
        ) : (
          <>
            <span>What&apos;s New</span>
            {shortDate && (
              <span className="hidden lg:inline-flex items-center gap-1 text-[11px] font-medium text-slate-400 border-l border-slate-200 pl-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
                <span>{shortDate}</span>
              </span>
            )}
          </>
        )}
      </button>

      <div
        ref={popoverRef}
        id={tooltipId}
        {...{ popover: 'hint' }}
        onClick={handleClick}
        className="upgrade-prominent-tooltip"
      >
        <div className="upgrade-tooltip-card rounded-2xl border border-slate-800/15 bg-white text-left text-slate-900 shadow-[0_24px_60px_-12px_rgba(15,23,42,0.38)] ring-1 ring-blue-500/25 overflow-hidden cursor-pointer">
          {/* Unified Banner: What's New + Live Nightly Refresh Date */}
          <div className="bg-gradient-to-r from-slate-900 via-blue-950 to-indigo-950 px-4 py-3 text-white border-b border-slate-800">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 rounded-md bg-blue-500/30 border border-blue-400/50 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-blue-100">
                  <Sparkles className="h-3 w-3 text-amber-300" aria-hidden="true" />
                  What&apos;s New
                </span>
                <span className="text-[11px] font-semibold text-blue-200/90">
                  2026 Platform Overhaul &middot; Synced Nightly
                </span>
              </div>
              {fullDate && (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2 py-0.5 text-[10.5px] font-bold text-emerald-200">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                  Updated {fullDate}
                </span>
              )}
            </div>
            <p className="mt-1.5 text-xs sm:text-sm font-extrabold leading-snug text-white">
              Coverage expanded from 1 state to {jurisdictionCount} U.S. jurisdictions with nightly public-record refreshes &amp; a rebuilt entity-untangling engine.
            </p>
            <div className="mt-2 inline-flex flex-wrap items-center gap-1.5 rounded-lg bg-amber-400/15 border border-amber-300/35 px-2.5 py-1 text-[11px] font-semibold text-amber-100">
              <span className="rounded bg-amber-400/25 px-1.5 py-0.5 text-[9.5px] font-black uppercase tracking-wider text-amber-200">
                New
              </span>
              <span>
                <strong>Landlord Rap Sheets</strong> live across <strong>11 cities &amp; metros</strong> — Hartford, NYC, Philadelphia, Boston, Chicago, Detroit, Baltimore, Minneapolis, Miami-Dade, Ohio metros, and Charlotte.
              </span>
            </div>
          </div>

          {/* 3-Pillar Structured Summary */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 p-3.5 bg-white">
            <div className="rounded-xl border border-slate-200/80 bg-slate-50/80 p-3">
              <div className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-wider text-slate-900">
                <Database className="h-3.5 w-3.5 text-indigo-600 shrink-0" aria-hidden="true" />
                <span>Coverage (1 &rarr; {jurisdictionCount})</span>
              </div>
              <p className="mt-1.5 text-[11px] text-slate-600 leading-relaxed">
                Unified explorers across statewide CT, FL, NY (incl. NYC), MA (incl. Boston), IL, CA, VA, NC, MN, OH, MT, WI, AR, CO, VT, and NJ alongside Philadelphia, D.C., Baltimore, and Detroit.
              </p>
            </div>

            <div className="rounded-xl border border-slate-200/80 bg-slate-50/80 p-3">
              <div className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-wider text-slate-900">
                <GitMerge className="h-3.5 w-3.5 text-emerald-600 shrink-0" aria-hidden="true" />
                <span>Rebuilt Untangling</span>
              </div>
              <p className="mt-1.5 text-[11px] text-slate-600 leading-relaxed">
                Joins 61-jurisdiction corporate, officer, DBA, and cross-state foreign-branch filings (from OpenCorporates, ODbL v1.0) &amp; state SOS portals while quarantining banks and registered agents.
              </p>
            </div>

            <div className="rounded-xl border border-slate-200/80 bg-slate-50/80 p-3">
              <div className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-wider text-slate-900">
                <RefreshCw className="h-3.5 w-3.5 text-blue-600 shrink-0" aria-hidden="true" />
                <span>Refreshed Nightly</span>
              </div>
              <p className="mt-1.5 text-[11px] text-slate-600 leading-relaxed">
                County CAMA rolls, rental registries, code violations, and eviction feeds sync on rolling nightly schedules—with every record tracing back to official public sources.
              </p>
            </div>
          </div>

          {/* Footer Cue */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/80 bg-slate-50 px-4 py-2 text-[11px]">
            {onShowFreshness ? (
              <button
                type="button"
                onClick={handleFreshnessClick}
                className="text-slate-600 hover:text-emerald-700 font-bold underline decoration-slate-300 underline-offset-2 cursor-pointer"
              >
                Inspect live Data Completeness &amp; refresh dates
              </button>
            ) : (
              <span className="text-slate-500 font-medium">
                Every jurisdiction states exact loaded sources &amp; remaining gaps.
              </span>
            )}
            <span className="inline-flex items-center gap-1 font-extrabold text-blue-600">
              <span>Full What&apos;s New &amp; methodology</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
