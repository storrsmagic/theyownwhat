import React, { useEffect, useId, useRef, useState } from 'react';
import { Info } from 'lucide-react';

/**
 * Non-intrusive accessible toggletip/tooltip for partial municipal or county
 * code-violation coverage in statewide / multi-county explorers.
 *
 * Uses native Popover API (`popover="hint"` with automatic fallback to `"auto"`
 * where `"hint"` is unsupported) + progressive Interest Invoker (`interestfor`)
 * and CSS Anchor Positioning (`position-area`) in `index.css`.
 */
export default function CodeCoverageTip({ scope, detail, className = '', iconSize = 11 }) {
  const tipId = useId();
  const popoverRef = useRef(null);
  const [isOpen, setIsOpen] = useState(false);

  useEffect(() => {
    const el = popoverRef.current;
    if (!el) return;

    // Safari and older browsers without `popover="hint"` coerce unknown values
    // to `"manual"`; downgrade to `"auto"` so light-dismiss works everywhere.
    if (el.popover && el.popover !== 'hint') {
      el.popover = 'auto';
    }

    const handleToggle = (event) => {
      setIsOpen(event.newState === 'open');
    };
    el.addEventListener('toggle', handleToggle);
    return () => el.removeEventListener('toggle', handleToggle);
  }, []);

  if (!scope && !detail) return null;

  const accessibleLabel = detail || `Code violations cover ${scope}`;

  return (
    <span className="inline-flex items-center shrink-0">
      <button
        type="button"
        onClick={(e) => e.stopPropagation()}
        popoverTarget={tipId}
        popoverTargetAction="toggle"
        {...{ interestfor: tipId }}
        aria-label={accessibleLabel}
        aria-expanded={isOpen}
        className={`relative z-[2] inline-flex items-center justify-center rounded-full p-0.5 text-current opacity-70 hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/70 transition-opacity cursor-help shrink-0 ${className}`}
      >
        <Info size={iconSize} aria-hidden="true" />
      </button>
      <div
        ref={popoverRef}
        id={tipId}
        popover="hint"
        role="tooltip"
        onClick={(e) => e.stopPropagation()}
        className="code-coverage-tip"
      >
        {scope && (
          <div className="font-bold text-white text-[11px] leading-snug mb-0.5">
            Partial coverage: {scope}
          </div>
        )}
        {detail && (
          <div className="text-[11px] font-normal leading-snug text-slate-200">
            {detail}
          </div>
        )}
      </div>
    </span>
  );
}
