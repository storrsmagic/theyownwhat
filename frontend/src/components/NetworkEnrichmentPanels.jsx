import React from 'react';
import { ExternalLink, GitMerge, History, ShieldAlert, ChevronDown } from 'lucide-react';
import { HABITABILITY_CATEGORY_META } from '../utils/enrichmentBadges';
import { formatDisplayName } from '../utils/formatName';

const SEVERITY_BADGE = {
  emergency_life_safety: 'bg-red-100 text-red-900 border-red-300',
  major_habitability: 'bg-amber-100 text-amber-900 border-amber-300',
  minor_or_admin: 'bg-slate-100 text-slate-700 border-slate-200',
};

const SEVERITY_LABEL = {
  emergency_life_safety: 'Emergency / Life Safety',
  major_habitability: 'Major Habitability',
  minor_or_admin: 'Admin / Minor',
};

export default function NetworkEnrichmentPanels({
  habitabilityBreakdown = [],
  phoenixPredecessors = [],
  webMergeLeads = [],
  onSelectNetworkKey = null,
}) {
  const hasHab = Array.isArray(habitabilityBreakdown) && habitabilityBreakdown.length > 0;
  const hasPhoenix = Array.isArray(phoenixPredecessors) && phoenixPredecessors.length > 0;
  const hasLeads = Array.isArray(webMergeLeads) && webMergeLeads.length > 0;

  if (!hasHab && !hasPhoenix && !hasLeads) return null;

  return (
    <div className="space-y-2.5 my-3">
      {hasHab && (
        <details className="group bg-white border border-slate-200 rounded-xl shadow-2xs overflow-hidden" open>
          <summary className="flex items-center justify-between gap-2 px-3.5 py-2.5 cursor-pointer select-none hover:bg-slate-50 transition-colors list-none">
            <div className="flex items-center gap-2 min-w-0">
              <div className="p-1.5 rounded-lg bg-rose-50 text-rose-600 shrink-0">
                <ShieldAlert size={14} aria-hidden="true" />
              </div>
              <span className="text-xs font-bold text-slate-700 uppercase tracking-wider">
                Habitability Risk Breakdown
              </span>
              <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200">
                {habitabilityBreakdown.reduce((s, r) => s + Number(r.count || 0), 0).toLocaleString()} tagged records
              </span>
            </div>
            <ChevronDown size={15} className="text-slate-400 transition-transform group-open:rotate-180 shrink-0" aria-hidden="true" />
          </summary>
          <div className="px-3.5 pb-3 pt-1 border-t border-slate-100 flex flex-wrap gap-1.5">
            {habitabilityBreakdown.map((item, idx) => {
              const meta = HABITABILITY_CATEGORY_META[item.primary_category] || {
                label: item.primary_category || 'Other',
                tone: 'bg-slate-100 text-slate-700 border-slate-200',
              };
              const sevTone = SEVERITY_BADGE[item.severity_tier] || SEVERITY_BADGE.minor_or_admin;
              const sevLabel = SEVERITY_LABEL[item.severity_tier] || 'Tagged';
              return (
                <div
                  key={`${item.primary_category}-${item.severity_tier}-${idx}`}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-bold ${meta.tone}`}
                  title={sevLabel}
                >
                  <span>{meta.label}</span>
                  <span className={`rounded px-1.5 py-0.5 text-[9px] font-black uppercase border ${sevTone}`}>
                    {sevLabel}
                  </span>
                  <span className="font-black tabular-nums">{Number(item.count || 0).toLocaleString()}</span>
                </div>
              );
            })}
          </div>
        </details>
      )}

      {hasPhoenix && (
        <details className="group bg-white border border-amber-200/80 rounded-xl shadow-2xs overflow-hidden">
          <summary className="flex items-center justify-between gap-2 px-3.5 py-2.5 cursor-pointer select-none hover:bg-amber-50/40 transition-colors list-none">
            <div className="flex items-center gap-2 min-w-0">
              <div className="p-1.5 rounded-lg bg-amber-50 text-amber-700 shrink-0">
                <History size={14} aria-hidden="true" />
              </div>
              <span className="text-xs font-bold text-slate-800 uppercase tracking-wider">
                Dissolved Predecessor LLCs (Phoenix Lineage)
              </span>
              <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-200">
                {phoenixPredecessors.length} {phoenixPredecessors.length === 1 ? 'link' : 'links'}
              </span>
            </div>
            <ChevronDown size={15} className="text-slate-400 transition-transform group-open:rotate-180 shrink-0" aria-hidden="true" />
          </summary>
          <div className="px-3.5 pb-3 pt-2 border-t border-amber-100 space-y-1.5">
            <p className="text-[11px] text-slate-500">
              Dissolved entities that share the exact same non-registered-agent headquarters address and human officer as an active entity in this network.
            </p>
            <div className="divide-y divide-slate-100 border border-slate-100 rounded-lg overflow-hidden">
              {phoenixPredecessors.map((px, i) => (
                <div key={`${px.dissolved_company_num}-${px.active_company_num}-${i}`} className="px-3 py-2 text-xs bg-white flex flex-col sm:flex-row sm:items-center justify-between gap-1.5">
                  <div className="min-w-0">
                    <span className="font-bold text-rose-800">{formatDisplayName(px.dissolved_company_name || px.dissolved_company_num)}</span>
                    {px.dissolution_date && (
                      <span className="ml-1.5 text-[10px] font-semibold text-slate-400">(dissolved {px.dissolution_date})</span>
                    )}
                    <span className="mx-1.5 text-slate-400 font-bold">&rarr;</span>
                    <span className="font-bold text-emerald-800">{formatDisplayName(px.active_company_name || px.active_company_num)}</span>
                    {px.active_inc_date && (
                      <span className="ml-1.5 text-[10px] font-semibold text-slate-400">(formed {px.active_inc_date})</span>
                    )}
                  </div>
                  <div className="text-[10.5px] text-slate-500 shrink-0">
                    Shared officer: <strong className="text-slate-700">{formatDisplayName(px.shared_officer_norm)}</strong>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </details>
      )}

      {hasLeads && (
        <details className="group bg-white border border-indigo-200/80 rounded-xl shadow-2xs overflow-hidden">
          <summary className="flex items-center justify-between gap-2 px-3.5 py-2.5 cursor-pointer select-none hover:bg-indigo-50/40 transition-colors list-none">
            <div className="flex items-center gap-2 min-w-0">
              <div className="p-1.5 rounded-lg bg-indigo-50 text-indigo-700 shrink-0">
                <GitMerge size={14} aria-hidden="true" />
              </div>
              <span className="text-xs font-bold text-slate-800 uppercase tracking-wider">
                Publicly Cited Unlinked Properties &amp; Affiliates (Pending Review)
              </span>
              <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-900 border border-indigo-200">
                {webMergeLeads.length} {webMergeLeads.length === 1 ? 'lead' : 'leads'}
              </span>
            </div>
            <ChevronDown size={15} className="text-slate-400 transition-transform group-open:rotate-180 shrink-0" aria-hidden="true" />
          </summary>
          <div className="px-3.5 pb-3 pt-2 border-t border-indigo-100 space-y-1.5">
            <p className="text-[11px] text-slate-500">
              Properties or affiliate LLCs publicly listed under this operator&apos;s brand that currently reside in a separate ownership network in municipal rolls.
            </p>
            <div className="divide-y divide-slate-100 border border-slate-100 rounded-lg overflow-hidden">
              {webMergeLeads.map((ld, i) => (
                <div key={ld.id || i} className="px-3 py-2 text-xs bg-white flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={`text-[9px] font-black uppercase px-1.5 py-0.5 rounded border ${
                        ld.match_kind === 'cited_affiliate_llc'
                          ? 'bg-purple-50 text-purple-800 border-purple-200'
                          : 'bg-blue-50 text-blue-800 border-blue-200'
                      }`}>
                        {ld.match_kind === 'cited_affiliate_llc' ? 'Affiliate LLC' : 'Cited Property'}
                      </span>
                      <strong className="text-slate-900 truncate">
                        {ld.matched_entity || ld.matched_address || ld.matched_bbl}
                      </strong>
                      {ld.target_display_name && (
                        <span className="text-[11px] text-slate-500">
                          in separate network{' '}
                          {onSelectNetworkKey && ld.target_network_key ? (
                            <button
                              type="button"
                              onClick={() => onSelectNetworkKey(ld.target_network_key)}
                              className="font-bold text-indigo-700 hover:underline cursor-pointer"
                            >
                              {formatDisplayName(ld.target_display_name)}
                            </button>
                          ) : (
                            <strong className="text-slate-700">{formatDisplayName(ld.target_display_name)}</strong>
                          )}
                        </span>
                      )}
                    </div>
                    {ld.evidence_snippet && (
                      <p className="text-[11px] text-slate-500 mt-0.5 line-clamp-2">{ld.evidence_snippet}</p>
                    )}
                  </div>
                  {ld.evidence_url && (
                    <a
                      href={ld.evidence_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[10.5px] font-bold text-indigo-700 hover:text-indigo-900 underline shrink-0"
                    >
                      <span>Source</span>
                      <ExternalLink size={10} aria-hidden="true" />
                    </a>
                  )}
                </div>
              ))}
            </div>
          </div>
        </details>
      )}
    </div>
  );
}
