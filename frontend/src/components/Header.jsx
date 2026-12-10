import React, { useState, useEffect, useRef, useMemo } from 'react';
import {
    Home,
    Info,
    RefreshCw,
    LayoutDashboard,
    Database,
    MessageSquare,
    Heart,
    TrendingUp,
    ShieldAlert,
    Layers,
    ChevronDown,
    MapPin,
    Search,
    Check,
} from 'lucide-react';
import MajorUpgradeButton from './MajorUpgradeTooltip';
import { getDatasetPath } from '../seo/routes';

const ALL_HEADER_JURISDICTIONS = [
    { key: 'AR', label: 'Arkansas', short: 'AR', kind: 'Statewide', fullTitle: 'ARKANSAS' },
    { key: 'BALTIMORE', label: 'Baltimore', short: 'Balt', kind: 'City', fullTitle: 'BALTIMORE' },
    { key: 'CO', label: 'Colorado', short: 'CO', kind: 'Statewide', fullTitle: 'COLORADO' },
    { key: 'CT', label: 'Connecticut', short: 'CT', kind: 'Statewide', fullTitle: 'CONNECTICUT' },
    { key: 'DC', label: 'Washington, D.C.', short: 'D.C.', kind: 'District', fullTitle: 'D.C.' },
    { key: 'DETROIT', label: 'Detroit', short: 'Detroit', kind: 'City', fullTitle: 'DETROIT' },
    { key: 'FL', label: 'Florida', short: 'FL', kind: 'Statewide', fullTitle: 'FLORIDA' },
    { key: 'IL', label: 'Illinois', short: 'IL', kind: 'Chicagoland', fullTitle: 'ILLINOIS' },
    { key: 'MA', label: 'Massachusetts', short: 'MA', kind: 'Statewide', fullTitle: 'MASSACHUSETTS' },
    { key: 'MN', label: 'Minnesota', short: 'MN', kind: 'Twin Cities', fullTitle: 'MINNESOTA' },
    { key: 'MT', label: 'Montana', short: 'MT', kind: 'Statewide', fullTitle: 'MONTANA' },
    { key: 'NC', label: 'North Carolina', short: 'NC', kind: 'Statewide', fullTitle: 'NORTH CAROLINA' },
    { key: 'NJ', label: 'New Jersey', short: 'NJ', kind: 'Multi-family', fullTitle: 'NEW JERSEY' },
    { key: 'NY', label: 'New York', short: 'NY', kind: 'NYC & State', fullTitle: 'NEW YORK' },
    { key: 'OH', label: 'Ohio', short: 'OH', kind: 'Major Metros', fullTitle: 'OHIO' },
    { key: 'PHILADELPHIA', label: 'Philadelphia', short: 'Philly', kind: 'City', fullTitle: 'PHILADELPHIA' },
    { key: 'VA', label: 'Virginia', short: 'VA', kind: 'Statewide', fullTitle: 'VIRGINIA' },
    { key: 'VT', label: 'Vermont', short: 'VT', kind: 'Statewide', fullTitle: 'VERMONT' },
    { key: 'WI', label: 'Wisconsin', short: 'WI', kind: 'Statewide', fullTitle: 'WISCONSIN' },
].sort((a, b) => a.label.localeCompare(b.label, 'en'));

const DEFAULT_LIVE_KEYS = new Set([
    'AR', 'BALTIMORE', 'CO', 'CT', 'DC', 'DETROIT', 'FL', 'IL', 'MA',
    'MN', 'MT', 'NC', 'NJ', 'NY', 'OH', 'PHILADELPHIA', 'VA', 'VT', 'WI',
]);

const HEADER_STATE_TITLES = {
    ...Object.fromEntries(ALL_HEADER_JURISDICTIONS.map((j) => [j.key, j.fullTitle])),
    CA: 'CALIFORNIA',
    ATLANTA: 'ATLANTA',
};

function JurisdictionSwitcher({
    jurisdictions,
    isDatasetLanding,
    activeState,
    onDatasets,
    onStateChange,
    compact = false,
}) {
    const [open, setOpen] = useState(false);
    const [filter, setFilter] = useState('');
    const containerRef = useRef(null);
    const inputRef = useRef(null);

    const activeEntry = useMemo(
        () => jurisdictions.find((j) => j.key === activeState) || null,
        [jurisdictions, activeState]
    );

    const filtered = useMemo(() => {
        const q = filter.trim().toLowerCase();
        if (!q) return jurisdictions;
        return jurisdictions.filter(
            (j) =>
                j.label.toLowerCase().includes(q) ||
                j.short.toLowerCase().includes(q) ||
                j.kind.toLowerCase().includes(q)
        );
    }, [jurisdictions, filter]);

    useEffect(() => {
        if (!open) {
            setFilter('');
            return undefined;
        }
        const onMouseDown = (e) => {
            if (containerRef.current && !containerRef.current.contains(e.target)) {
                setOpen(false);
            }
        };
        const onKeyDown = (e) => {
            if (e.key === 'Escape') setOpen(false);
        };
        document.addEventListener('mousedown', onMouseDown);
        document.addEventListener('keydown', onKeyDown);
        const timer = setTimeout(() => inputRef.current?.focus(), 20);
        return () => {
            clearTimeout(timer);
            document.removeEventListener('mousedown', onMouseDown);
            document.removeEventListener('keydown', onKeyDown);
        };
    }, [open]);

    const currentLabel = isDatasetLanding
        ? compact
            ? 'All'
            : `All ${jurisdictions.length} Places`
        : activeEntry
            ? compact
                ? activeEntry.short
                : activeEntry.label
            : activeState;

    return (
        <div ref={containerRef} className="relative shrink-0">
            <button
                type="button"
                onClick={() => setOpen((v) => !v)}
                aria-haspopup="dialog"
                aria-expanded={open}
                className={`inline-flex items-center gap-1.5 rounded-lg border text-xs font-semibold transition-all cursor-pointer whitespace-nowrap ${
                    open
                        ? 'border-blue-300 bg-blue-50/70 text-blue-700 ring-2 ring-blue-500/15'
                        : isDatasetLanding
                            ? 'border-slate-200 bg-slate-50/90 hover:bg-slate-100/90 text-slate-700'
                            : 'border-blue-200/80 bg-blue-50/50 hover:bg-blue-50 text-blue-800'
                } ${compact ? 'px-2 py-1 min-h-[32px] text-[11px]' : 'px-3 py-1.5 min-h-[36px]'}`}
            >
                <MapPin className={`w-3.5 h-3.5 shrink-0 ${isDatasetLanding ? 'text-slate-400' : 'text-blue-600'}`} aria-hidden="true" />
                <span>{currentLabel}</span>
                <ChevronDown
                    className={`w-3.5 h-3.5 shrink-0 text-slate-400 transition-transform duration-150 ${open ? 'rotate-180 text-blue-600' : ''}`}
                    aria-hidden="true"
                />
            </button>

            {open && (
                <>
                    {compact && (
                        <div
                            aria-hidden="true"
                            onClick={() => setOpen(false)}
                            className="fixed inset-0 top-14 z-40 bg-slate-900/20 backdrop-blur-[1px]"
                        />
                    )}
                    <div
                        role="dialog"
                        aria-label="Switch jurisdiction"
                        className={
                            compact
                                ? 'fixed inset-x-3 top-16 z-50 rounded-2xl border border-slate-200 bg-white shadow-2xl ring-1 ring-slate-900/10 overflow-hidden'
                                : 'absolute left-0 top-full mt-2 z-50 w-[min(92vw,380px)] rounded-2xl border border-slate-200 bg-white shadow-2xl ring-1 ring-slate-900/5 overflow-hidden'
                        }
                    >
                    <div className="p-2.5 border-b border-slate-100 bg-slate-50/70">
                        <div className="relative flex items-center">
                            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 pointer-events-none" aria-hidden="true" />
                            <input
                                ref={inputRef}
                                type="search"
                                value={filter}
                                onChange={(e) => setFilter(e.target.value)}
                                placeholder="Jump to a state or city..."
                                aria-label="Filter jurisdictions"
                                className="w-full rounded-xl border border-slate-200 bg-white pl-8 pr-3 py-1.5 text-xs font-medium text-slate-800 placeholder:text-slate-400 focus:border-blue-400 focus:outline-none focus:ring-2 focus:ring-blue-500/15 [&::-webkit-search-cancel-button]:hidden"
                            />
                        </div>
                    </div>

                    <div className="p-2 max-h-[min(60vh,380px)] overflow-y-auto">
                        {!filter.trim() && (
                            <a
                                href="/"
                                onClick={(e) => {
                                    if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button === 0) {
                                        e.preventDefault();
                                        setOpen(false);
                                        if (onDatasets) onDatasets();
                                    } else {
                                        setOpen(false);
                                    }
                                }}
                                className={`w-full mb-1.5 flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-xs font-bold transition-colors cursor-pointer ${
                                    isDatasetLanding
                                        ? 'bg-blue-50 text-blue-700'
                                        : 'text-slate-700 hover:bg-slate-50'
                                }`}
                            >
                                <span className="inline-flex items-center gap-2">
                                    <Layers className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                                    <span>All {jurisdictions.length} Jurisdictions (Directory)</span>
                                </span>
                                {isDatasetLanding && <Check className="w-3.5 h-3.5 text-blue-600 shrink-0" aria-hidden="true" />}
                            </a>
                        )}

                        {filtered.length === 0 ? (
                            <div className="py-6 text-center text-xs text-slate-400 font-medium">
                                No matching jurisdictions
                            </div>
                        ) : (
                            <div className="grid grid-cols-2 gap-1">
                                {filtered.map((j) => {
                                    const isActive = !isDatasetLanding && activeState === j.key;
                                    return (
                                        <a
                                            key={j.key}
                                            href={getDatasetPath(j.key)}
                                            onClick={(e) => {
                                                if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button === 0) {
                                                    e.preventDefault();
                                                    setOpen(false);
                                                    if (onStateChange) onStateChange(j.key);
                                                } else {
                                                    setOpen(false);
                                                }
                                            }}
                                            className={`flex items-center justify-between gap-1.5 rounded-xl px-2.5 py-2 text-left transition-colors cursor-pointer ${
                                                isActive
                                                    ? 'bg-blue-50 text-blue-700 font-bold'
                                                    : 'text-slate-700 hover:bg-slate-50 font-semibold'
                                            }`}
                                        >
                                            <span className="min-w-0">
                                                <span className="block text-xs truncate">{j.label}</span>
                                                <span className="block text-[10px] font-medium text-slate-400 truncate">{j.kind}</span>
                                            </span>
                                            {isActive && <Check className="w-3.5 h-3.5 text-blue-600 shrink-0" aria-hidden="true" />}
                                        </a>
                                    );
                                })}
                            </div>
                        )}
                    </div>
                    </div>
                </>
            )}
        </div>
    );
}

export default function Header({
    onHome,
    onDatasets,
    onReset,
    onAbout,
    onShowUpgrade,
    lastUpdated,
    OnOpenToolbox,
    toolboxEnabled,
    onShowFreshness,
    onReportIssue,
    onHartfordPlayground,
    onBurstDetector,
    evictionToolsEnabled,
    currentView,
    activeState,
    onStateChange,
    liveJurisdictionKeys,
}) {
    const [user, setUser] = useState(null);
    const isDatasetLanding = currentView === 'datasets';

    const visibleJurisdictions = useMemo(() => {
        const keySet =
            liveJurisdictionKeys instanceof Set && liveJurisdictionKeys.size > 0
                ? liveJurisdictionKeys
                : DEFAULT_LIVE_KEYS;
        return ALL_HEADER_JURISDICTIONS.filter(
            (j) => keySet.has(j.key) || (!isDatasetLanding && j.key === activeState)
        );
    }, [liveJurisdictionKeys, isDatasetLanding, activeState]);

    useEffect(() => {
        if (toolboxEnabled) {
            fetch('/api/auth/me')
                .then((res) => res.json())
                .then((data) => {
                    if (data.authenticated) {
                        setUser(data.user);
                    }
                })
                .catch((err) => console.error('Auth check failed', err));
        }
    }, [toolboxEnabled]);

    const subtitle = isDatasetLanding
        ? 'PROPERTY OWNER EXPLORER'
        : `${HEADER_STATE_TITLES[activeState] || activeState} EXPLORER`;

    return (
        <>
            <header className="bg-white/95 backdrop-blur-md border-b border-slate-200/80 sticky top-0 z-50">
                <div className="mx-auto w-full max-w-[1600px] px-2.5 sm:px-6 h-14 md:h-16 flex items-center justify-between gap-2 sm:gap-3">
                    {/* Left: Brand + Jurisdiction Switcher */}
                    <div className="flex items-center gap-2 sm:gap-3 md:gap-4 min-w-0">
                        <a
                            href="/"
                            className="flex items-center gap-2 sm:gap-2.5 cursor-pointer group shrink-0"
                            onClick={(e) => {
                                if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button === 0) {
                                    e.preventDefault();
                                    onHome();
                                }
                            }}
                        >
                            <div className="w-7 h-7 sm:w-9 sm:h-9 shrink-0 bg-gradient-to-br from-blue-50 to-indigo-50/50 rounded-xl flex items-center justify-center group-hover:from-blue-100 group-hover:to-indigo-100 transition-all duration-300 shadow-2xs border border-slate-100 group-hover:border-blue-200">
                                <svg
                                    viewBox="0 0 24 24"
                                    className="w-5 h-5 sm:w-5.5 sm:h-5.5"
                                    fill="none"
                                    stroke="currentColor"
                                    strokeWidth="2.5"
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                >
                                    <path d="M12 2L2 7l10 5 10-5-10-5z" stroke="url(#logo-grad-blue)" fill="url(#logo-grad-blue-light)" />
                                    <path d="M2 17l10 5 10-5" stroke="url(#logo-grad-indigo)" />
                                    <path d="M2 7v10" stroke="url(#logo-grad-indigo)" />
                                    <path d="M12 12v10" stroke="url(#logo-grad-purple)" />
                                    <path d="M22 7v10" stroke="url(#logo-grad-purple)" />
                                    <circle cx="12" cy="2" r="1.5" fill="#2563eb" stroke="#ffffff" strokeWidth="0.8" />
                                    <circle cx="2" cy="7" r="1.5" fill="#4f46e5" stroke="#ffffff" strokeWidth="0.8" />
                                    <circle cx="22" cy="7" r="1.5" fill="#7c3aed" stroke="#ffffff" strokeWidth="0.8" />
                                    <circle cx="12" cy="12" r="2.2" fill="#3b82f6" stroke="#ffffff" strokeWidth="1" />
                                    <circle cx="12" cy="12" r="4" fill="#3b82f6" stroke="#3b82f6" strokeWidth="0" opacity="0.3" className="animate-pulse" />
                                    <defs>
                                        <linearGradient id="logo-grad-blue" x1="0%" y1="0%" x2="100%" y2="100%">
                                            <stop offset="0%" stopColor="#3b82f6" />
                                            <stop offset="100%" stopColor="#1d4ed8" />
                                        </linearGradient>
                                        <linearGradient id="logo-grad-blue-light" x1="0%" y1="0%" x2="100%" y2="100%">
                                            <stop offset="0%" stopColor="#eff6ff" stopOpacity="0.8" />
                                            <stop offset="100%" stopColor="#dbeafe" stopOpacity="0.8" />
                                        </linearGradient>
                                        <linearGradient id="logo-grad-indigo" x1="0%" y1="0%" x2="100%" y2="100%">
                                            <stop offset="0%" stopColor="#6366f1" />
                                            <stop offset="100%" stopColor="#4338ca" />
                                        </linearGradient>
                                        <linearGradient id="logo-grad-purple" x1="0%" y1="0%" x2="100%" y2="100%">
                                            <stop offset="0%" stopColor="#a855f7" />
                                            <stop offset="100%" stopColor="#6d28d9" />
                                        </linearGradient>
                                    </defs>
                                </svg>
                            </div>
                            <div className="min-w-0">
                                <span className="block font-black text-[15px] min-[390px]:text-[17px] sm:text-xl leading-none text-slate-900 tracking-tight whitespace-nowrap">
                                    they own{' '}
                                    <span className="text-transparent bg-clip-text bg-gradient-to-r from-blue-600 to-indigo-600">
                                        WHAT??
                                    </span>
                                </span>
                                <p className="mt-0.5 text-[8.5px] min-[390px]:text-[9.5px] sm:text-[10.5px] text-slate-400 font-semibold tracking-wider whitespace-nowrap">
                                    {subtitle}
                                </p>
                            </div>
                        </a>

                        <div className="hidden md:block h-5 w-px bg-slate-200/90 shrink-0" aria-hidden="true" />

                        <div className="hidden md:block">
                            <JurisdictionSwitcher
                                jurisdictions={visibleJurisdictions}
                                isDatasetLanding={isDatasetLanding}
                                activeState={activeState}
                                onDatasets={onDatasets}
                                onStateChange={onStateChange}
                            />
                        </div>
                    </div>

                    {/* Mobile Right: Compact Jurisdiction Switcher + What's New */}
                    <div className="md:hidden flex items-center gap-1.5 shrink-0">
                        <JurisdictionSwitcher
                            compact
                            jurisdictions={visibleJurisdictions}
                            isDatasetLanding={isDatasetLanding}
                            activeState={activeState}
                            onDatasets={onDatasets}
                            onStateChange={onStateChange}
                        />
                        {onShowUpgrade && (
                            <MajorUpgradeButton
                                variant="mobile-header"
                                jurisdictionCount={visibleJurisdictions.length}
                                lastUpdated={lastUpdated}
                                onShowUpgrade={onShowUpgrade}
                                onShowFreshness={onShowFreshness}
                            />
                        )}
                    </div>

                    {/* Desktop Right: Calm Primary Links + Quiet Utility Icons */}
                    <nav aria-label="Primary" className="hidden md:flex items-center gap-1 shrink-0">
                        {user && (
                            <button
                                type="button"
                                onClick={OnOpenToolbox}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold text-blue-700 bg-blue-50 hover:bg-blue-100 rounded-lg transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                            >
                                <LayoutDashboard className="w-3.5 h-3.5" aria-hidden="true" />
                                <span>Toolbox</span>
                            </button>
                        )}

                        {onReset && (
                            <button
                                type="button"
                                onClick={onReset}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-lg transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                            >
                                <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
                                <span>Reset</span>
                            </button>
                        )}

                        {onHartfordPlayground && (
                            <button
                                type="button"
                                onClick={onHartfordPlayground}
                                className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                                    currentView === 'hartford'
                                        ? 'text-rose-700 bg-rose-50'
                                        : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100/80'
                                }`}
                            >
                                <ShieldAlert className="w-3.5 h-3.5 text-rose-500 shrink-0" aria-hidden="true" />
                                <span>Rap Sheets</span>
                            </button>
                        )}

                        {onShowFreshness && (
                            <button
                                type="button"
                                onClick={onShowFreshness}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100/80 rounded-lg transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                            >
                                <Database className="w-3.5 h-3.5 text-slate-400 shrink-0" aria-hidden="true" />
                                <span>Data</span>
                            </button>
                        )}

                        {onShowUpgrade && (
                            <MajorUpgradeButton
                                variant="header"
                                jurisdictionCount={visibleJurisdictions.length}
                                lastUpdated={lastUpdated}
                                onShowUpgrade={onShowUpgrade}
                                onShowFreshness={onShowFreshness}
                            />
                        )}

                        <div className="h-4 w-px bg-slate-200 mx-1.5 shrink-0" aria-hidden="true" />

                        <button
                            type="button"
                            onClick={onAbout}
                            className="p-2 text-slate-400 hover:text-slate-700 hover:bg-slate-100/80 rounded-lg transition-colors shrink-0 cursor-pointer"
                            title="About"
                            aria-label="About they own WHAT??"
                        >
                            <Info className="w-4 h-4" aria-hidden="true" />
                        </button>

                        {onReportIssue && (
                            <button
                                type="button"
                                onClick={onReportIssue}
                                className="p-2 text-slate-400 hover:text-slate-700 hover:bg-slate-100/80 rounded-lg transition-colors shrink-0 cursor-pointer"
                                title="Send Feedback"
                                aria-label="Report an issue or send feedback"
                            >
                                <MessageSquare className="w-4 h-4" aria-hidden="true" />
                            </button>
                        )}

                        <a
                            href="https://github.com/sponsors/sk123"
                            target="_blank"
                            rel="noopener noreferrer"
                            className="p-2 text-slate-400 hover:text-pink-600 hover:bg-pink-50 rounded-lg transition-colors group shrink-0"
                            title="Support on GitHub Sponsors"
                            aria-label="Support on GitHub Sponsors"
                        >
                            <Heart size={16} className="fill-transparent group-hover:fill-pink-500 transition-colors" aria-hidden="true" />
                        </a>
                    </nav>
                </div>
            </header>

            {/* Mobile Bottom Navigation Bar */}
            <nav className="md:hidden fixed bottom-0 left-0 right-0 z-[100] bg-white/95 backdrop-blur-xl border-t border-slate-200 shadow-[0_-4px_20px_rgba(0,0,0,0.08)] pb-[env(safe-area-inset-bottom)]">
                <div className="flex items-stretch justify-around px-1 h-16">
                    <MobileNavItem
                        icon={Home}
                        label="Home"
                        active={currentView === 'home' || currentView === 'datasets'}
                        onClick={onHome}
                    />
                    {onHartfordPlayground && (
                        <MobileNavItem
                            icon={ShieldAlert}
                            label="Rap Sheets"
                            active={currentView === 'hartford'}
                            onClick={onHartfordPlayground}
                            accent="red"
                        />
                    )}
                    {evictionToolsEnabled && onBurstDetector && (
                        <MobileNavItem
                            icon={TrendingUp}
                            label="Surges"
                            active={currentView === 'burst'}
                            onClick={onBurstDetector}
                            accent="amber"
                        />
                    )}
                    {onShowFreshness && (
                        <MobileNavItem
                            icon={Database}
                            label="Data"
                            onClick={onShowFreshness}
                            accent="teal"
                        />
                    )}
                    <MobileNavItem
                        icon={Info}
                        label="About"
                        onClick={onAbout}
                    />
                    {onReportIssue && (
                        <MobileNavItem
                            icon={MessageSquare}
                            label="Feedback"
                            onClick={onReportIssue}
                            accent="rose"
                        />
                    )}
                </div>
            </nav>
        </>
    );
}

function MobileNavItem({ icon, label, active, onClick, accent }) {
    const NavIcon = icon;
    const activeColors = {
        red: 'text-red-600',
        amber: 'text-amber-600',
        teal: 'text-teal-600',
        rose: 'text-rose-600',
    };
    const indicatorColors = {
        red: 'bg-red-600',
        amber: 'bg-amber-600',
        teal: 'bg-teal-600',
        rose: 'bg-rose-600',
    };

    const activeColor = active ? (accent ? activeColors[accent] : 'text-blue-600') : 'text-slate-400';
    const indicatorColor = accent ? indicatorColors[accent] : 'bg-blue-600';

    return (
        <button
            type="button"
            onClick={onClick}
            className={`flex flex-col items-center justify-center gap-0.5 flex-1 py-2 transition-colors relative ${activeColor}`}
        >
            {active && (
                <div className={`absolute top-0 left-1/2 -translate-x-1/2 w-8 h-0.5 rounded-full ${indicatorColor}`} />
            )}
            <NavIcon size={20} strokeWidth={active ? 2.5 : 1.5} aria-hidden="true" />
            <span className={`text-[10px] font-bold tracking-wide ${active ? 'opacity-100' : 'opacity-70'}`}>{label}</span>
        </button>
    );
}
