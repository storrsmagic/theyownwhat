import React from 'react';
import { Info } from 'lucide-react';

export default function AlgorithmicEstimateBanner({ className = '' }) {
  return (
    <>
      <details
        className={`sm:hidden rounded-lg border border-amber-200/80 bg-amber-50/75 px-3 py-1.5 text-[11px] font-medium text-amber-900 ${className}`}
      >
        <summary className="flex items-center justify-between gap-2 cursor-pointer list-none select-none">
          <span className="flex items-center gap-1.5 min-w-0">
            <Info size={13} className="shrink-0 text-amber-600" aria-hidden="true" />
            <span className="font-bold">Algorithmic estimate — verify primary records</span>
          </span>
          <span className="shrink-0 text-[10px] font-bold text-amber-700 underline underline-offset-2">
            Details
          </span>
        </summary>
        <p className="mt-1.5 pl-5 leading-relaxed text-amber-900/90">
          Network groupings are automated research leads built from public filings; listed people may be corporate officers, managers, or co-filers rather than beneficial owners. Verify links, counts, and enforcement records against primary municipal, registry, and court sources before relying on them in legal filings or advocacy.
        </p>
      </details>

      <div
        className={`hidden sm:flex items-center gap-2 rounded-lg border border-amber-200/80 bg-amber-50/75 px-3 py-1.5 text-[11px] font-medium text-amber-900 ${className}`}
      >
        <Info size={13} className="shrink-0 text-amber-600" aria-hidden="true" />
        <span>
          <strong className="font-bold">Algorithmic estimate — verify primary records:</strong> Network groupings are automated research leads built from public filings; listed people may be corporate officers, managers, or co-filers rather than beneficial owners. Verify links, counts, and enforcement records against primary municipal, registry, and court sources before relying on them in legal filings or advocacy.
        </span>
      </div>
    </>
  );
}
