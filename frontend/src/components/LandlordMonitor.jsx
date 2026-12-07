import React, { useEffect, useMemo, useState, useRef, useCallback } from 'react';
import { api } from '../api';
import { motion, AnimatePresence } from 'framer-motion';
import { Building2, Gavel, Users, ArrowRight, Search, ShieldAlert, MapPin, Scale, Briefcase, Calendar, Info, ChevronDown } from 'lucide-react';
import { formatDisplayName } from '../utils/formatName';

const formatDate = (value) => {
    if (!value) return '—';
    try {
        return new Date(value).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });
    } catch {
        return '—';
    }
};

const getCityState = (city) => {
    if (!city) return '';
    const upper = city.toUpperCase();
    if (upper === 'NYC' || upper === 'NY') return 'NY';
    if (upper === 'BALTIMORE' || upper === 'MD') return 'MD';
    if (upper === 'BOSTON' || upper === 'MA') return 'MA';
    if (upper === 'DETROIT' || upper === 'MI') return 'MI';
    if (upper === 'D.C.' || upper === 'DC' || upper === 'WASHINGTON') return 'DC';
    if (upper === 'PHILADELPHIA' || upper === 'PA') return 'PA';
    if (upper === 'CHICAGO' || upper === 'IL') return 'IL';
    if (upper === 'MIAMI' || upper === 'MIAMI-DADE' || upper === 'FL') return 'FL';
    if (upper === 'MINNEAPOLIS' || upper === 'MN') return 'MN';
    if (upper === 'OHIO' || upper === 'OH' || upper === 'CLEVELAND' || upper === 'COLUMBUS' || upper === 'CINCINNATI') return 'OH';
    if (upper === 'CHARLOTTE' || upper === 'NC') return 'NC';
    if (upper === 'NJ' || upper === 'NEW JERSEY') return 'NJ';
    return 'CT';
};

const RAP_SHEET_CITIES = [
    {
        key: 'HARTFORD',
        label: 'Hartford (CT)',
        shortLabel: 'Hartford',
        state: 'CT',
        dotClass: 'text-amber-400',
        subtitle: 'Hartford Code Complaints & Statewide CT Eviction Filings',
        disclaimer: 'Connecticut eviction statistics reflect court-filed eviction cases (CT State Judicial Branch), not completed evictions or adjudicated findings of fault. Code enforcement records (Hartford) reflect building code complaints published by the City of Hartford Open Data portal.',
    },
    {
        key: 'NYC',
        label: 'New York City (NY)',
        shortLabel: 'NYC',
        state: 'NY',
        dotClass: 'text-indigo-400',
        subtitle: 'NYC HPD Housing Violations & Marshal-Executed Evictions',
        disclaimer: 'NYC eviction statistics reflect marshal-executed evictions since 2017 (NYC Department of Investigation), not court filings. Code enforcement records reflect housing maintenance violations registered with NYC Housing Preservation & Development (HPD).',
    },
    {
        key: 'PHILADELPHIA',
        label: 'Philadelphia (PA)',
        shortLabel: 'Philadelphia',
        state: 'PA',
        dotClass: 'text-sky-400',
        subtitle: 'Philadelphia Dept. of Licenses & Inspections (L&I) Violations',
        disclaimer: 'Philadelphia code records reflect official building, housing, and property maintenance violations published by the Philadelphia Department of Licenses & Inspections (L&I), matched to parcel ownership networks.',
    },
    {
        key: 'BOSTON',
        label: 'Boston (MA)',
        shortLabel: 'Boston',
        state: 'MA',
        dotClass: 'text-blue-400',
        subtitle: 'Boston Inspectional Services (ISD) Building & Property Violations',
        disclaimer: 'Boston code records reflect official building and property maintenance violations published by the City of Boston Inspectional Services Department (ISD) via Analyze Boston, scoped to Boston parcels within Massachusetts ownership networks. Note: Analyze Boston publishes latest status timestamps (status_dttm) rather than initial case-opened dates, so the 12-month count reflects records updated or active in the past 365 days.',
    },
    {
        key: 'CHICAGO',
        label: 'Chicago (IL)',
        shortLabel: 'Chicago',
        state: 'IL',
        dotClass: 'text-cyan-400',
        subtitle: 'Chicago Department of Buildings Code Violations',
        disclaimer: 'Chicago code records reflect official building code violations published by the City of Chicago Department of Buildings, scoped to Cook County / Chicago parcels within Illinois ownership networks.',
    },
    {
        key: 'DETROIT',
        label: 'Detroit (MI)',
        shortLabel: 'Detroit',
        state: 'MI',
        dotClass: 'text-emerald-400',
        subtitle: 'Detroit BSEED Blight & Property Maintenance Violations',
        disclaimer: 'Detroit code records reflect official blight and property maintenance violations issued by the Buildings, Safety Engineering & Environmental Department (BSEED) via the Detroit Open Data Portal.',
    },
    {
        key: 'BALTIMORE',
        label: 'Baltimore (MD)',
        shortLabel: 'Baltimore',
        state: 'MD',
        dotClass: 'text-violet-400',
        subtitle: 'Baltimore DHCD Housing & Building Code Violations',
        disclaimer: 'Baltimore code records reflect official environmental, housing, and building code citations published by the Baltimore City Department of Housing & Community Development (DHCD).',
    },
    {
        key: 'MINNEAPOLIS',
        label: 'Minneapolis (MN)',
        shortLabel: 'Minneapolis',
        state: 'MN',
        dotClass: 'text-teal-400',
        subtitle: 'Minneapolis Regulatory Services Housing Violations',
        disclaimer: 'Minneapolis code records reflect official housing and property maintenance violations published by the City of Minneapolis Regulatory Services Open Data portal.',
    },
    {
        key: 'MIAMI',
        label: 'Miami-Dade (FL)',
        shortLabel: 'Miami-Dade',
        state: 'FL',
        dotClass: 'text-orange-400',
        subtitle: 'Miami-Dade County Code Compliance Violations',
        disclaimer: 'Miami-Dade code records reflect official property and building code compliance violations published by Miami-Dade County, scoped to Miami-Dade parcels within Florida ownership networks.',
    },
    {
        key: 'OHIO',
        label: 'Ohio Metros (OH)',
        shortLabel: 'Ohio Metros',
        state: 'OH',
        dotClass: 'text-rose-400',
        subtitle: 'Cleveland · Columbus · Cincinnati Municipal Code Enforcement',
        disclaimer: 'Ohio Metros combines official municipal code enforcement feeds from Cleveland (Building & Housing Issued Violations), Columbus (Department of Building & Zoning Services, 2020+), and Cincinnati (Department of Buildings & Inspections, 2020+), matched via exact county parcel IDs and unique street addresses.',
    },
    {
        key: 'CHARLOTTE',
        label: 'Charlotte (NC)',
        shortLabel: 'Charlotte',
        state: 'NC',
        dotClass: 'text-lime-400',
        subtitle: 'Charlotte Housing & Neighborhood Services Code Cases (2020+)',
        disclaimer: 'Charlotte code records reflect official Housing & Neighborhood Services (HNS) code enforcement cases since 2020 published by the City of Charlotte GIS portal, matched by exact Mecklenburg County parcel IDs.',
    },
];

const RAP_SHEET_CITY_MAP = Object.fromEntries(RAP_SHEET_CITIES.map((c) => [c.key, c]));

const DIMENSIONS = [
    { key: 'network', label: 'Ownership Network', icon: Users, desc: 'Linked LLCs and principals' },
    { key: 'llc', label: 'Individual LLC', icon: Building2, desc: 'Standalone entity filings' },
    { key: 'attorney', label: 'Attorney', icon: Scale, desc: 'Cases filed by firm' },
];

const DATE_PRESETS = [
    { label: 'Last Week', value: () => { const d = new Date(); d.setDate(d.getDate() - 7); return d.toISOString().slice(0, 10); } },
    { label: 'Last Month', value: () => { const d = new Date(); d.setMonth(d.getMonth() - 1); return d.toISOString().slice(0, 10); } },
    { label: 'Since Jan 1', value: () => `${new Date().getFullYear()}-01-01` },
    { label: 'Last Year', value: () => { const d = new Date(); d.setFullYear(d.getFullYear() - 1); return d.toISOString().slice(0, 10); } },
    { label: 'All Time', value: () => null },
];

const RAP_SHEETS_DEFAULT_CITY = 'HARTFORD';
const RAP_SHEETS_ENABLED_CITIES = [
    'CT', 'HARTFORD', 'CONNECTICUT', 'STATEWIDE',
    'NYC', 'NY', 'NEW YORK CITY',
    'PHILADELPHIA', 'PA',
    'BOSTON', 'MA',
    'CHICAGO', 'IL',
    'DETROIT', 'MI',
    'BALTIMORE', 'MD',
    'MINNEAPOLIS', 'MN',
    'MIAMI', 'MIAMI-DADE', 'FL',
    'OHIO', 'OH', 'CLEVELAND', 'COLUMBUS', 'CINCINNATI',
    'CHARLOTTE', 'NC',
];
const NON_CT_RAP_SHEET_CITIES = new Set([
    'NYC', 'NY', 'NEW YORK CITY',
    'PHILADELPHIA', 'PA',
    'BOSTON', 'MA',
    'CHICAGO', 'IL',
    'DETROIT', 'MI',
    'BALTIMORE', 'MD',
    'MINNEAPOLIS', 'MN',
    'MIAMI', 'MIAMI-DADE', 'FL',
    'OHIO', 'OH', 'CLEVELAND', 'COLUMBUS', 'CINCINNATI',
    'CHARLOTTE', 'NC',
]);

const normalizeRapSheetCity = (city) => {
    const upper = city ? String(city).toUpperCase().trim() : RAP_SHEETS_DEFAULT_CITY;
    if (upper === 'NYC' || upper === 'NY' || upper === 'NEW YORK CITY') return 'NYC';
    if (upper === 'PHILADELPHIA' || upper === 'PA') return 'PHILADELPHIA';
    if (upper === 'BOSTON' || upper === 'MA' || upper === 'MASSACHUSETTS') return 'BOSTON';
    if (upper === 'CHICAGO' || upper === 'IL' || upper === 'ILLINOIS') return 'CHICAGO';
    if (upper === 'DETROIT' || upper === 'MI') return 'DETROIT';
    if (upper === 'BALTIMORE' || upper === 'BALT' || upper === 'MD') return 'BALTIMORE';
    if (upper === 'MINNEAPOLIS' || upper === 'MN' || upper === 'MINNESOTA') return 'MINNEAPOLIS';
    if (upper === 'MIAMI' || upper === 'MIAMI-DADE' || upper === 'FL' || upper === 'FLORIDA') return 'MIAMI';
    if (upper === 'OHIO' || upper === 'OH' || upper === 'CLEVELAND' || upper === 'COLUMBUS' || upper === 'CINCINNATI') return 'OHIO';
    if (upper === 'CHARLOTTE' || upper === 'NC' || upper === 'NORTH CAROLINA') return 'CHARLOTTE';
    return RAP_SHEETS_DEFAULT_CITY;
};

const LandlordMonitor = ({ onSelectEntity, initialCity }) => {
    const [data, setData] = useState([]);
    const [loading, setLoading] = useState(true);
    const [filter, setFilter] = useState('');
    const [cities, setCities] = useState(['CT', 'HARTFORD', 'NYC', 'BALTIMORE', 'DETROIT']);
    const [selectedCity, setSelectedCity] = useState(normalizeRapSheetCity(initialCity));
    const [dimension, setDimension] = useState('network');
    const [dateFrom, setDateFrom] = useState(null);
    const [sortBy, setSortBy] = useState('violations');
    const [cityStats, setCityStats] = useState(null);
    const [expandedCompanies, setExpandedCompanies] = useState({});
    const scrollContainerRef = useRef(null);
    const tabButtonRefs = useRef({});
    const normalizedSelectedCity = normalizeRapSheetCity(selectedCity);
    const activeCityMeta = RAP_SHEET_CITY_MAP[normalizedSelectedCity] || RAP_SHEET_CITIES[0];
    const rapSheetsEnabled = RAP_SHEETS_ENABLED_CITIES.includes(selectedCity?.toUpperCase());

    useEffect(() => {
        const activeBtn = tabButtonRefs.current[normalizedSelectedCity];
        if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
            try {
                activeBtn.scrollIntoView({ block: 'nearest', inline: 'nearest', container: 'nearest' });
            } catch {
                activeBtn.scrollIntoView({ block: 'nearest', inline: 'nearest' });
            }
        }
    }, [normalizedSelectedCity]);

    const handleSelectCityTab = useCallback((cityKey) => {
        setSelectedCity(cityKey);
        if (scrollContainerRef.current && scrollContainerRef.current.scrollTop > 40) {
            scrollContainerRef.current.scrollTo({ top: 0, behavior: 'smooth' });
        }
    }, []);

    const handleCityTabKeyDown = useCallback((e, idx) => {
        let nextIdx = null;
        if (e.key === 'ArrowRight') nextIdx = (idx + 1) % RAP_SHEET_CITIES.length;
        else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + RAP_SHEET_CITIES.length) % RAP_SHEET_CITIES.length;
        else if (e.key === 'Home') nextIdx = 0;
        else if (e.key === 'End') nextIdx = RAP_SHEET_CITIES.length - 1;
        if (nextIdx !== null) {
            e.preventDefault();
            const nextKey = RAP_SHEET_CITIES[nextIdx].key;
            const nextEl = tabButtonRefs.current[nextKey];
            if (nextEl) nextEl.focus();
        }
    }, []);

    useEffect(() => {
        let cancelled = false;
        api.get('/monitor/cities')
            .then((rows) => {
                if (cancelled) return;
                setCities(['CT', 'HARTFORD']);
                setSelectedCity(normalizeRapSheetCity(initialCity));
            })
            .catch((err) => console.error('Failed to load monitor cities', err));
        return () => { cancelled = true; };
    }, [initialCity]);

    // Fetch city-wide stats
    useEffect(() => {
        if (!rapSheetsEnabled) {
            setCityStats(null);
            return undefined;
        }
        let cancelled = false;
        const params = new URLSearchParams({ city: selectedCity });
        if (dateFrom) params.set('date_from', dateFrom);
        api.get(`/monitor/city-stats?${params}`)
            .then(stats => { if (!cancelled) setCityStats(stats); })
            .catch(err => console.error('Failed to load city stats', err));
        return () => { cancelled = true; };
    }, [selectedCity, dateFrom, rapSheetsEnabled]);

    const isNonCtCity = NON_CT_RAP_SHEET_CITIES.has((selectedCity || '').toUpperCase());

    useEffect(() => {
        if (isNonCtCity) {
            if (dimension !== 'network') setDimension('network');
            if (dateFrom !== null) setDateFrom(null);
        } else if (dimension !== 'network' && sortBy === 'violations') {
            setSortBy('evictions');
        }
    }, [isNonCtCity, dimension, dateFrom, sortBy]);

    useEffect(() => {
        if (!rapSheetsEnabled || !cityStats) return;
        const codeAvail = !!cityStats.code_data_available && dimension === 'network';
        const evicAvail = !!cityStats.eviction_data_available;
        if (!evicAvail && cityStats.code_data_available) {
            if (dimension !== 'network') setDimension('network');
            if (sortBy !== 'violations') setSortBy('violations');
        } else if (!codeAvail && evicAvail && sortBy === 'violations') {
            setSortBy('evictions');
        }
    }, [cityStats, dimension, sortBy, rapSheetsEnabled]);


    useEffect(() => {
        if (!rapSheetsEnabled) {
            setData([]);
            setLoading(false);
            setExpandedCompanies({});
            return undefined;
        }
        let cancelled = false;
        setLoading(true);
        setExpandedCompanies({});
        let url = `/monitor?city=${encodeURIComponent(selectedCity)}&dimension=${dimension}&sort_by=${sortBy}`;
        if (dateFrom) url += `&date_from=${dateFrom}`;
        api.get(url)
            .then(res => {
                if (cancelled) return;
                setData(Array.isArray(res) ? res : []);
            })
            .catch(err => {
                console.error('Failed to load monitor data', err);
                if (!cancelled) setData([]);
            })
            .finally(() => { if (!cancelled) setLoading(false); });
        return () => { cancelled = true; };
    }, [selectedCity, dimension, dateFrom, sortBy, rapSheetsEnabled]);

    const filteredData = useMemo(() => data.filter(item => {
        const q = filter.toLowerCase();
        if (!q) return true;
        const label = (item.dimension_label || item.entity_name || '').toLowerCase();
        const bizNames = (item.business_names || item.violation_businesses || []);
        const principals = (item.principals || []);
        return label.includes(q) ||
            bizNames.some(n => (n || '').toLowerCase().includes(q)) ||
            principals.some(p => (p.name || '').toLowerCase().includes(q));
    }), [data, filter]);

    const codeDataAvailable = (cityStats?.code_data_available) && dimension === 'network';
    const dimConfig = DIMENSIONS.find(d => d.key === dimension) || DIMENSIONS[0];

    const totals = useMemo(() => data.reduce((acc, item) => {
        acc.count += 1;
        acc.evictions += item.eviction_count || 0;
        acc.localEvictions += item.local_eviction_count || 0;
        acc.violations += item.violation_count || 0;
        acc.activeViolations += item.active_violation_count || 0;
        acc.closedViolations += item.closed_violation_count || 0;
        return acc;
    }, { count: 0, evictions: 0, localEvictions: 0, violations: 0, activeViolations: 0, closedViolations: 0 }), [data]);

    const activePreset = DATE_PRESETS.findIndex(p => {
        const v = p.value();
        return v === dateFrom || (!v && !dateFrom);
    });

    const hasMultipleSorts = !!(cityStats?.eviction_data_available && codeDataAvailable);

    return (
        <div
            ref={scrollContainerRef}
            className="rap-scrollport flex-1 h-full min-h-0 overflow-y-auto overflow-x-hidden overscroll-contain bg-slate-50/50 touch-pan-y"
            style={{ WebkitOverflowScrolling: 'touch' }}
        >
            {/* Hero Header — scrolls naturally off-screen */}
            <div className="px-4 py-4 sm:px-8 sm:py-6 bg-gradient-to-r from-slate-900 to-slate-800 text-white relative overflow-hidden">
                <div className="hidden sm:block absolute top-0 right-0 p-10 opacity-10 pointer-events-none">
                    <ShieldAlert size={180} />
                </div>
                <div className="relative z-10 max-w-6xl mx-auto">
                    <div className="flex items-center gap-2 mb-2 sm:mb-3">
                        <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 sm:px-3 sm:py-1 rounded-full bg-red-500/20 border border-red-500/30 text-red-100 text-[10px] font-bold uppercase tracking-widest">
                            <span className="w-1.5 h-1.5 sm:w-2 sm:h-2 rounded-full bg-red-500 animate-pulse"></span>
                            {!rapSheetsEnabled
                                ? 'Light Maintenance'
                                : cityStats?.eviction_data_available && !cityStats?.code_data_available
                                ? 'Eviction Watch'
                                : 'Owner Rap Sheets'}
                        </div>
                        <span className="px-2 py-0.5 rounded-md bg-amber-500/20 border border-amber-500/30 text-amber-200 text-[10px] font-black uppercase tracking-widest">Beta</span>
                    </div>
                    <h1 className="text-2xl sm:text-4xl font-black mb-1 tracking-tight leading-tight">
                        {rapSheetsEnabled ? `${activeCityMeta.label} Owner Rap Sheets` : 'Rap Sheets Unavailable'}
                    </h1>
                    {rapSheetsEnabled ? (
                        <p className="text-xs sm:text-sm font-medium text-slate-300 leading-snug">
                            {activeCityMeta.subtitle} · {RAP_SHEET_CITIES.length} live cities &amp; metros
                        </p>
                    ) : (
                        <p className="text-xs sm:text-sm font-medium text-slate-300 leading-snug">
                            Select any of the {RAP_SHEET_CITIES.length} live jurisdictions below to inspect ownership enforcement records.
                        </p>
                    )}
                </div>
            </div>

            {/* Single compact sticky bar: ONLY the 1-row scrollable jurisdiction tabs (< 12% mobile viewport height) */}
            <div className="rap-sticky-container">
                <div className="rap-sticky-bar px-3 py-2 sm:px-8 sm:py-2.5">
                    <div className="max-w-6xl mx-auto">
                        <div className="bg-slate-100/90 p-1 rounded-xl border border-slate-200">
                            <div
                                role="tablist"
                                aria-label="Rap Sheets jurisdictions"
                                className="jdx-scroll-strip scrollbar-none rap-city-tablist"
                            >
                                {RAP_SHEET_CITIES.map((cityItem, idx) => {
                                    const isSelected = normalizedSelectedCity === cityItem.key;
                                    return (
                                        <button
                                            key={cityItem.key}
                                            ref={(el) => { tabButtonRefs.current[cityItem.key] = el; }}
                                            type="button"
                                            role="tab"
                                            aria-selected={isSelected}
                                            tabIndex={isSelected ? 0 : -1}
                                            onClick={() => handleSelectCityTab(cityItem.key)}
                                            onKeyDown={(e) => handleCityTabKeyDown(e, idx)}
                                            className={`rap-city-tab px-2.5 sm:px-3 py-1.5 pb-2 rounded-lg text-xs font-bold transition-all flex items-center gap-1.5 cursor-pointer ${
                                                isSelected
                                                    ? 'bg-slate-900 text-white shadow-sm'
                                                    : 'text-slate-600 hover:text-slate-900 hover:bg-slate-200/70'
                                            }`}
                                        >
                                            <MapPin size={13} aria-hidden="true" className={isSelected ? cityItem.dotClass : 'text-slate-400'} />
                                            {cityItem.label}
                                        </button>
                                    );
                                })}
                            </div>
                        </div>
                    </div>
                </div>
                {loading && data.length > 0 && (
                    <div className="h-0.5 w-full bg-slate-100 overflow-hidden">
                        <div className="h-full w-1/3 bg-indigo-500/80 animate-pulse"></div>
                    </div>
                )}
            </div>

            {/* In-flow Filters, Summary & Collapsible Disclaimers — scrolls cleanly with page content */}
            <div className="bg-white border-b border-slate-200 px-3.5 py-3 sm:px-8 sm:py-4">
                <div className="max-w-6xl mx-auto space-y-3">
                    {/* Search + Optional Multi-Sort */}
                    <div className="flex flex-col sm:flex-row sm:items-center gap-2.5 sm:gap-3">
                        <search className="w-full sm:max-w-sm relative">
                            <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} aria-hidden="true" />
                            <input
                                type="search"
                                aria-label="Filter property owners by name"
                                placeholder={`Filter ${activeCityMeta.shortLabel} owners by name...`}
                                className="w-full pl-9 pr-3.5 py-2 bg-slate-100 border border-transparent focus:bg-white focus:border-blue-500 focus:ring-4 focus:ring-blue-500/10 rounded-xl text-sm transition-all"
                                value={filter}
                                onChange={(e) => setFilter(e.target.value)}
                            />
                        </search>

                        {rapSheetsEnabled && hasMultipleSorts && (
                            <div className="flex items-center gap-1.5 sm:ml-auto overflow-x-auto scrollbar-none">
                                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-widest shrink-0 mr-0.5">Sort</span>
                                <button
                                    type="button"
                                    onClick={() => setSortBy('evictions')}
                                    className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all shrink-0 ${sortBy === 'evictions' ? 'bg-indigo-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`}
                                >
                                    Most Evictions
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setSortBy('violations')}
                                    className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all shrink-0 ${sortBy === 'violations' ? 'bg-red-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`}
                                >
                                    Most Code Complaints
                                </button>
                            </div>
                        )}
                    </div>

                    {/* CT-only Dimension & Time Range controls — single horizontally scrollable row on mobile */}
                    {rapSheetsEnabled && !isNonCtCity && cityStats?.eviction_data_available && (
                        <div className="space-y-2">
                            <div className="flex items-center gap-1.5 overflow-x-auto scrollbar-none pb-0.5">
                                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-widest shrink-0 mr-1">Analyze by</span>
                                {DIMENSIONS.map(d => {
                                    const Icon = d.icon;
                                    return (
                                        <button
                                            key={d.key}
                                            type="button"
                                            onClick={() => setDimension(d.key)}
                                            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold transition-all shrink-0 ${dimension === d.key
                                                ? 'bg-slate-900 text-white shadow-sm'
                                                : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                                                }`}
                                        >
                                            <Icon size={13} aria-hidden="true" />
                                            {d.label}
                                        </button>
                                    );
                                })}
                            </div>
                            <div className="flex items-center gap-1.5 overflow-x-auto scrollbar-none pb-0.5">
                                <Calendar size={13} className="text-slate-400 shrink-0" aria-hidden="true" />
                                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-widest shrink-0 mr-1">Time</span>
                                {DATE_PRESETS.map((p, i) => (
                                    <button
                                        key={i}
                                        type="button"
                                        onClick={() => setDateFrom(p.value())}
                                        className={`px-2.5 py-1 rounded-lg text-xs font-bold transition-all shrink-0 ${activePreset === i
                                            ? 'bg-indigo-600 text-white shadow-sm'
                                            : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                                            }`}
                                    >
                                        {p.label}
                                    </button>
                                ))}
                            </div>
                        </div>
                    )}

                    {/* Compact Summary Stats */}
                    {rapSheetsEnabled && (
                        <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2 pt-0.5">
                            <div className="flex flex-col">
                                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-widest">{dimConfig.label}s</span>
                                <span className="text-xl sm:text-2xl font-black text-slate-900 leading-tight">{totals.count}</span>
                            </div>
                            {cityStats?.eviction_data_available && (
                                <div className="flex flex-col">
                                    <span className="text-[10px] font-bold text-slate-400 uppercase tracking-widest">Evictions <span className="text-slate-300 font-semibold normal-case">since 2017</span></span>
                                    <span className="text-xl sm:text-2xl font-black text-indigo-600 leading-tight">{(cityStats?.total_evictions || 0).toLocaleString()}</span>
                                </div>
                            )}
                            {cityStats?.code_data_available && cityStats?.total_violations > 0 && (
                                <div className="flex flex-col">
                                    <span className="text-[10px] font-bold text-slate-400 uppercase tracking-widest">Code Cases/Complaints</span>
                                    <div className="flex items-baseline gap-2">
                                        <span className="text-xl sm:text-2xl font-black text-red-600 leading-tight">{cityStats.total_violations.toLocaleString()}</span>
                                        <span className="text-[11px] font-semibold text-slate-500">{cityStats.open_violations.toLocaleString()} open</span>
                                    </div>
                                </div>
                            )}
                        </div>
                    )}

                    {/* Collapsible Data Sources & Disclaimers (starts closed to keep mobile content-first) */}
                    <details className="rap-sources-details pt-2.5 border-t border-slate-100 text-[11px] text-slate-500">
                        <summary className="flex items-center justify-between gap-2 cursor-pointer select-none py-0.5 text-slate-600 hover:text-slate-900">
                            <span className="inline-flex items-center gap-1.5 min-w-0">
                                <Info size={13} className="text-slate-400 shrink-0" aria-hidden="true" />
                                <span className="font-bold text-slate-700">Data Sources &amp; Disclaimers</span>
                                <span className="hidden sm:inline text-slate-400 truncate">— Official {activeCityMeta.shortLabel} public records</span>
                            </span>
                            <ChevronDown size={14} className="rap-sources-chevron text-slate-400 shrink-0 transition-transform duration-200" aria-hidden="true" />
                        </summary>
                        <p className="mt-2 pl-5 leading-relaxed text-slate-500">
                            {activeCityMeta.disclaimer} All records are matched strictly from official public sources without inferred joins and aggregated by verified property ownership networks.
                        </p>
                    </details>
                </div>
            </div>

            {/* Results */}
            <div className="p-3 sm:p-6 md:p-8 pb-28 md:pb-10">
                <div className="max-w-6xl mx-auto space-y-3 sm:space-y-4">
                    {!rapSheetsEnabled ? (
                        <div className="p-8 sm:p-10 text-center bg-white rounded-3xl border border-amber-200 shadow-sm">
                            <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-amber-50 text-amber-600">
                                <ShieldAlert size={26} />
                            </div>
                            <h3 className="text-xl font-black text-slate-900">Rap Sheets unavailable</h3>
                            <p className="mx-auto mt-2 max-w-xl text-sm font-medium leading-6 text-slate-500">
                                Select any of the {RAP_SHEET_CITIES.length} live jurisdictions above to inspect enforcement records.
                            </p>
                            <button
                                type="button"
                                onClick={() => handleSelectCityTab(RAP_SHEETS_DEFAULT_CITY)}
                                className="mt-5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-black text-white hover:bg-slate-700"
                            >
                                Open Hartford Rap Sheets
                            </button>
                        </div>
                    ) : loading ? (
                        <div className="space-y-3 sm:space-y-4">
                            <div className="flex items-center justify-center py-6">
                                <div className="flex items-center gap-3 text-slate-500">
                                    <div className="w-5 h-5 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin"></div>
                                    <span className="text-sm font-semibold">Loading {activeCityMeta.shortLabel} {dimConfig.label.toLowerCase()} data...</span>
                                </div>
                            </div>
                            {[1, 2, 3, 4, 5].map(i => (
                                <div key={i} className="h-24 bg-white rounded-2xl border border-slate-200 animate-pulse"></div>
                            ))}
                        </div>
                    ) : filteredData.length > 0 ? (
                        <div className="grid grid-cols-1 gap-3 sm:gap-4">
                            <AnimatePresence mode="popLayout">
                                {filteredData.map((item, idx) => {
                                    const isNetwork = dimension === 'network';
                                    const itemCodeAvailable = isNetwork && (!!item.code_data_available);
                                    const itemEvictionAvailable = !!item.eviction_data_available;
                                    const businessNames = item.business_names || item.violation_businesses || [];
                                    const principals = item.principals || [];
                                    const networkId = item.network_id;

                                    const hasPrincipals = isNetwork && principals.length > 0;
                                    const label = hasPrincipals
                                        ? principals.map(p => p.name).join(', ')
                                        : (item.dimension_label || item.entity_name || 'Unknown');

                                    return (
                                        <motion.div
                                            initial={{ opacity: 0, y: 12 }}
                                            animate={{ opacity: 1, y: 0 }}
                                            transition={{ delay: Math.min(idx * 0.02, 0.2) }}
                                            key={item.dimension_key || item.network_id || idx}
                                            className={`relative group bg-white rounded-2xl border border-slate-200 shadow-sm transition-[transform,box-shadow,border-color,background-color] duration-150 overflow-hidden ${
                                                isNetwork && networkId
                                                    ? 'hover:shadow-xl hover:border-blue-500 hover:bg-blue-50/20 has-[button.card-primary-btn:focus-visible]:outline has-[button.card-primary-btn:focus-visible]:outline-2 has-[button.card-primary-btn:focus-visible]:outline-offset-2 has-[button.card-primary-btn:focus-visible]:outline-blue-600'
                                                    : 'hover:shadow-xl hover:border-blue-500/30'
                                            }`}
                                        >
                                            <div className="flex items-stretch">
                                                <div className="w-9 sm:w-12 shrink-0 flex items-center justify-center bg-slate-50 border-r border-slate-100 text-slate-400 font-black text-base sm:text-xl group-hover:bg-blue-50 group-hover:text-blue-400 transition-colors">
                                                    {idx + 1}
                                                </div>

                                                <div className="min-w-0 flex-1 p-3.5 sm:p-6">
                                                    {/* Header row */}
                                                    <div className="flex items-start justify-between gap-2 mb-3 sm:mb-4">
                                                        <div className="min-w-0 flex-1">
                                                            <h3 className="text-base sm:text-xl font-black text-slate-900 group-hover:text-blue-700 transition-colors leading-snug break-words">
                                                                {isNetwork && networkId ? (
                                                                    <button
                                                                        type="button"
                                                                        onClick={() => onSelectEntity(networkId, 'network', label, selectedCity)}
                                                                        className="card-primary-btn text-left w-full focus-visible:outline-none after:content-[''] after:absolute after:inset-0 cursor-pointer"
                                                                    >
                                                                        {formatDisplayName(label)}
                                                                        <span className="sr-only"> — Open full network view</span>
                                                                    </button>
                                                                ) : (
                                                                    formatDisplayName(label)
                                                                )}
                                                            </h3>
                                                            {hasPrincipals && (item.dimension_label || item.entity_name) && (
                                                                <div className="text-xs font-bold text-slate-500 mt-1 flex items-center gap-1.5 min-w-0">
                                                                    <Building2 size={12} className="text-slate-400 shrink-0" />
                                                                    <span className="truncate">{formatDisplayName(item.dimension_label || item.entity_name)}</span>
                                                                </div>
                                                            )}
                                                            <div className="flex items-center gap-2 sm:gap-3 mt-1.5 flex-wrap">
                                                                 <span className="flex items-center gap-1 text-[11px] sm:text-xs font-bold text-slate-400 uppercase tracking-wider">
                                                                    <Building2 size={12} className="shrink-0" />
                                                                    {item.property_count || 0} {activeCityMeta.shortLabel} Assets
                                                                </span>
                                                                {principals.length > 0 && !hasPrincipals && (
                                                                    <div className="flex items-center gap-1 flex-wrap min-w-0">
                                                                        <Users size={12} className="text-slate-400 shrink-0" />
                                                                        <div className="flex items-center gap-1 flex-wrap min-w-0">
                                                                            {principals.map((p, i) => (
                                                                                <span key={i} className="text-[10px] font-bold py-0.5 px-2 bg-slate-100 text-slate-600 rounded-full max-w-full truncate">
                                                                                    {p.name}
                                                                                </span>
                                                                            ))}
                                                                        </div>
                                                                    </div>
                                                                )}
                                                                {businessNames.length > 0 && (
                                                                    <div className="flex items-center gap-1 flex-wrap min-w-0 w-full">
                                                                        <Briefcase size={12} className="text-slate-400 mr-0.5 shrink-0" />
                                                                        {(expandedCompanies[item.dimension_key || item.network_id || idx] ? businessNames : businessNames.slice(0, 4)).map((n, i) => (
                                                                            <span key={i} className="text-[10px] font-bold py-0.5 px-2 bg-blue-50 text-blue-700 rounded-full border border-blue-100 max-w-[220px] sm:max-w-xs truncate">
                                                                                {n}
                                                                            </span>
                                                                        ))}
                                                                        {businessNames.length > 4 && (
                                                                            <button
                                                                                type="button"
                                                                                onClick={(e) => {
                                                                                    e.stopPropagation();
                                                                                    const itemKey = item.dimension_key || item.network_id || idx;
                                                                                    setExpandedCompanies(prev => ({
                                                                                        ...prev,
                                                                                        [itemKey]: !prev[itemKey]
                                                                                    }));
                                                                                }}
                                                                                className="relative z-[2] text-[10px] font-extrabold py-0.5 px-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-full transition-colors cursor-pointer border border-slate-200 shrink-0"
                                                                            >
                                                                                {expandedCompanies[item.dimension_key || item.network_id || idx] ? 'Show less' : `+${businessNames.length - 4} more`}
                                                                            </button>
                                                                        )}
                                                                    </div>
                                                                )}
                                                            </div>
                                                        </div>
                                                        {isNetwork && networkId && (
                                                            <span
                                                                aria-hidden="true"
                                                                className="shrink-0 inline-flex items-center gap-1.5 rounded-xl border border-blue-200 bg-blue-50/90 px-2.5 sm:px-3 py-1.5 text-xs font-extrabold text-blue-700 group-hover:bg-blue-600 group-hover:border-blue-600 group-hover:text-white transition-colors whitespace-nowrap"
                                                            >
                                                                <span>Open Network</span>
                                                                <ArrowRight size={14} className="transition-transform group-hover:translate-x-0.5" />
                                                            </span>
                                                        )}
                                                    </div>

                                                    {/* Metrics */}
                                                    <div className={`grid gap-3 sm:gap-4 pt-3 sm:pt-4 border-t border-slate-100 ${itemCodeAvailable && itemEvictionAvailable ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
                                                        {/* Code Enforcement */}
                                                        {itemCodeAvailable && (
                                                            <div className="rounded-xl border border-red-100 bg-red-50/40 p-3 sm:p-4">
                                                                <div className="flex items-start justify-between gap-2">
                                                                    <div>
                                                                        <div className="text-[10px] font-bold text-red-500 uppercase tracking-widest mb-0.5 sm:mb-1">
                                                                            Code Cases &amp; Complaints {selectedCity === 'CT' || selectedCity === 'HARTFORD' ? '(Hartford)' : ''}
                                                                        </div>
                                                                        <div className="text-xl sm:text-2xl font-black text-slate-900">{(item.violation_count || 0).toLocaleString()}</div>
                                                                    </div>
                                                                    <div className="p-1.5 sm:p-2 bg-red-100 rounded-lg text-red-600 shrink-0">
                                                                        <ShieldAlert size={16} />
                                                                    </div>
                                                                </div>
                                                                <div className="grid grid-cols-3 gap-1.5 sm:gap-2 mt-2.5 sm:mt-3">
                                                                    <div className="rounded-lg bg-white px-2 py-1.5 border border-red-100">
                                                                        <div className="text-xs font-black text-red-600">{(item.active_violation_count || 0).toLocaleString()}</div>
                                                                        <div className="text-[9.5px] sm:text-[10px] font-bold text-slate-500 uppercase tracking-wider">Open</div>
                                                                    </div>
                                                                    <div className="rounded-lg bg-white px-2 py-1.5 border border-red-100">
                                                                        <div className="text-xs font-black text-slate-700">{(item.closed_violation_count || 0).toLocaleString()}</div>
                                                                        <div className="text-[9.5px] sm:text-[10px] font-bold text-slate-500 uppercase tracking-wider">Closed</div>
                                                                    </div>
                                                                    <div
                                                                        className="rounded-lg bg-white px-2 py-1.5 border border-red-100"
                                                                        title={normalizedSelectedCity === 'BOSTON' ? 'Analyze Boston ISD feed timestamps latest status update (status_dttm) rather than initial filing date' : undefined}
                                                                    >
                                                                        <div className="text-xs font-black text-slate-700">{(item.violations_last_365d || 0).toLocaleString()}</div>
                                                                        <div className="text-[9.5px] sm:text-[10px] font-bold text-slate-500 uppercase tracking-wider">
                                                                            {normalizedSelectedCity === 'BOSTON' ? '12m Status' : 'Last 12m'}
                                                                        </div>
                                                                    </div>
                                                                </div>
                                                                {item.last_violation_date && (
                                                                    <div className="mt-2 text-[11px] text-slate-600 font-medium">
                                                                        Most recent: <span className="font-bold text-slate-700">{formatDate(item.last_violation_date)}</span>
                                                                    </div>
                                                                )}
                                                            </div>
                                                        )}

                                                        {/* Evictions */}
                                                        {itemEvictionAvailable && (
                                                            <div className="rounded-xl border border-indigo-100 bg-indigo-50/40 p-3 sm:p-4">
                                                                <div className="flex items-start justify-between gap-2">
                                                                    <div>
                                                                        <div className="text-[10px] font-bold text-indigo-500 uppercase tracking-widest mb-0.5 sm:mb-1">
                                                                            {selectedCity === 'CT' || selectedCity === 'HARTFORD' ? 'Statewide CT Evictions (Since 2017)' : 'Evictions Filed Since 2017'}
                                                                        </div>
                                                                        <div className="text-xl sm:text-2xl font-black text-slate-900">{(item.eviction_count || 0).toLocaleString()}</div>
                                                                    </div>
                                                                    <div className="p-1.5 sm:p-2 bg-indigo-100 rounded-lg text-indigo-600 shrink-0">
                                                                        <Gavel size={16} />
                                                                    </div>
                                                                </div>
                                                                <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 sm:gap-2 mt-2.5 sm:mt-3">
                                                                    <div className="rounded-lg bg-white px-2 py-1.5 border border-indigo-100">
                                                                        <div className="text-xs font-black text-indigo-600">{(item.active_eviction_count || 0).toLocaleString()}</div>
                                                                        <div className="text-[9.5px] sm:text-[10px] font-bold text-slate-500 uppercase tracking-wider">Open</div>
                                                                    </div>
                                                                    <div className="rounded-lg bg-white px-2 py-1.5 border border-indigo-100">
                                                                        <div className="text-xs font-black text-slate-700">{(item.closed_eviction_count || 0).toLocaleString()}</div>
                                                                        <div className="text-[9.5px] sm:text-[10px] font-bold text-slate-500 uppercase tracking-wider">Closed</div>
                                                                    </div>
                                                                    {item.avg_case_duration_days != null && (
                                                                        <div className="rounded-lg bg-white px-2 py-1.5 border border-indigo-100" title="Average days from filing date to disposition date for resolved cases">
                                                                            <div className="text-xs font-black text-violet-600">{Math.round(item.avg_case_duration_days)}d</div>
                                                                            <div className="text-[9.5px] sm:text-[10px] font-bold text-slate-500 uppercase tracking-wider">Avg Duration</div>
                                                                        </div>
                                                                    )}
                                                                </div>
                                                                <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-slate-600 font-medium">
                                                                    <span>{activeCityMeta.shortLabel}: <strong>{(item.local_eviction_count || 0).toLocaleString()}</strong></span>
                                                                    {(item.outside_eviction_count || 0) > 0 && (
                                                                        <span>• Other towns: <strong>{item.outside_eviction_count.toLocaleString()}</strong></span>
                                                                    )}
                                                                    {(item.evictions_last_365d || 0) > 0 && (
                                                                        <span>• Last 12m: <strong>{item.evictions_last_365d.toLocaleString()}</strong></span>
                                                                    )}
                                                                </div>
                                                                {item.last_eviction_date && (
                                                                    <div className="mt-1 text-[11px] text-slate-600 font-medium">
                                                                        Most recent: <span className="font-bold text-slate-700">{formatDate(item.last_eviction_date)}</span>
                                                                    </div>
                                                                )}
                                                            </div>
                                                        )}
                                                    </div>
                                                </div>
                                            </div>
                                        </motion.div>
                                    );
                                })}
                            </AnimatePresence>
                        </div>
                    ) : (
                        <div className="p-10 sm:p-12 text-center bg-white rounded-3xl border border-dashed border-slate-200">
                            <p className="text-slate-500 font-medium">No results found for {activeCityMeta.label}. Try another municipality or broaden your filter.</p>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
};

export default LandlordMonitor;
