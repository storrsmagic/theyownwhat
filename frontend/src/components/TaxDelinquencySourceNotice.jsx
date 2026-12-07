import React from 'react';
import { ChevronDown, Receipt } from 'lucide-react';

const fmtCount = (n) => (n != null ? Number(n).toLocaleString() : '—');
const fmtDollars = (n) =>
  n && Number(n) > 0
    ? `$${Number(n).toLocaleString(undefined, { maximumFractionDigits: 0 })}`
    : null;
const fmtShortDate = (value) => {
  if (!value) return null;
  const parsed = new Date(value.length === 10 ? `${value}T00:00:00` : value);
  if (Number.isNaN(parsed.getTime())) return String(value).slice(0, 10);
  return parsed.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
};

/**
 * Non-intrusive, visible inline notice announcing newly integrated official
 * municipal tax-delinquency / business-tax records for a jurisdiction, and
 * explicitly stating that tax delinquency is displayed for business-owned
 * parcels only (individual-owned parcels are excluded).
 */
export default function TaxDelinquencySourceNotice({ taxData, jurisdictionName, className = '' }) {
  if (!taxData?.source_available) return null;

  const sourceLabel = taxData.source_name || `${jurisdictionName || 'Municipal'} Tax Delinquency Records`;
  const parcelCount = fmtCount(taxData.business_parcels_delinquent);
  const asOfLabel = fmtShortDate(taxData.as_of);
  const totalAmount = fmtDollars(taxData.total_delinquent_amount);

  return (
    <details
      className={`group rounded-lg border border-sky-200/80 bg-sky-50/70 px-3 py-1.5 text-[11px] font-medium text-sky-950 ${className}`}
    >
      <summary className="flex items-center justify-between gap-2 cursor-pointer list-none select-none [&::-webkit-details-marker]:hidden">
        <span className="flex items-center gap-1.5 min-w-0">
          <Receipt size={13} className="shrink-0 text-sky-700" aria-hidden="true" />
          <span className="truncate">
            <strong className="font-bold text-sky-950">Tax Liens (business-owned only)</strong>
            <span className="text-sky-900/90">
              {' '}· {sourceLabel} · {parcelCount} parcel{Number(taxData.business_parcels_delinquent) === 1 ? '' : 's'}
            </span>
          </span>
        </span>
        <span className="inline-flex items-center gap-0.5 shrink-0 text-[10px] font-bold text-sky-800">
          <span>Details</span>
          <ChevronDown
            size={12}
            aria-hidden="true"
            className="motion-safe:transition-transform duration-150 group-open:rotate-180"
          />
        </span>
      </summary>
      <p className="mt-1.5 pl-5 leading-relaxed text-sky-950/90">
        Official tax-bill delinquency / lien records from <strong className="font-semibold">{sourceLabel}</strong>
        {asOfLabel ? ` (snapshot as of ${asOfLabel})` : ''}
        {totalAmount ? `, totaling ${totalAmount} in reported balances/liens across ${parcelCount} business-owned parcels` : ''}.
        {' '}To protect homeowner privacy, tax delinquency flags and balances are displayed <strong className="font-semibold">only for business-owned parcels</strong> (LLCs, corporations, partnerships, and commercial real-estate entities) — individual-owned parcels, personal/family living trusts, and decedent estates are strictly excluded. Always verify current payoff status directly with the municipal tax collector.
      </p>
    </details>
  );
}
