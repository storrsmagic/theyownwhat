import { useEffect, useMemo, useRef, useState } from 'react';
import {
    AlertCircle,
    ArrowDown,
    ArrowLeft,
    ArrowRight,
    ArrowUp,
    Building2,
    Check,
    CheckCircle,
    ChevronDown,
    ChevronLeft,
    ChevronRight,
    Clock,
    Database,
    ExternalLink,
    Layers,
    LayoutGrid,
    MapPin,
    Minus,
    RefreshCw,
    Search,
    ShieldAlert,
    X,
} from 'lucide-react';

const DATASET_ORDER = [
    'CT', 'NY', 'MA', 'FL', 'IL', 'VA', 'NC', 'MN', 'OH', 'MT',
    'AR', 'WI', 'CO', 'VT', 'NJ', 'PHILADELPHIA', 'DC', 'BALTIMORE',
    'DETROIT', 'CA', 'ATLANTA',
];

const DATASET_META = {
    CT: { label: 'Connecticut', subtitle: 'All 169 towns', short: 'CT' },
    NY: { label: 'New York', subtitle: 'NYC & statewide counties', short: 'NY' },
    MA: { label: 'Massachusetts', subtitle: 'All 351 cities & towns', short: 'MA' },
    FL: { label: 'Florida', subtitle: 'All 67 counties', short: 'FL' },
    IL: { label: 'Illinois', subtitle: 'Chicagoland & 102 counties', short: 'IL' },
    VA: { label: 'Virginia', subtitle: 'Statewide counties & cities', short: 'VA' },
    NC: { label: 'North Carolina', subtitle: 'All 100 counties', short: 'NC' },
    MN: { label: 'Minnesota', subtitle: 'Twin Cities & Olmsted', short: 'MN' },
    OH: { label: 'Ohio', subtitle: '8 major county auditors', short: 'OH' },
    MT: { label: 'Montana', subtitle: 'All 56 counties', short: 'MT' },
    AR: { label: 'Arkansas', subtitle: 'All 75 counties', short: 'AR' },
    WI: { label: 'Wisconsin', subtitle: 'All 72 counties', short: 'WI' },
    CO: { label: 'Colorado', subtitle: 'Statewide parcels & SOS', short: 'CO' },
    VT: { label: 'Vermont', subtitle: '250+ municipalities', short: 'VT' },
    NJ: { label: 'New Jersey', subtitle: 'Multi-family BHI', short: 'NJ' },
    PHILADELPHIA: { label: 'Philadelphia', subtitle: 'City of Philadelphia', short: 'Philly' },
    DC: { label: 'Washington, D.C.', subtitle: 'District of Columbia', short: 'D.C.' },
    BALTIMORE: { label: 'Baltimore', subtitle: 'City of Baltimore', short: 'Balt' },
    DETROIT: { label: 'Detroit', subtitle: 'City of Detroit', short: 'Detroit' },
    CA: { label: 'LA & San Francisco', subtitle: 'Registered lessors (partial)', short: 'LA/SF' },
    ATLANTA: { label: 'Metro Atlanta', subtitle: '6-county GIS spine', short: 'ATL' },
    OTHER: { label: 'Other Sources', subtitle: 'Additional feeds', short: 'Other' },
};

const DATASET_ALIASES = {
    NYC: 'NY',
    NYS: 'NY',
    BOSTON: 'MA',
    CHICAGO: 'IL',
    MIAMI: 'FL',
    MINNEAPOLIS: 'MN',
    PHILLY: 'PHILADELPHIA',
    ATL: 'ATLANTA',
};

const PAGE_SIZE = 20;

function normalizeDatasetKey(raw) {
    if (!raw) return null;
    const upper = String(raw).toUpperCase().trim();
    const mapped = DATASET_ALIASES[upper] || upper;
    return DATASET_META[mapped] ? mapped : null;
}

function formatDateTime(dateStr, includeTime = false) {
    if (!dateStr) return '—';
    const raw = String(dateStr).trim();
    const dateOnlyMatch = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (dateOnlyMatch) {
        const [, y, m, d] = dateOnlyMatch;
        return new Date(Number(y), Number(m) - 1, Number(d)).toLocaleDateString([], {
            month: 'short',
            day: 'numeric',
            year: 'numeric',
        });
    }
    try {
        const dt = new Date(raw);
        if (Number.isNaN(dt.getTime())) return raw;
        return dt.toLocaleDateString([], {
            month: 'short',
            day: 'numeric',
            ...(includeTime ? { year: 'numeric', hour: 'numeric', minute: '2-digit' } : {}),
        });
    } catch {
        return raw;
    }
}

function formatCount(value) {
    if (value === null || value === undefined || value === '') return null;
    const num = Number(value);
    return Number.isFinite(num) ? num.toLocaleString() : String(value);
}

function compactCount(value) {
    const num = Number(value);
    if (!Number.isFinite(num) || num <= 0) return '—';
    if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(num >= 10_000_000 ? 0 : 1)}M`;
    if (num >= 1_000) return `${(num / 1_000).toFixed(num >= 100_000 ? 0 : 1)}K`;
    return num.toLocaleString();
}

function getPercent(num, denom) {
    if (!denom) return 0;
    return Math.round((Number(num || 0) / Number(denom || 0)) * 100);
}

function isValidPublicUrl(url) {
    return typeof url === 'string' && /^https?:\/\//i.test(url.trim());
}

function formatSourceHost(url) {
    if (!isValidPublicUrl(url)) return '';
    try {
        return new URL(url.trim()).hostname.replace(/^www\./i, '');
    } catch {
        return '';
    }
}

function humanizeSourceName(name) {
    if (!name) return 'Unnamed Source';
    const raw = String(name).trim();
    if (!raw.includes('_') || /\s/.test(raw)) return raw;
    const acronyms = new Set([
        'CT', 'NY', 'NYC', 'NYS', 'MA', 'FL', 'IL', 'VA', 'NC', 'MN', 'OH', 'MT', 'AR', 'WI', 'CO', 'VT', 'NJ', 'PA', 'DC', 'MD', 'MI', 'CA', 'GA',
        'SOS', 'SOTS', 'DOS', 'HPD', 'PLUTO', 'DOI', 'BHI', 'DCA', 'DBPR', 'OPA', 'LI', 'DLCP', 'DOB', 'DHCD', 'GIS', 'CAMA', 'NHPD', 'HUD', 'USDA',
        'OC', 'LLC', 'FDOR', 'NAL', 'VGIN', 'VCGI', 'MSDI', 'ORPTS', 'BSEED', 'DAH', 'ISD', 'SAM', 'DFI', 'SCC', 'LARA', 'IRS', 'REAC', 'FTA',
    ]);
    return raw
        .split('_')
        .filter(Boolean)
        .map((part) => (acronyms.has(part.toUpperCase()) ? part.toUpperCase() : part.charAt(0).toUpperCase() + part.slice(1).toLowerCase()))
        .join(' ');
}

function collectFeedLinks(dataset) {
    const out = [];
    const seen = new Set();
    const pushLink = (rawUrl, rawLabel) => {
        if (!isValidPublicUrl(rawUrl)) return;
        const url = rawUrl.trim();
        const dedupeKey = url.replace(/\/+$/, '').toLowerCase();
        if (seen.has(dedupeKey)) return;
        seen.add(dedupeKey);
        const host = formatSourceHost(url);
        const label = rawLabel ? humanizeSourceName(rawLabel) : (host || 'Public Data Source');
        out.push({ label, url, host });
    };

    if (Array.isArray(dataset?.sources)) {
        dataset.sources.forEach((s) => {
            if (s && typeof s === 'object') {
                pushLink(s.url, s.source || s.label);
            }
        });
    }
    pushLink(dataset?.source_url, null);
    return out;
}

function getLatestDate(rows) {
    let latest = null;
    rows.forEach((row) => {
        const candidates = [
            row.last_updated,
            ...(row.datasets || []).flatMap((d) => [d.last_refreshed_at, d.external_last_updated]),
        ];
        candidates.forEach((val) => {
            if (!val) return;
            const dt = new Date(val);
            if (!Number.isNaN(dt.getTime()) && (!latest || dt > latest)) latest = dt;
        });
    });
    return latest ? latest.toISOString() : null;
}

const FreshnessModal = ({ isOpen, onClose, activeDataset = null }) => {
    const currentAppDataset = useMemo(() => normalizeDatasetKey(activeDataset), [activeDataset]);

    // null = Overview Matrix; string key (e.g. 'CT', 'NY') = drilled-down jurisdiction detail
    const [selectedDataset, setSelectedDataset] = useState(null);
    const [matrixPayload, setMatrixPayload] = useState(null);
    const [detailPayload, setDetailPayload] = useState(null);
    const [loadingMatrix, setLoadingMatrix] = useState(true);
    const [loadingDetail, setLoadingDetail] = useState(false);
    const [error, setError] = useState(null);

    // Matrix filter & sort
    const [matrixSearch, setMatrixSearch] = useState('');
    const [matrixSortField, setMatrixSortField] = useState('default');
    const [matrixSortAsc, setMatrixSortAsc] = useState(true);

    // Detail filter, sort & pagination
    const [searchTerm, setSearchTerm] = useState('');
    const [sortField, setSortField] = useState('total_properties');
    const [sortAsc, setSortAsc] = useState(false);
    const [page, setPage] = useState(1);
    const [showPolicyDetails, setShowPolicyDetails] = useState(false);

    const detailCacheRef = useRef({});

    // Start on the Overview Matrix every time the modal opens
    useEffect(() => {
        if (isOpen) {
            setSelectedDataset(null);
            setMatrixSearch('');
            setSearchTerm('');
            setPage(1);
        }
    }, [isOpen]);

    // Escape key closes modal
    useEffect(() => {
        if (!isOpen) return undefined;
        const onKeyDown = (e) => {
            if (e.key === 'Escape') onClose?.();
        };
        document.addEventListener('keydown', onKeyDown);
        return () => document.removeEventListener('keydown', onKeyDown);
    }, [isOpen, onClose]);

    // 1. Fetch lightweight Jurisdiction x Feature Matrix immediately on open
    useEffect(() => {
        if (!isOpen) return undefined;
        if (matrixPayload?.available_datasets?.length) {
            setLoadingMatrix(false);
            return undefined;
        }
        const controller = new AbortController();
        setLoadingMatrix(true);
        setError(null);

        fetch('/api/completeness?summary_only=true', { signal: controller.signal })
            .then((res) => {
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                return res.json();
            })
            .then((resData) => {
                setMatrixPayload(resData);
                setError(null);
            })
            .catch((err) => {
                if (err?.name === 'AbortError') return;
                console.error('Failed to load completeness matrix:', err);
                setError('Failed to load data completeness overview.');
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoadingMatrix(false);
            });

        return () => controller.abort();
    }, [isOpen, matrixPayload]);

    // 2. Fetch ONE jurisdiction's detail only when drilled into (cached in memory)
    useEffect(() => {
        if (!isOpen || !selectedDataset) return undefined;
        setPage(1);
        setSearchTerm('');
        setShowPolicyDetails(false);

        const cached = detailCacheRef.current[selectedDataset];
        if (cached) {
            setDetailPayload(cached);
            setLoadingDetail(false);
            setError(null);
            return undefined;
        }

        const controller = new AbortController();
        setLoadingDetail(true);
        setError(null);

        fetch(`/api/completeness?dataset=${encodeURIComponent(selectedDataset)}`, { signal: controller.signal })
            .then((res) => {
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                return res.json();
            })
            .then((resData) => {
                detailCacheRef.current[selectedDataset] = resData;
                setDetailPayload(resData);
                if (Array.isArray(resData.available_datasets) && resData.available_datasets.length > 0 && !matrixPayload) {
                    setMatrixPayload(resData);
                }
                setError(null);
            })
            .catch((err) => {
                if (err?.name === 'AbortError') return;
                console.error('Failed to fetch jurisdiction completeness:', err);
                setError('Failed to load completeness details for this jurisdiction.');
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoadingDetail(false);
            });

        return () => controller.abort();
    }, [isOpen, selectedDataset, matrixPayload]);

    const availableDatasets = useMemo(
        () => matrixPayload?.available_datasets || detailPayload?.available_datasets || [],
        [matrixPayload, detailPayload]
    );

    const matrixRows = useMemo(() => {
        const byKey = new Map(availableDatasets.map((d) => [d.key, d]));
        const ordered = DATASET_ORDER.filter((k) => byKey.has(k));
        availableDatasets.forEach((d) => {
            if (!ordered.includes(d.key) && DATASET_META[d.key]) ordered.push(d.key);
        });
        const rows = ordered.map((key, idx) => {
            const d = byKey.get(key) || {};
            const meta = DATASET_META[key] || { label: key, subtitle: '', short: key };
            const features = d.features || {};
            return {
                key,
                orderIndex: idx,
                meta,
                total_properties: Number(d.total_properties || 0),
                locality_count: Number(d.locality_count || 0),
                feed_count: Number(d.feed_count || 0),
                latest_refresh: d.latest_refresh || null,
                features,
            };
        });

        const q = matrixSearch.trim().toLowerCase();
        const filtered = q
            ? rows.filter(
                  (r) =>
                      r.meta.label.toLowerCase().includes(q) ||
                      r.meta.subtitle.toLowerCase().includes(q) ||
                      r.key.toLowerCase().includes(q)
              )
            : rows;

        const corpRank = (mode) =>
            mode === 'live_auto' || mode === 'live_full'
                ? 3
                : mode === 'partial_live' || mode === 'live_partial'
                    ? 2
                    : mode
                        ? 1
                        : 0;

        filtered.sort((a, b) => {
            let va;
            let vb;
            if (matrixSortField === 'label') {
                va = a.meta.label.toLowerCase();
                vb = b.meta.label.toLowerCase();
            } else if (matrixSortField === 'total_properties') {
                va = a.total_properties;
                vb = b.total_properties;
            } else if (matrixSortField === 'corporate_mode') {
                va = corpRank(a.features.corporate_mode);
                vb = corpRank(b.features.corporate_mode);
            } else if (['rentals', 'code_enforcement', 'evictions', 'subsidies', 'tax_delinquency'].includes(matrixSortField)) {
                va = a.features[matrixSortField] ? 1 : 0;
                vb = b.features[matrixSortField] ? 1 : 0;
            } else if (matrixSortField === 'latest_refresh') {
                va = a.latest_refresh ? new Date(a.latest_refresh).getTime() : 0;
                vb = b.latest_refresh ? new Date(b.latest_refresh).getTime() : 0;
            } else {
                va = a.orderIndex;
                vb = b.orderIndex;
            }
            if (va < vb) return matrixSortAsc ? -1 : 1;
            if (va > vb) return matrixSortAsc ? 1 : -1;
            return a.orderIndex - b.orderIndex;
        });

        return filtered;
    }, [availableDatasets, matrixSearch, matrixSortField, matrixSortAsc]);

    const handleMatrixSort = (field) => {
        if (matrixSortField === field) {
            setMatrixSortAsc((v) => !v);
        } else {
            setMatrixSortField(field);
            setMatrixSortAsc(field === 'label');
        }
    };

    // Detail pane computed state
    const rawSources = useMemo(() => (Array.isArray(detailPayload?.sources) ? detailPayload.sources : []), [detailPayload]);

    const { localityRows, summaryRows, allFeeds } = useMemo(() => {
        const localities = [];
        const summaries = [];
        const feeds = [];
        rawSources.forEach((row) => {
            const isLocality = selectedDataset === 'CT' || row?.type === 'ma_town' || row?.type === 'locality_row';
            if (isLocality) {
                localities.push({
                    ...row,
                    displayName: row.municipality || 'Unknown locality',
                    total_properties: Number(row.total_properties || 0),
                    owner_pct: getPercent(row.metrics?.owner, row.total_properties),
                    coords_pct: Number(row.percentages?.coords ?? 0),
                    photos_pct: Number(row.percentages?.photos ?? 0),
                    details_pct: Number(row.percentages?.details ?? 0),
                    cards_pct: Number(row.percentages?.cama_links ?? 0),
                });
            } else {
                summaries.push({
                    ...row,
                    total_properties: Number(row.total_properties || 0),
                });
                if (Array.isArray(row.datasets)) {
                    row.datasets.forEach((ds) => feeds.push(ds));
                }
            }
        });
        return { localityRows: localities, summaryRows: summaries, allFeeds: feeds };
    }, [rawSources, selectedDataset]);

    const filteredLocalities = useMemo(() => {
        const q = searchTerm.trim().toLowerCase();
        const list = q
            ? localityRows.filter(
                  (r) =>
                      String(r.displayName || '').toLowerCase().includes(q) ||
                      String(r.status || '').toLowerCase().includes(q) ||
                      String(r.source_date || '').toLowerCase().includes(q)
              )
            : [...localityRows];

        list.sort((a, b) => {
            let va;
            let vb;
            if (sortField === 'municipality') {
                va = a.displayName.toLowerCase();
                vb = b.displayName.toLowerCase();
            } else if (sortField === 'last_updated') {
                va = a.last_updated ? new Date(a.last_updated).getTime() : 0;
                vb = b.last_updated ? new Date(b.last_updated).getTime() : 0;
            } else if (sortField === 'owner_pct') {
                va = a.owner_pct;
                vb = b.owner_pct;
            } else if (sortField === 'coords_pct') {
                va = a.coords_pct;
                vb = b.coords_pct;
            } else if (sortField === 'photos_pct') {
                va = a.photos_pct;
                vb = b.photos_pct;
            } else if (sortField === 'details_pct') {
                va = a.details_pct;
                vb = b.details_pct;
            } else if (sortField === 'cards_pct') {
                va = a.cards_pct;
                vb = b.cards_pct;
            } else {
                va = a.total_properties;
                vb = b.total_properties;
            }
            if (va < vb) return sortAsc ? -1 : 1;
            if (va > vb) return sortAsc ? 1 : -1;
            return 0;
        });
        return list;
    }, [localityRows, searchTerm, sortField, sortAsc]);

    const filteredFeeds = useMemo(() => {
        const q = searchTerm.trim().toLowerCase();
        if (!q) return allFeeds;
        return allFeeds.filter((d) => {
            const hay = [d.source_name, d.source_type, d.status, d.message].filter(Boolean).join(' ').toLowerCase();
            return hay.includes(q);
        });
    }, [allFeeds, searchTerm]);

    const totalPages = Math.max(1, Math.ceil(filteredLocalities.length / PAGE_SIZE));
    const safePage = Math.min(page, totalPages);
    const pagedLocalities = useMemo(
        () => filteredLocalities.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
        [filteredLocalities, safePage]
    );

    const detailKpis = useMemo(() => {
        const totalProps = summaryRows.length
            ? summaryRows.reduce((acc, r) => acc + r.total_properties, 0)
            : localityRows.reduce((acc, r) => acc + r.total_properties, 0);
        const latest = getLatestDate(rawSources);
        return { totalProps, latest };
    }, [summaryRows, localityRows, rawSources]);

    const handleDetailSort = (field) => {
        if (sortField === field) {
            setSortAsc((v) => !v);
        } else {
            setSortField(field);
            setSortAsc(field === 'municipality');
        }
        setPage(1);
    };

    const currentMeta = selectedDataset
        ? DATASET_META[selectedDataset] || { label: selectedDataset, subtitle: '', short: selectedDataset }
        : null;
    const systemFreshness = detailPayload?.system_freshness || matrixPayload?.system_freshness || {};
    const systemSourceUrls = detailPayload?.system_source_urls || matrixPayload?.system_source_urls || {};
    const corpSummary = detailPayload?.corporate_registry_summary || matrixPayload?.corporate_registry_summary || null;

    const primaryPortalUrl = useMemo(() => {
        if (!selectedDataset) return null;
        const fromSummary = summaryRows.find((r) => isValidPublicUrl(r.portal_url))?.portal_url;
        if (fromSummary) return fromSummary.trim();
        const fromMatrix = availableDatasets.find((d) => d.key === selectedDataset)?.portal_url;
        return isValidPublicUrl(fromMatrix) ? fromMatrix.trim() : null;
    }, [selectedDataset, summaryRows, availableDatasets]);

    const currentCorpPolicy = useMemo(() => {
        if (!selectedDataset || !corpSummary?.registries) return null;
        const mapState = { PHILADELPHIA: 'PA', BALTIMORE: 'MD', DETROIT: 'MI', ATLANTA: 'GA' };
        const code = mapState[selectedDataset] || selectedDataset;
        return corpSummary.registries.find((r) => String(r.state || '').toUpperCase() === code) || null;
    }, [corpSummary, selectedDataset]);

    const totalPlatformProperties = useMemo(
        () => availableDatasets.reduce((acc, d) => acc + Number(d.total_properties || 0), 0),
        [availableDatasets]
    );

    if (!isOpen) return null;

    return (
        <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="freshness-modal-title"
            className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/55 p-2 sm:p-4 backdrop-blur-xs"
            onClick={onClose}
        >
            <div
                className="flex w-full max-w-6xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl h-[min(88vh,860px)] overflow-hidden"
                onClick={(e) => e.stopPropagation()}
            >
                {/* Header */}
                <header className="flex items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 sm:px-6 py-3.5 shrink-0">
                    <div className="flex items-center gap-3 min-w-0">
                        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-slate-900 text-white">
                            <Database className="h-4.5 w-4.5" aria-hidden="true" />
                        </div>
                        <div className="min-w-0">
                            <h2 id="freshness-modal-title" className="text-lg sm:text-xl font-black tracking-tight text-slate-950 truncate">
                                Data Completeness
                            </h2>
                            <p className="text-xs font-medium text-slate-500 truncate">
                                {selectedDataset
                                    ? `${currentMeta.label} — source feeds, locality coverage & refresh dates`
                                    : `${availableDatasets.length || 21} jurisdictions · ${compactCount(totalPlatformProperties)} property rows · click any row to inspect`}
                            </p>
                        </div>
                    </div>

                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="Close Data Completeness dialog"
                        className="rounded-xl p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700 transition-colors cursor-pointer shrink-0"
                    >
                        <X className="h-5 w-5" aria-hidden="true" />
                    </button>
                </header>

                {/* Mobile Jurisdiction Picker (Overview Matrix or specific jurisdiction) */}
                <div className="md:hidden border-b border-slate-200 bg-slate-50 px-4 py-2.5 shrink-0">
                    <label htmlFor="mobile-completeness-jdx" className="sr-only">
                        Select view
                    </label>
                    <select
                        id="mobile-completeness-jdx"
                        value={selectedDataset || '__MATRIX__'}
                        onChange={(e) => {
                            const val = e.target.value;
                            setSelectedDataset(val === '__MATRIX__' ? null : val);
                        }}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm font-bold text-slate-800 focus:border-blue-500 focus:outline-none"
                    >
                        <option value="__MATRIX__">All Jurisdictions (Coverage Matrix)</option>
                        {matrixRows.map((r) => (
                            <option key={r.key} value={r.key}>
                                {r.meta.label} {r.total_properties > 0 ? `(${compactCount(r.total_properties)})` : ''}
                            </option>
                        ))}
                    </select>
                </div>

                {/* Main Split Pane */}
                <div className="flex flex-1 min-h-0 overflow-hidden">
                    {/* Desktop Left Sidebar */}
                    <aside
                        aria-label="Jurisdictions"
                        className="hidden md:flex w-56 shrink-0 flex-col border-r border-slate-200 bg-slate-50/70 overflow-y-auto p-2.5 gap-0.5"
                    >
                        <button
                            type="button"
                            onClick={() => setSelectedDataset(null)}
                            className={`mb-2 flex items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-bold transition-colors cursor-pointer ${
                                !selectedDataset
                                    ? 'bg-slate-900 text-white shadow-xs'
                                    : 'text-slate-700 hover:bg-slate-200/60'
                            }`}
                        >
                            <LayoutGrid className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                            <span>Coverage Matrix</span>
                        </button>

                        <div className="px-2.5 py-1 text-[10px] font-black uppercase tracking-wider text-slate-400">
                            Drill Down ({availableDatasets.length || 21})
                        </div>
                        {DATASET_ORDER.filter((k) => availableDatasets.length === 0 || availableDatasets.some((d) => d.key === k)).map((key) => {
                            const meta = DATASET_META[key] || { label: key };
                            const ds = availableDatasets.find((d) => d.key === key);
                            const active = selectedDataset === key;
                            return (
                                <button
                                    key={key}
                                    type="button"
                                    onClick={() => setSelectedDataset(key)}
                                    className={`flex items-center justify-between gap-2 rounded-xl px-3 py-1.5 text-left transition-colors cursor-pointer ${
                                        active
                                            ? 'bg-blue-600 text-white shadow-xs'
                                            : 'text-slate-700 hover:bg-slate-200/60'
                                    }`}
                                >
                                    <span className={`text-xs truncate ${active ? 'font-bold text-white' : 'font-semibold text-slate-800'}`}>
                                        {meta.label}
                                    </span>
                                    {ds?.total_properties > 0 && (
                                        <span className={`shrink-0 text-[10.5px] font-bold tabular-nums ${active ? 'text-blue-100' : 'text-slate-400'}`}>
                                            {compactCount(ds.total_properties)}
                                        </span>
                                    )}
                                </button>
                            );
                        })}
                    </aside>

                    {/* Right Pane: Either Overview Matrix OR Drilled-Down Jurisdiction Detail */}
                    <div className="flex-1 overflow-y-auto bg-slate-50/40 p-4 sm:p-5">
                        {!selectedDataset ? (
                            /* ========== OVERVIEW MATRIX VIEW ========== */
                            loadingMatrix ? (
                                <div
                                    role="status"
                                    aria-live="polite"
                                    className="flex min-h-[280px] flex-col items-center justify-center gap-3 rounded-2xl border border-slate-200 bg-white px-6 py-12 text-center"
                                >
                                    <RefreshCw className="h-8 w-8 animate-spin text-blue-600" aria-hidden="true" />
                                    <p className="text-sm font-black text-slate-900">Loading coverage matrix&hellip;</p>
                                </div>
                            ) : error ? (
                                <div className="rounded-2xl border border-rose-200 bg-white p-8 text-center text-rose-600">
                                    <AlertCircle className="mx-auto mb-3 h-10 w-10" aria-hidden="true" />
                                    <p className="text-sm font-bold">{error}</p>
                                </div>
                            ) : (
                                <div className="space-y-4">
                                    {/* Top bar: Search + Legend */}
                                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                                        <div className="relative w-full sm:w-72">
                                            <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400 pointer-events-none" aria-hidden="true" />
                                            <input
                                                type="search"
                                                value={matrixSearch}
                                                onChange={(e) => setMatrixSearch(e.target.value)}
                                                placeholder="Filter jurisdictions..."
                                                aria-label="Filter jurisdictions in matrix"
                                                className="w-full rounded-xl border border-slate-200 bg-white py-1.5 pl-8 pr-3 text-xs font-medium text-slate-800 placeholder:text-slate-400 focus:border-blue-400 focus:outline-none focus:ring-2 focus:ring-blue-500/15 [&::-webkit-search-cancel-button]:hidden"
                                            />
                                        </div>

                                        <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold text-slate-500">
                                            <span className="inline-flex items-center gap-1">
                                                <span className="h-2 w-2 rounded-full bg-emerald-500" /> Live Auto
                                            </span>
                                            <span className="inline-flex items-center gap-1">
                                                <span className="h-2 w-2 rounded-full bg-sky-500" /> Partial Live
                                            </span>
                                            <span className="inline-flex items-center gap-1">
                                                <span className="h-2 w-2 rounded-full bg-amber-500" /> Snapshot ({corpSummary?.snapshot_date || '2026-11-17'})
                                            </span>
                                        </div>
                                    </div>

                                    {/* Clean Jurisdiction x Feature Availability Matrix */}
                                    <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-2xs">
                                        <div className="overflow-x-auto">
                                            <table className="w-full text-left border-collapse">
                                                <thead>
                                                    <tr className="border-b border-slate-200 bg-slate-50/80 text-[10.5px] font-bold uppercase tracking-wider text-slate-500">
                                                        <SortableTh label="Jurisdiction" field="label" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} />
                                                        <SortableTh label="Properties" field="total_properties" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="right" />
                                                        <SortableTh label="Corp. Registry" field="corporate_mode" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="center" />
                                                        <SortableTh label="Rentals" field="rentals" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="center" />
                                                        <SortableTh label="Code" field="code_enforcement" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="center" />
                                                        <SortableTh label="Evictions" field="evictions" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="center" />
                                                        <SortableTh label="Subsidies" field="subsidies" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="center" />
                                                        <SortableTh label="Tax Delinq." field="tax_delinquency" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="center" />
                                                        <SortableTh label="Updated" field="latest_refresh" sortField={matrixSortField} sortAsc={matrixSortAsc} onSort={handleMatrixSort} align="right" />
                                                        <th className="w-8 px-2 py-2.5" aria-label="Inspect" />
                                                    </tr>
                                                </thead>
                                                <tbody className="divide-y divide-slate-100 text-xs">
                                                    {matrixRows.map((row) => {
                                                        const isCurrent = currentAppDataset === row.key;
                                                        return (
                                                            <tr
                                                                key={row.key}
                                                                onClick={() => setSelectedDataset(row.key)}
                                                                className={`group cursor-pointer transition-colors ${
                                                                    isCurrent
                                                                        ? 'bg-blue-50/50 hover:bg-blue-50'
                                                                        : 'hover:bg-slate-50'
                                                                }`}
                                                            >
                                                                <td className="px-3 py-2.5 whitespace-nowrap">
                                                                    <div className="flex items-center gap-2">
                                                                        <span className="font-bold text-slate-900 group-hover:text-blue-700">
                                                                            {row.meta.label}
                                                                        </span>
                                                                        {isCurrent && (
                                                                            <span className="rounded-full bg-blue-100 px-1.5 py-0.5 text-[9.5px] font-extrabold uppercase tracking-wider text-blue-700">
                                                                                Current
                                                                            </span>
                                                                        )}
                                                                    </div>
                                                                    <div className="text-[10.5px] font-medium text-slate-400">
                                                                        {row.meta.subtitle}
                                                                    </div>
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right font-bold tabular-nums text-slate-800 whitespace-nowrap">
                                                                    {compactCount(row.total_properties)}
                                                                </td>
                                                                <td className="px-3 py-2.5 text-center whitespace-nowrap">
                                                                    <CorpModeDot mode={row.features.corporate_mode} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-center">
                                                                    <FeatureCheck available={row.features.rentals} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-center">
                                                                    <FeatureCheck available={row.features.code_enforcement} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-center">
                                                                    <FeatureCheck available={row.features.evictions} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-center">
                                                                    <FeatureCheck available={row.features.subsidies} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-center">
                                                                    <FeatureCheck available={row.features.tax_delinquency} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right text-[11px] font-medium text-slate-500 whitespace-nowrap tabular-nums">
                                                                    {row.latest_refresh ? formatDateTime(row.latest_refresh) : '—'}
                                                                </td>
                                                                <td className="px-2 py-2.5 text-right">
                                                                    <ArrowRight className="h-3.5 w-3.5 text-slate-300 group-hover:text-blue-600 transition-colors" aria-hidden="true" />
                                                                </td>
                                                            </tr>
                                                        );
                                                    })}
                                                </tbody>
                                            </table>
                                        </div>
                                    </div>
                                </div>
                            )
                        ) : loadingDetail ? (
                            <div
                                role="status"
                                aria-live="polite"
                                className="flex min-h-[280px] flex-col items-center justify-center gap-3 rounded-2xl border border-slate-200 bg-white px-6 py-12 text-center"
                            >
                                <RefreshCw className="h-8 w-8 animate-spin text-blue-600" aria-hidden="true" />
                                <div>
                                    <p className="text-sm font-black text-slate-900">
                                        Loading {currentMeta.label} details&hellip;
                                    </p>
                                    <p className="mt-1 text-xs font-medium text-slate-500">
                                        Fetching source feeds and locality coverage.
                                    </p>
                                </div>
                            </div>
                        ) : error ? (
                            <div className="rounded-2xl border border-rose-200 bg-white p-8 text-center text-rose-600">
                                <AlertCircle className="mx-auto mb-3 h-10 w-10" aria-hidden="true" />
                                <p className="text-sm font-bold">{error}</p>
                            </div>
                        ) : (
                            /* ========== DRILLED-DOWN JURISDICTION DETAIL VIEW ========== */
                            <div className="space-y-5">
                                {/* Back to Matrix + Jurisdiction Title + Search */}
                                <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                                    <div className="flex items-center gap-2.5 min-w-0">
                                        <button
                                            type="button"
                                            onClick={() => setSelectedDataset(null)}
                                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 px-2.5 py-1.5 text-xs font-bold text-slate-600 hover:text-slate-900 transition-colors cursor-pointer shrink-0"
                                        >
                                            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                                            <span>Matrix</span>
                                        </button>
                                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                                            <MapPin className="h-4 w-4 text-blue-600 shrink-0" aria-hidden="true" />
                                            <h3 className="text-lg font-black text-slate-950 tracking-tight truncate">
                                                {currentMeta.label}
                                            </h3>
                                            {currentMeta.subtitle && (
                                                <span className="hidden sm:inline text-xs font-semibold text-slate-400 truncate">
                                                    &middot; {currentMeta.subtitle}
                                                </span>
                                            )}
                                            {primaryPortalUrl && (
                                                <a
                                                    href={primaryPortalUrl}
                                                    target="_blank"
                                                    rel="noopener noreferrer"
                                                    className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50/70 px-2.5 py-1 text-[11px] font-bold text-blue-700 hover:bg-blue-100 hover:text-blue-800 transition-colors shrink-0"
                                                >
                                                    <span>Public Portal</span>
                                                    <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
                                                    <span className="sr-only">
                                                        {' '}for {currentMeta.label} ({formatSourceHost(primaryPortalUrl)}, opens in new tab)
                                                    </span>
                                                </a>
                                            )}
                                        </div>
                                    </div>

                                    {(localityRows.length > 0 || allFeeds.length > 4) && (
                                        <div className="relative w-full sm:w-64">
                                            <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400 pointer-events-none" aria-hidden="true" />
                                            <input
                                                type="search"
                                                value={searchTerm}
                                                onChange={(e) => {
                                                    setSearchTerm(e.target.value);
                                                    setPage(1);
                                                }}
                                                placeholder={localityRows.length ? 'Filter towns / counties...' : 'Filter data feeds...'}
                                                aria-label="Filter sources in this jurisdiction"
                                                className="w-full rounded-xl border border-slate-200 bg-white py-1.5 pl-8 pr-3 text-xs font-medium text-slate-800 placeholder:text-slate-400 focus:border-blue-400 focus:outline-none focus:ring-2 focus:ring-blue-500/15 [&::-webkit-search-cancel-button]:hidden"
                                            />
                                        </div>
                                    )}
                                </div>

                                {/* 3 Clean KPI Cards */}
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                                    <KpiCard icon={Building2} label="Property Rows" value={formatCount(detailKpis.totalProps) || '0'} />
                                    <KpiCard
                                        icon={Layers}
                                        label={localityRows.length ? 'Localities Loaded' : 'Source Feeds'}
                                        value={
                                            localityRows.length
                                                ? `${localityRows.length.toLocaleString()}${allFeeds.length ? ` · ${allFeeds.length} feeds` : ''}`
                                                : String(allFeeds.length || rawSources.length)
                                        }
                                    />
                                    <KpiCard
                                        icon={Clock}
                                        label="Latest Refresh"
                                        value={detailKpis.latest ? formatDateTime(detailKpis.latest, true) : '—'}
                                    />
                                </div>

                                {/* Compact Corporate Registry Policy Strip */}
                                {currentCorpPolicy && (
                                    <div className="rounded-xl border border-slate-200 bg-white px-4 py-3">
                                        <div className="flex flex-wrap items-center justify-between gap-2">
                                            <div className="flex flex-wrap items-center gap-2 text-xs min-w-0">
                                                <span className="font-bold text-slate-700">Corporate Registry:</span>
                                                <PolicyBadge
                                                    mode={currentCorpPolicy.refresh_mode || currentCorpPolicy.mode}
                                                    snapshotDate={currentCorpPolicy.snapshot_date || corpSummary?.snapshot_date}
                                                />
                                                {isValidPublicUrl(currentCorpPolicy.source_url) ? (
                                                    <a
                                                        href={currentCorpPolicy.source_url.trim()}
                                                        target="_blank"
                                                        rel="noopener noreferrer"
                                                        className="inline-flex items-center gap-1 font-semibold text-blue-700 hover:text-blue-900 hover:underline min-w-0 max-w-full"
                                                    >
                                                        <span className="truncate">
                                                            {currentCorpPolicy.live_registry_name || currentCorpPolicy.source || currentCorpPolicy.label || 'State Registry'}
                                                        </span>
                                                        <ExternalLink className="h-3 w-3 shrink-0 opacity-65" aria-hidden="true" />
                                                        <span className="sr-only"> (opens in new tab)</span>
                                                    </a>
                                                ) : (
                                                    <span className="text-slate-500 truncate">
                                                        {currentCorpPolicy.live_registry_name || currentCorpPolicy.source || currentCorpPolicy.label}
                                                    </span>
                                                )}
                                            </div>
                                            {corpSummary?.registries?.length > 0 && (
                                                <button
                                                    type="button"
                                                    aria-expanded={showPolicyDetails}
                                                    onClick={() => setShowPolicyDetails((v) => !v)}
                                                    className="inline-flex items-center gap-1 text-[11px] font-bold text-blue-600 hover:text-blue-800 cursor-pointer shrink-0"
                                                >
                                                    <span>{showPolicyDetails ? 'Hide all states' : `All ${corpSummary.registries.length} registries`}</span>
                                                    <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showPolicyDetails ? 'rotate-180' : ''}`} aria-hidden="true" />
                                                </button>
                                            )}
                                        </div>
                                        {currentCorpPolicy.cadence && (
                                            <p className="mt-1.5 text-[11px] text-slate-500">
                                                {currentCorpPolicy.cadence}
                                                {currentCorpPolicy.coverage_note ? ` — ${currentCorpPolicy.coverage_note}` : ''}
                                            </p>
                                        )}
                                        {showPolicyDetails && corpSummary?.registries && (
                                            <div className="mt-3 pt-3 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[11px]">
                                                {corpSummary.registries.map((r) => (
                                                    <div key={r.state} className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5">
                                                        {isValidPublicUrl(r.source_url) ? (
                                                            <a
                                                                href={r.source_url.trim()}
                                                                target="_blank"
                                                                rel="noopener noreferrer"
                                                                className="inline-flex items-center gap-1 font-bold text-blue-700 hover:text-blue-900 hover:underline"
                                                            >
                                                                <span>{r.state}</span>
                                                                <ExternalLink className="h-3 w-3 opacity-55 shrink-0" aria-hidden="true" />
                                                                <span className="sr-only"> — {r.label} (opens in new tab)</span>
                                                            </a>
                                                        ) : (
                                                            <span className="font-bold text-slate-800">{r.state}</span>
                                                        )}
                                                        <PolicyBadge
                                                            mode={r.refresh_mode || r.mode}
                                                            snapshotDate={r.snapshot_date || corpSummary.snapshot_date}
                                                        />
                                                    </div>
                                                ))}
                                            </div>
                                        )}
                                    </div>
                                )}

                                {/* CT-Only System DB Freshness */}
                                {selectedDataset === 'CT' && (
                                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-xs">
                                        <MiniDatePill
                                            label="CT Principals DB"
                                            value={systemFreshness.principals_last_updated}
                                            href={systemSourceUrls.principals_last_updated}
                                        />
                                        <MiniDatePill
                                            label="CT Business DB"
                                            value={systemFreshness.businesses_last_updated}
                                            href={systemSourceUrls.businesses_last_updated}
                                        />
                                        <MiniDatePill
                                            label="Hartford Code"
                                            value={systemFreshness.hartford_ce_last_updated}
                                            href={systemSourceUrls.hartford_ce_last_updated}
                                        />
                                    </div>
                                )}

                                {/* Clean 2-Column Source Feeds Grid */}
                                {filteredFeeds.length > 0 && (
                                    <section>
                                        <h4 className="mb-2.5 text-xs font-black uppercase tracking-wider text-slate-500">
                                            Loaded Data Feeds ({filteredFeeds.length})
                                        </h4>
                                        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                                            {filteredFeeds.map((ds, idx) => (
                                                <FeedCard key={`${ds.source_name || 'feed'}-${idx}`} dataset={ds} />
                                            ))}
                                        </div>
                                    </section>
                                )}

                                {/* Clean Paginated Localities Table */}
                                {localityRows.length > 0 && (
                                    <section className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-2xs">
                                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3 bg-slate-50/70">
                                            <h4 className="text-xs font-black uppercase tracking-wider text-slate-600">
                                                Localities ({filteredLocalities.length.toLocaleString()})
                                            </h4>
                                            {totalPages > 1 && (
                                                <span className="text-xs font-semibold text-slate-400">
                                                    Showing {(safePage - 1) * PAGE_SIZE + 1}–{Math.min(safePage * PAGE_SIZE, filteredLocalities.length)} of {filteredLocalities.length.toLocaleString()}
                                                </span>
                                            )}
                                        </div>

                                        {pagedLocalities.length === 0 ? (
                                            <div className="p-8 text-center text-xs font-medium text-slate-400">
                                                No matching towns or counties.
                                            </div>
                                        ) : (
                                            <div className="overflow-x-auto">
                                                <table className="w-full text-left border-collapse">
                                                    <thead>
                                                        <tr className="border-b border-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-400 bg-white">
                                                            <SortableTh label="Locality" field="municipality" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} />
                                                            <SortableTh label="Properties" field="total_properties" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} align="right" />
                                                            <SortableTh label="Owner" field="owner_pct" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} align="right" />
                                                            <SortableTh label="Map" field="coords_pct" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} align="right" />
                                                            <SortableTh label="Photos" field="photos_pct" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} align="right" />
                                                            <SortableTh label="Details" field="details_pct" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} align="right" />
                                                            <SortableTh label="Cards" field="cards_pct" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} align="right" />
                                                            <SortableTh label="Refreshed" field="last_updated" sortField={sortField} sortAsc={sortAsc} onSort={handleDetailSort} />
                                                            <th className="px-3 py-2.5 text-right">Status</th>
                                                        </tr>
                                                    </thead>
                                                    <tbody className="divide-y divide-slate-100 text-xs">
                                                        {pagedLocalities.map((row) => (
                                                            <tr key={`${selectedDataset}-${row.displayName}`} className="hover:bg-slate-50/80 transition-colors">
                                                                <td className="px-3 py-2.5 font-bold text-slate-900 whitespace-nowrap">
                                                                    {isValidPublicUrl(row.portal_url) ? (
                                                                        <a
                                                                            href={row.portal_url.trim()}
                                                                            target="_blank"
                                                                            rel="noopener noreferrer"
                                                                            className="inline-flex items-center gap-1 text-blue-700 hover:underline"
                                                                        >
                                                                            <span>{row.displayName}</span>
                                                                            <ExternalLink className="h-3 w-3 opacity-45 shrink-0" aria-hidden="true" />
                                                                            <span className="sr-only"> public data portal (opens in new tab)</span>
                                                                        </a>
                                                                    ) : (
                                                                        row.displayName
                                                                    )}
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right font-semibold tabular-nums text-slate-700 whitespace-nowrap">
                                                                    {row.total_properties.toLocaleString()}
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right whitespace-nowrap">
                                                                    <PctPill value={row.owner_pct} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right whitespace-nowrap">
                                                                    <PctPill value={row.coords_pct} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right whitespace-nowrap">
                                                                    <PctPill value={row.photos_pct} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right whitespace-nowrap">
                                                                    <PctPill value={row.details_pct} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right whitespace-nowrap">
                                                                    <PctPill value={row.cards_pct} />
                                                                </td>
                                                                <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">
                                                                    {row.last_updated ? formatDateTime(row.last_updated) : '—'}
                                                                </td>
                                                                <td className="px-3 py-2.5 text-right whitespace-nowrap">
                                                                    <StatusBadge status={row.status || 'unknown'} />
                                                                </td>
                                                            </tr>
                                                        ))}
                                                    </tbody>
                                                </table>
                                            </div>
                                        )}

                                        {totalPages > 1 && (
                                            <div className="flex items-center justify-between border-t border-slate-100 bg-slate-50/70 px-4 py-2.5 text-xs">
                                                <button
                                                    type="button"
                                                    disabled={safePage <= 1}
                                                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                                                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                                                >
                                                    <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                                                    Prev
                                                </button>
                                                <span className="font-semibold text-slate-500 tabular-nums">
                                                    Page {safePage} of {totalPages}
                                                </span>
                                                <button
                                                    type="button"
                                                    disabled={safePage >= totalPages}
                                                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                                                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                                                >
                                                    Next
                                                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                                                </button>
                                            </div>
                                        )}
                                    </section>
                                )}

                                {filteredFeeds.length === 0 && localityRows.length === 0 && (
                                    <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-xs font-medium text-slate-400">
                                        No completeness rows recorded for {currentMeta.label}.
                                    </div>
                                )}
                            </div>
                        )}
                    </div>
                </div>

                {/* Footer */}
                <footer className="flex items-center justify-between border-t border-slate-200 bg-white px-4 sm:px-6 py-2.5 text-[11px] font-medium text-slate-400 shrink-0">
                    <span>Completeness cache refreshes hourly in the background.</span>
                    <span>{selectedDataset ? `Inspecting ${currentMeta.label}` : 'Click any jurisdiction to drill down'}</span>
                </footer>
            </div>
        </div>
    );
};

function FeatureCheck({ available }) {
    if (available) {
        return (
            <span
                className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-emerald-50 text-emerald-600"
                title="Loaded"
                aria-label="Available"
            >
                <Check className="h-3.5 w-3.5 stroke-[2.75]" aria-hidden="true" />
            </span>
        );
    }
    return (
        <span className="inline-flex h-5 w-5 items-center justify-center text-slate-300" title="Not loaded" aria-label="Not available">
            <Minus className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
    );
}

function CorpModeDot({ mode }) {
    if (mode === 'live_auto' || mode === 'live_full') {
        return (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[10.5px] font-bold text-emerald-700">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                Live
            </span>
        );
    }
    if (mode === 'partial_live' || mode === 'live_partial') {
        return (
            <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 border border-sky-200 px-2 py-0.5 text-[10.5px] font-bold text-sky-700">
                <span className="h-1.5 w-1.5 rounded-full bg-sky-500" />
                Partial
            </span>
        );
    }
    if (mode) {
        return (
            <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 border border-amber-200 px-2 py-0.5 text-[10.5px] font-bold text-amber-800">
                <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                Snapshot
            </span>
        );
    }
    return <span className="text-slate-300">—</span>;
}

function KpiCard({ icon: Icon, label, value }) {
    return (
        <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-3 shadow-2xs">
            <div className="flex items-center gap-1.5 text-[10.5px] font-bold uppercase tracking-wider text-slate-400">
                <Icon className="h-3.5 w-3.5 text-slate-400 shrink-0" aria-hidden="true" />
                <span>{label}</span>
            </div>
            <div className="mt-1 text-base sm:text-lg font-black text-slate-950 tabular-nums truncate">
                {value}
            </div>
        </div>
    );
}

function MiniDatePill({ label, value, href }) {
    return (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2">
            {isValidPublicUrl(href) ? (
                <a
                    href={href.trim()}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 font-bold text-blue-700 hover:text-blue-900 hover:underline"
                >
                    <span>{label}</span>
                    <ExternalLink className="h-3 w-3 opacity-55 shrink-0" aria-hidden="true" />
                    <span className="sr-only"> public data source (opens in new tab)</span>
                </a>
            ) : (
                <span className="font-bold text-slate-500">{label}</span>
            )}
            <span className="font-semibold text-slate-800 tabular-nums">
                {value ? formatDateTime(value, true) : '—'}
            </span>
        </div>
    );
}

function SortableTh({ label, field, sortField, sortAsc, onSort, align = 'left' }) {
    const active = sortField === field;
    const justify = align === 'right' ? 'justify-end' : align === 'center' ? 'justify-center' : 'justify-start';
    const textAlign = align === 'right' ? 'text-right' : align === 'center' ? 'text-center' : 'text-left';
    return (
        <th className={`px-3 py-2.5 whitespace-nowrap ${textAlign}`}>
            <button
                type="button"
                onClick={() => onSort(field)}
                className={`inline-flex items-center gap-1 uppercase tracking-wider cursor-pointer transition-colors ${justify} ${
                    active ? 'text-blue-700 font-black' : 'text-slate-500 hover:text-slate-800 font-bold'
                }`}
            >
                <span>{label}</span>
                {active && (sortAsc ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
            </button>
        </th>
    );
}

function PctPill({ value }) {
    const n = Number(value || 0);
    const tone =
        n >= 90
            ? 'text-emerald-700 bg-emerald-50'
            : n >= 50
                ? 'text-amber-700 bg-amber-50'
                : n > 0
                    ? 'text-rose-700 bg-rose-50'
                    : 'text-slate-400 bg-slate-50';
    return (
        <span className={`inline-block rounded-md px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${tone}`}>
            {n}%
        </span>
    );
}

function PolicyBadge({ mode, snapshotDate }) {
    if (mode === 'live_full' || mode === 'live_auto') {
        return (
            <span className="inline-flex items-center rounded-md bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[10.5px] font-bold text-emerald-800">
                Live Auto-Refresh
            </span>
        );
    }
    if (mode === 'live_partial' || mode === 'partial_live') {
        return (
            <span className="inline-flex items-center rounded-md bg-sky-50 border border-sky-200 px-2 py-0.5 text-[10.5px] font-bold text-sky-800">
                Partial Live (Entities Live)
            </span>
        );
    }
    return (
        <span className="inline-flex items-center rounded-md bg-amber-50 border border-amber-200 px-2 py-0.5 text-[10.5px] font-bold text-amber-800">
            Frozen Snapshot ({snapshotDate || '2026-11-17'})
        </span>
    );
}

function StatusBadge({ status }) {
    const s = String(status || 'unknown').toLowerCase();
    let cls = 'bg-slate-100 text-slate-600';
    let label = s.replace(/_/g, ' ');
    let Icon = null;
    if (s === 'success' || s === 'complete') {
        cls = 'bg-emerald-50 text-emerald-700';
        Icon = CheckCircle;
    } else if (s === 'partial_live') {
        cls = 'bg-sky-50 text-sky-700';
        Icon = CheckCircle;
    } else if (s === 'running') {
        cls = 'bg-blue-50 text-blue-700';
        Icon = RefreshCw;
    } else if (s === 'failed' || s === 'failure' || s === 'error') {
        cls = 'bg-rose-50 text-rose-700';
        Icon = ShieldAlert;
    } else if (s === 'interrupted' || s === 'snapshot_frozen') {
        cls = 'bg-amber-50 text-amber-800';
        Icon = AlertCircle;
    }
    return (
        <span className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10.5px] font-bold capitalize ${cls}`}>
            {Icon && <Icon className={`h-3 w-3 ${s === 'running' ? 'animate-spin' : ''}`} aria-hidden="true" />}
            <span>{label}</span>
        </span>
    );
}

function FeedCard({ dataset }) {
    const [expandedSources, setExpandedSources] = useState(false);
    const details = dataset.details || {};
    const stats = [
        ['Properties', dataset.properties_count || details.properties_count || details.properties_loaded || details.deduped_buildings],
        ['Companies', details.companies_count],
        ['Officers', details.officers_count],
        ['Parcels Linked', details.parcels_enriched || details.oc_matched_parcels],
        ['Subsidized', dataset.matched_properties || details.matched_properties],
        ['Violations', details.open_violations],
        ['Evictions', details.evictions_total],
        ['Registrations', details.registrations || details.active_licenses || details.active_registrations],
        ['Networks', details.networks || details.networks_count],
    ].filter(([, val]) => Number(val) > 0);

    const refreshed = dataset.last_refreshed_at ? formatDateTime(dataset.last_refreshed_at) : null;
    const extDate = dataset.external_last_updated ? formatDateTime(dataset.external_last_updated) : null;
    const links = useMemo(() => collectFeedLinks(dataset), [dataset]);
    const feedTitle = humanizeSourceName(dataset.source_name);
    const visibleLinks = expandedSources ? links : links.slice(0, 3);

    return (
        <article className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs flex flex-col justify-between gap-2.5">
            <div className="space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                        <h5 className="text-xs font-extrabold text-slate-900 leading-snug break-words">
                            {feedTitle}
                        </h5>
                        <p className="mt-0.5 text-[11px] font-medium text-slate-400">
                            {extDate ? `Source ${extDate}` : null}
                            {extDate && refreshed ? ' · ' : null}
                            {refreshed ? `Refreshed ${refreshed}` : null}
                            {!extDate && !refreshed ? (dataset.source_type || 'Public feed') : null}
                        </p>
                    </div>
                    <StatusBadge status={dataset.status || 'success'} />
                </div>

                {stats.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                        {stats.map(([label, val]) => (
                            <span
                                key={label}
                                className="inline-flex items-center gap-1 rounded-lg bg-slate-50 border border-slate-200/80 px-2 py-0.5 text-[11px]"
                            >
                                <span className="font-medium text-slate-500">{label}:</span>
                                <span className="font-bold text-slate-800 tabular-nums">{Number(val).toLocaleString()}</span>
                            </span>
                        ))}
                    </div>
                )}
            </div>

            {links.length > 0 && (
                <div className="border-t border-slate-100 pt-2 text-[11px]">
                    {links.length === 1 ? (
                        <a
                            href={links[0].url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1.5 font-semibold text-blue-700 hover:text-blue-900 hover:underline max-w-full"
                        >
                            <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
                            <span className="truncate">{links[0].label}</span>
                            {links[0].host && links[0].label.toLowerCase() !== links[0].host.toLowerCase() && (
                                <span className="text-[10.5px] font-medium text-slate-400 shrink-0">
                                    ({links[0].host})
                                </span>
                            )}
                            <span className="sr-only">
                                {' '}— public data source for {feedTitle} (opens in new tab)
                            </span>
                        </a>
                    ) : (
                        <div className="space-y-1">
                            <ul className="space-y-1">
                                {visibleLinks.map((item) => (
                                    <li key={item.url} className="min-w-0">
                                        <a
                                            href={item.url}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="inline-flex items-center gap-1.5 font-semibold text-blue-700 hover:text-blue-900 hover:underline max-w-full"
                                        >
                                            <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
                                            <span className="truncate">{item.label}</span>
                                            <span className="sr-only">
                                                {' '}— public data source for {feedTitle} (opens in new tab)
                                            </span>
                                        </a>
                                    </li>
                                ))}
                            </ul>
                            {links.length > 3 && (
                                <button
                                    type="button"
                                    aria-expanded={expandedSources}
                                    onClick={() => setExpandedSources((v) => !v)}
                                    className="inline-flex items-center gap-1 pt-0.5 text-[10.5px] font-bold text-slate-500 hover:text-blue-700 cursor-pointer"
                                >
                                    <span>
                                        {expandedSources ? 'Show fewer sources' : `+${links.length - 3} more sources`}
                                    </span>
                                </button>
                            )}
                        </div>
                    )}
                </div>
            )}
        </article>
    );
}

export default FreshnessModal;
