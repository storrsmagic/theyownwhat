import { useState, useEffect, useRef, useId } from 'react';
import { X, MessageSquare, Send, Search, Check, Link, Unlink, FileQuestion, HelpCircle, ArrowRight, ArrowLeft, Briefcase, User, MapPin, Sparkles, CheckCircle2 } from 'lucide-react';

const EMAIL_STORAGE_KEY = 'tow_feedback_email';

const DEFAULT_CONFIRMATION_MESSAGE =
    "If our constantly-improving automated system has enough information from your feedback request, " +
    "the changes will be made automatically and you'll receive an email (if provided — optional) " +
    "that describes what changed (or why nothing was changed) and asks whether you now think it's fixed or not.";

const SearchInput = ({
    label,
    value,
    fieldName,
    placeholder,
    activeSearchField,
    setActiveSearchField,
    searchTerm,
    handleSearch,
    searchResults,
    searching,
    selectEntity,
    onClear,
}) => {
    const containerRef = useRef(null);

    useEffect(() => {
        const handleClickOutside = (e) => {
            if (containerRef.current && !containerRef.current.contains(e.target)) {
                if (activeSearchField === fieldName) {
                    setActiveSearchField(null);
                }
            }
        };
        document.addEventListener('mousedown', handleClickOutside);
        return () => document.removeEventListener('mousedown', handleClickOutside);
    }, [activeSearchField, fieldName, setActiveSearchField]);

    const typeConfig = {
        'Business': { icon: Briefcase, color: 'text-blue-600', bg: 'bg-blue-50', badge: 'bg-blue-100 text-blue-800' },
        'Business Principal': { icon: User, color: 'text-indigo-600', bg: 'bg-indigo-50', badge: 'bg-indigo-100 text-indigo-800' },
        'Property Owner': { icon: User, color: 'text-emerald-600', bg: 'bg-emerald-50', badge: 'bg-emerald-100 text-emerald-800' },
        'Address': { icon: MapPin, color: 'text-rose-600', bg: 'bg-rose-50', badge: 'bg-rose-100 text-rose-800' },
        'Ownership Network': { icon: Link, color: 'text-purple-600', bg: 'bg-purple-50', badge: 'bg-purple-100 text-purple-800' },
    };

    return (
        <div className="mb-3.5 relative" ref={containerRef}>
            <span className="block text-xs font-bold text-slate-600 uppercase tracking-wide mb-1.5">{label}</span>

            {value ? (
                <div className="flex items-center justify-between p-3 bg-blue-50 border border-blue-200 rounded-lg text-blue-900">
                    <div className="flex items-center gap-2 overflow-hidden">
                        <Check className="w-4 h-4 text-blue-600 shrink-0" aria-hidden="true" />
                        <span className="font-medium truncate text-sm">{value.name || value.label || value.title}</span>
                        <span className="text-xs opacity-70 border-l border-blue-200 pl-2 ml-1 shrink-0">{value.type}</span>
                    </div>
                    <button
                        type="button"
                        onClick={onClear}
                        aria-label={`Remove ${label}`}
                        className="p-1.5 hover:bg-blue-100 rounded-full transition-colors cursor-pointer"
                    >
                        <X className="w-4 h-4" aria-hidden="true" />
                    </button>
                </div>
            ) : (
                <div className="relative">
                    {activeSearchField === fieldName ? (
                        <>
                            <Search className="absolute left-3 top-3 w-4 h-4 text-blue-500 z-10" aria-hidden="true" />
                            <input
                                autoFocus
                                type="search"
                                value={searchTerm}
                                onChange={e => handleSearch(e.target.value)}
                                placeholder="Search by business, owner, address, or network..."
                                className="w-full pl-9 pr-9 py-2.5 border border-blue-500 ring-2 ring-blue-100 rounded-lg text-base sm:text-sm bg-white outline-none transition-all"
                            />
                            <button
                                type="button"
                                onClick={() => setActiveSearchField(null)}
                                aria-label="Close entity search"
                                className="absolute right-2.5 top-2.5 p-1 text-slate-400 hover:text-slate-600 z-10 cursor-pointer"
                            >
                                <X className="w-4 h-4" aria-hidden="true" />
                            </button>

                            {(searchResults.length > 0 || searching) && (
                                <div className="absolute top-full left-0 right-0 mt-1 bg-white border border-slate-200 rounded-xl shadow-2xl max-h-60 overflow-y-auto z-[300]">
                                    {searching && <div className="p-4 text-xs text-center text-slate-400 font-medium">Searching across all jurisdictions...</div>}
                                    {!searching && searchResults.length === 0 && (
                                        <div className="p-4 text-xs text-center text-slate-400 font-medium">No matching entities found.</div>
                                    )}
                                    {searchResults.map((res, idx) => {
                                        const config = typeConfig[res.type] || { icon: Search, color: 'text-slate-400', bg: 'bg-slate-50', badge: 'bg-slate-100 text-slate-600' };
                                        const IconComp = config.icon;
                                        return (
                                            <button
                                                type="button"
                                                key={res.id || `${res.name}-${idx}`}
                                                onMouseDown={(e) => {
                                                    e.preventDefault();
                                                    selectEntity(res);
                                                }}
                                                onClick={() => selectEntity(res)}
                                                className="w-full text-left p-3 hover:bg-blue-50/70 cursor-pointer flex items-center justify-between border-b border-slate-100 last:border-0 transition-colors"
                                            >
                                                <div className="flex items-center gap-3 truncate pr-2">
                                                    <div className={`p-2 rounded-lg ${config.bg} ${config.color} shrink-0`}>
                                                        <IconComp className="w-4 h-4" aria-hidden="true" />
                                                    </div>
                                                    <div className="truncate">
                                                        <div className="text-sm font-semibold text-slate-900 truncate">{res.name || res.label}</div>
                                                        <div className="text-xs text-slate-500 truncate">{res.context || res.type}</div>
                                                    </div>
                                                </div>
                                                <div className="flex items-center gap-1.5 shrink-0">
                                                    {res.type && (
                                                        <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${config.badge}`}>{res.type}</span>
                                                    )}
                                                    {res._source === 'nyc' && (
                                                        <span className="text-[9px] font-black px-1.5 py-0.5 rounded bg-violet-100 text-violet-700">NYC</span>
                                                    )}
                                                </div>
                                            </button>
                                        );
                                    })}
                                </div>
                            )}
                        </>
                    ) : (
                        <button
                            type="button"
                            onClick={() => { setActiveSearchField(fieldName); handleSearch(''); }}
                            className="w-full pl-9 pr-4 py-2.5 border border-slate-300 rounded-lg text-base sm:text-sm bg-white text-slate-500 text-left cursor-text hover:border-slate-400 transition-all flex items-center relative"
                        >
                            <Search className="absolute left-3 w-4 h-4 text-slate-400" aria-hidden="true" />
                            <span className="truncate">{placeholder}</span>
                        </button>
                    )}
                </div>
            )}
        </div>
    );
};

const FeedbackModal = ({ isOpen, onClose, initialEntity = null, activeState = null }) => {
    const dialogRef = useRef(null);
    const pressedOutsideRef = useRef(false);
    const descInputRef = useRef(null);
    const urlInputRef = useRef(null);
    const emailInputRef = useRef(null);

    const titleId = useId();
    const descHintId = useId();
    const descErrorId = useId();
    const urlHintId = useId();
    const urlErrorId = useId();
    const emailHintId = useId();
    const emailErrorId = useId();

    // Flow state: 'menu' | 'link' | 'unlink' | 'correction' | 'missing' | 'other'
    const [flow, setFlow] = useState('menu');

    // Form Data
    const [description, setDescription] = useState('');
    const [evidenceUrl, setEvidenceUrl] = useState('');
    const [reviewerEmail, setReviewerEmail] = useState(() => {
        try {
            return window.localStorage.getItem(EMAIL_STORAGE_KEY) || '';
        } catch {
            return '';
        }
    });
    const [honeypot, setHoneypot] = useState('');
    const [touched, setTouched] = useState({ desc: false, url: false, email: false });
    const [entityA, setEntityA] = useState(null);
    const [entityB, setEntityB] = useState(null);

    // Search State
    const [activeSearchField, setActiveSearchField] = useState(null);
    const [searchTerm, setSearchTerm] = useState('');
    const [searchResults, setSearchResults] = useState([]);
    const [searching, setSearching] = useState(false);

    // Submission State
    const [submitting, setSubmitting] = useState(false);
    const [submitError, setSubmitError] = useState('');
    const [submitSuccess, setSubmitSuccess] = useState(null);

    const resetState = () => {
        setFlow('menu');
        setDescription('');
        setEvidenceUrl('');
        setHoneypot('');
        setTouched({ desc: false, url: false, email: false });
        setEntityA(null);
        setEntityB(null);
        setSearchTerm('');
        setSearchResults([]);
        setSubmitError('');
        setSubmitSuccess(null);
        setSubmitting(false);
        setActiveSearchField(null);
    };

    useEffect(() => {
        const dialog = dialogRef.current;
        if (!dialog) return;
        if (isOpen) {
            resetState();
            if (initialEntity) {
                setEntityA(initialEntity);
            }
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
    }, [isOpen, initialEntity]);

    const handleClose = () => {
        const dialog = dialogRef.current;
        if (dialog) dialog.returnValue = '';
        onClose();
    };

    // Light-dismiss fallback for browsers without native <dialog closedby="any"> (e.g. Safari)
    const isOutsideDialogBox = (event, dialog) => {
        const rect = dialog.getBoundingClientRect();
        return (
            event.clientX < rect.left ||
            event.clientX > rect.right ||
            event.clientY < rect.top ||
            event.clientY > rect.bottom
        );
    };

    const handlePointerDown = (event) => {
        if ('closedBy' in HTMLDialogElement.prototype) return;
        const dialog = dialogRef.current;
        if (!dialog) return;
        pressedOutsideRef.current = isOutsideDialogBox(event, dialog);
    };

    const handlePointerUp = (event) => {
        if ('closedBy' in HTMLDialogElement.prototype) return;
        const dialog = dialogRef.current;
        if (!dialog) return;
        if (pressedOutsideRef.current && isOutsideDialogBox(event, dialog)) {
            dialog.close();
        }
        pressedOutsideRef.current = false;
    };

    const handleSearch = async (term) => {
        setSearchTerm(term);
        if (!term || term.length < 2) { setSearchResults([]); return; }
        setSearching(true);
        try {
            let url = `/api/autocomplete?q=${encodeURIComponent(term)}&type=all`;
            if (activeState) {
                url += `&state=${encodeURIComponent(activeState)}`;
            }
            const res = await fetch(url);
            if (res.ok) {
                const data = await res.json();
                const mapped = data.map(item => ({
                    id: item.id || item.value || item.name,
                    name: item.label || item.name || item.value,
                    type: item.type || 'Entity',
                    context: item.context || '',
                    jurisdiction: item.jurisdiction || activeState || 'CT',
                    ...item
                }));
                setSearchResults(mapped);
            } else {
                setSearchResults([]);
            }
        } catch (e) {
            console.error('Feedback autocomplete search failed', e);
            setSearchResults([]);
        } finally {
            setSearching(false);
        }
    };

    const selectEntity = (entity) => {
        if (activeSearchField === 'A' || activeSearchField === 'single') {
            setEntityA(entity);
        } else if (activeSearchField === 'B') {
            setEntityB(entity);
        }
        setSearchTerm('');
        setSearchResults([]);
        setActiveSearchField(null);
    };

    const descTrimmed = description.trim();
    const urlTrimmed = evidenceUrl.trim();
    const emailTrimmed = reviewerEmail.trim();

    const descValid = descTrimmed.length >= 6;
    const urlValid = !urlTrimmed || /^https?:\/\/.+/i.test(urlTrimmed);
    const emailValid = !emailTrimmed || /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(emailTrimmed);

    const descInvalid = touched.desc && !descValid;
    const urlInvalid = touched.url && !urlValid;
    const emailInvalid = touched.email && !emailValid;

    const handleEmailChange = (val) => {
        setReviewerEmail(val);
        try {
            if (val.trim()) window.localStorage.setItem(EMAIL_STORAGE_KEY, val.trim());
            else window.localStorage.removeItem(EMAIL_STORAGE_KEY);
        } catch {
            // ignore storage errors
        }
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        setSubmitError('');
        setTouched({ desc: true, url: true, email: true });

        if (!descValid) {
            descInputRef.current?.focus();
            return;
        }
        if (!urlValid) {
            urlInputRef.current?.focus();
            return;
        }
        if (!emailValid) {
            emailInputRef.current?.focus();
            return;
        }

        setSubmitting(true);

        let reportType = 'other';
        let entities = [];
        if (flow === 'link') {
            reportType = 'link_request';
            if (entityA) entities.push(entityA);
            if (entityB) entities.push(entityB);
        } else if (flow === 'unlink') {
            reportType = 'unlink_request';
            if (entityA) entities.push(entityA);
            if (entityB) entities.push(entityB);
        } else if (flow === 'correction') {
            reportType = 'data_correction';
            if (entityA) entities.push(entityA);
        } else if (flow === 'missing') {
            reportType = 'missing_data';
        }

        try {
            const res = await fetch('/api/feedback', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    report_type: reportType,
                    description: descTrimmed,
                    related_entities: entities,
                    reviewer_email: emailTrimmed,
                    evidence_url: urlTrimmed,
                    page_url: typeof window !== 'undefined' ? window.location.href : '',
                    jurisdiction: activeState || '',
                    website: honeypot,
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                throw new Error(data.detail || 'Submission failed. Please try again.');
            }
            setSubmitSuccess({
                id: data.id,
                message: data.message || DEFAULT_CONFIRMATION_MESSAGE,
                hasEmail: Boolean(emailTrimmed),
            });
        } catch (err) {
            setSubmitError(err?.message || 'Failed to submit report. Please try again.');
        } finally {
            setSubmitting(false);
        }
    };

    const flowTitle = {
        menu: 'Send Feedback',
        link: 'Report Missing Connection',
        unlink: 'Report Incorrect Connection',
        correction: 'Report Incorrect Information',
        missing: 'Report Missing Data',
        other: 'General Feedback',
    }[flow] || 'Send Feedback';

    return (
        <dialog
            ref={dialogRef}
            closedby="any"
            aria-labelledby={titleId}
            onClose={handleClose}
            onPointerDown={handlePointerDown}
            onPointerUp={handlePointerUp}
            className="reviewer-report-dialog m-auto w-[min(94vw,34rem)] max-h-[90dvh] rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-2xl overflow-y-auto"
        >
            {isOpen && (
                <div className="flex flex-col">
                    {/* Header */}
                    <div className="sticky top-0 z-10 px-5 py-3.5 border-b border-slate-200 flex justify-between items-center bg-slate-50/95 backdrop-blur-xs">
                        <h1 id={titleId} className="text-base font-extrabold text-slate-900 flex items-center gap-2">
                            {flow === 'menu' && <MessageSquare className="w-5 h-5 text-slate-600" aria-hidden="true" />}
                            {flow === 'link' && <Link className="w-5 h-5 text-blue-600" aria-hidden="true" />}
                            {flow === 'unlink' && <Unlink className="w-5 h-5 text-orange-600" aria-hidden="true" />}
                            {flow === 'correction' && <FileQuestion className="w-5 h-5 text-amber-600" aria-hidden="true" />}
                            {flow === 'missing' && <HelpCircle className="w-5 h-5 text-purple-600" aria-hidden="true" />}
                            {flow === 'other' && <MessageSquare className="w-5 h-5 text-slate-600" aria-hidden="true" />}
                            <span>{flowTitle}</span>
                        </h1>
                        <button
                            type="button"
                            onClick={() => dialogRef.current?.close()}
                            aria-label="Close feedback dialog"
                            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/70 transition-colors cursor-pointer"
                        >
                            <X className="w-5 h-5" aria-hidden="true" />
                        </button>
                    </div>

                    {submitSuccess ? (
                        <div className="p-6 space-y-5" role="status" aria-live="polite">
                            <div className="flex items-start gap-3.5 rounded-2xl border border-emerald-200 bg-emerald-50/90 p-4 text-emerald-950">
                                <CheckCircle2 className="w-6 h-6 text-emerald-600 shrink-0 mt-0.5" aria-hidden="true" />
                                <div className="space-y-2">
                                    <div className="text-base font-extrabold text-emerald-950">
                                        Feedback Submitted{submitSuccess.id ? ` (#${submitSuccess.id})` : ''}!
                                    </div>
                                    <p className="text-sm leading-relaxed text-emerald-900">
                                        {submitSuccess.message}
                                    </p>
                                    {submitSuccess.hasEmail ? (
                                        <p className="text-xs font-semibold text-emerald-800">
                                            Watch your inbox — once our automated system finishes checking your request, your update email will include 1-click options to confirm it&rsquo;s fixed or explain what&rsquo;s still wrong for human review.
                                        </p>
                                    ) : (
                                        <p className="text-xs text-emerald-800/90">
                                            You chose not to leave an email address, so our automated system will still evaluate and apply any verified fix automatically in the background.
                                        </p>
                                    )}
                                </div>
                            </div>
                            <div className="flex justify-end">
                                <button
                                    type="button"
                                    autoFocus
                                    onClick={() => dialogRef.current?.close()}
                                    className="min-h-[44px] px-5 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-sm font-bold cursor-pointer transition-colors"
                                >
                                    Done
                                </button>
                            </div>
                        </div>
                    ) : flow === 'menu' ? (
                        <div className="p-5 space-y-3">
                            <p className="text-xs text-slate-600 leading-relaxed mb-1">
                                Tell us what looks off or missing. Include specific LLC names, addresses, or links so our automated system can verify and fix it right away.
                            </p>
                            <button type="button" onClick={() => setFlow('link')} className="w-full p-3.5 rounded-xl border border-slate-200 hover:border-blue-400 hover:bg-blue-50/70 transition-all flex items-center gap-3.5 group text-left cursor-pointer">
                                <div className="p-2 bg-blue-100 text-blue-600 rounded-lg group-hover:scale-105 transition-transform shrink-0"><Link className="w-5 h-5" aria-hidden="true" /></div>
                                <div className="flex-1 min-w-0">
                                    <div className="font-bold text-sm text-slate-900">Missing Connection</div>
                                    <div className="text-xs text-slate-500 mt-0.5">Two entities or networks should be linked together.</div>
                                </div>
                                <ArrowRight className="w-4 h-4 text-slate-300 group-hover:text-blue-500 shrink-0" aria-hidden="true" />
                            </button>

                            <button type="button" onClick={() => setFlow('unlink')} className="w-full p-3.5 rounded-xl border border-slate-200 hover:border-orange-400 hover:bg-orange-50/70 transition-all flex items-center gap-3.5 group text-left cursor-pointer">
                                <div className="p-2 bg-orange-100 text-orange-600 rounded-lg group-hover:scale-105 transition-transform shrink-0"><Unlink className="w-5 h-5" aria-hidden="true" /></div>
                                <div className="flex-1 min-w-0">
                                    <div className="font-bold text-sm text-slate-900">Incorrect Connection</div>
                                    <div className="text-xs text-slate-500 mt-0.5">Two unrelated entities were merged and shouldn&rsquo;t be.</div>
                                </div>
                                <ArrowRight className="w-4 h-4 text-slate-300 group-hover:text-orange-500 shrink-0" aria-hidden="true" />
                            </button>

                            <button type="button" onClick={() => setFlow('correction')} className="w-full p-3.5 rounded-xl border border-slate-200 hover:border-amber-400 hover:bg-amber-50/70 transition-all flex items-center gap-3.5 group text-left cursor-pointer">
                                <div className="p-2 bg-amber-100 text-amber-600 rounded-lg group-hover:scale-105 transition-transform shrink-0"><FileQuestion className="w-5 h-5" aria-hidden="true" /></div>
                                <div className="flex-1 min-w-0">
                                    <div className="font-bold text-sm text-slate-900">Incorrect or Outdated Information</div>
                                    <div className="text-xs text-slate-500 mt-0.5">Property, owner, or stats details appear wrong.</div>
                                </div>
                                <ArrowRight className="w-4 h-4 text-slate-300 group-hover:text-amber-500 shrink-0" aria-hidden="true" />
                            </button>

                            <button type="button" onClick={() => setFlow('missing')} className="w-full p-3.5 rounded-xl border border-slate-200 hover:border-purple-400 hover:bg-purple-50/70 transition-all flex items-center gap-3.5 group text-left cursor-pointer">
                                <div className="p-2 bg-purple-100 text-purple-600 rounded-lg group-hover:scale-105 transition-transform shrink-0"><HelpCircle className="w-5 h-5" aria-hidden="true" /></div>
                                <div className="flex-1 min-w-0">
                                    <div className="font-bold text-sm text-slate-900">Missing Data</div>
                                    <div className="text-xs text-slate-500 mt-0.5">A property, entity, or public record is missing.</div>
                                </div>
                                <ArrowRight className="w-4 h-4 text-slate-300 group-hover:text-purple-500 shrink-0" aria-hidden="true" />
                            </button>

                            <button type="button" onClick={() => setFlow('other')} className="w-full p-3.5 rounded-xl border border-slate-200 hover:border-slate-400 hover:bg-slate-50 transition-all flex items-center gap-3.5 group text-left cursor-pointer">
                                <div className="p-2 bg-slate-100 text-slate-600 rounded-lg group-hover:scale-105 transition-transform shrink-0"><MessageSquare className="w-5 h-5" aria-hidden="true" /></div>
                                <div className="flex-1 min-w-0">
                                    <div className="font-bold text-sm text-slate-900">Other / General Feedback</div>
                                    <div className="text-xs text-slate-500 mt-0.5">Questions, bug reports, or UI suggestions.</div>
                                </div>
                                <ArrowRight className="w-4 h-4 text-slate-300 group-hover:text-slate-500 shrink-0" aria-hidden="true" />
                            </button>
                        </div>
                    ) : (
                        <form action="/api/feedback" method="POST" onSubmit={handleSubmit} noValidate>
                            {/* Anti-spam honeypot hidden from assistive tech */}
                            <div aria-hidden="true" style={{ position: 'absolute', left: '-9999px', width: '1px', height: '1px', overflow: 'hidden' }}>
                                <label htmlFor="feedback-website-hp">Website</label>
                                <input
                                    id="feedback-website-hp"
                                    name="website"
                                    type="text"
                                    tabIndex={-1}
                                    autoComplete="off"
                                    value={honeypot}
                                    onChange={(e) => setHoneypot(e.target.value)}
                                />
                            </div>

                            <div className="p-5 space-y-4">
                                {/* Entity Selectors */}
                                {(flow === 'link' || flow === 'unlink') && (
                                    <div className="p-3.5 bg-slate-50 rounded-xl border border-slate-200/80">
                                        <div className="text-xs font-bold text-slate-800 mb-3">Which two entities are involved?</div>
                                        <SearchInput
                                            label="First Entity"
                                            value={entityA}
                                            fieldName="A"
                                            placeholder="Search property, LLC, or person..."
                                            activeSearchField={activeSearchField}
                                            setActiveSearchField={setActiveSearchField}
                                            searchTerm={searchTerm}
                                            handleSearch={handleSearch}
                                            searchResults={searchResults}
                                            searching={searching}
                                            selectEntity={selectEntity}
                                            onClear={() => setEntityA(null)}
                                        />
                                        <div className="flex justify-center -my-1.5 relative z-10">
                                            <div className="p-1.5 bg-white border border-slate-200 rounded-full shadow-2xs text-slate-400">
                                                {flow === 'link' ? <Link className="w-3 h-3" aria-hidden="true" /> : <Unlink className="w-3 h-3" aria-hidden="true" />}
                                            </div>
                                        </div>
                                        <SearchInput
                                            label="Second Entity"
                                            value={entityB}
                                            fieldName="B"
                                            placeholder="Search property, LLC, or person..."
                                            activeSearchField={activeSearchField}
                                            setActiveSearchField={setActiveSearchField}
                                            searchTerm={searchTerm}
                                            handleSearch={handleSearch}
                                            searchResults={searchResults}
                                            searching={searching}
                                            selectEntity={selectEntity}
                                            onClear={() => setEntityB(null)}
                                        />
                                    </div>
                                )}

                                {flow === 'correction' && (
                                    <div className="p-3.5 bg-slate-50 rounded-xl border border-slate-200/80">
                                        <div className="text-xs font-bold text-slate-800 mb-3">Which entity has incorrect info? (optional)</div>
                                        <SearchInput
                                            label="Entity"
                                            value={entityA}
                                            fieldName="single"
                                            placeholder="Search property, LLC, or person..."
                                            activeSearchField={activeSearchField}
                                            setActiveSearchField={setActiveSearchField}
                                            searchTerm={searchTerm}
                                            handleSearch={handleSearch}
                                            searchResults={searchResults}
                                            searching={searching}
                                            selectEntity={selectEntity}
                                            onClear={() => setEntityA(null)}
                                        />
                                    </div>
                                )}

                                {/* Description */}
                                <div>
                                    <label htmlFor="feedback-description" className="block text-sm font-bold text-slate-800 mb-1">
                                        {flow === 'link' && 'Why should they be linked? '}
                                        {flow === 'unlink' && 'Why should they be unlinked? '}
                                        {flow === 'correction' && 'What information is incorrect? '}
                                        {flow === 'missing' && 'What data is missing? '}
                                        {flow === 'other' && 'How can we improve? '}
                                        <span aria-hidden="true" className="text-rose-600">*</span>
                                    </label>
                                    <span id={descHintId} className="block text-xs text-slate-500 mb-1.5">
                                        Include specific LLC names, street addresses, or city/state so our automated system can verify and fix this right away.
                                    </span>
                                    <textarea
                                        ref={descInputRef}
                                        id="feedback-description"
                                        name="description"
                                        required
                                        minLength={6}
                                        value={description}
                                        onChange={e => {
                                            setDescription(e.target.value);
                                            if (submitError) setSubmitError('');
                                        }}
                                        onBlur={() => setTouched(prev => ({ ...prev, desc: true }))}
                                        aria-invalid={descInvalid ? 'true' : 'false'}
                                        aria-describedby={descInvalid ? `${descHintId} ${descErrorId}` : descHintId}
                                        placeholder="Describe the issue and any public-record clues..."
                                        className={`reviewer-field w-full min-h-[112px] p-3 border rounded-xl text-base sm:text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent outline-none resize-y ${
                                            descInvalid ? 'user-invalid-fallback border-rose-500 bg-rose-50/40' : 'border-slate-300 bg-white'
                                        }`}
                                    />
                                    {descInvalid && (
                                        <div id={descErrorId} className="mt-1 text-xs font-semibold text-rose-700">
                                            Error: Please enter at least 6 characters describing the issue.
                                        </div>
                                    )}
                                </div>

                                {/* Optional Public Evidence URL */}
                                <div>
                                    <label htmlFor="feedback-evidence-url" className="block text-sm font-bold text-slate-800 mb-0.5">
                                        Public source link (optional)
                                    </label>
                                    <span id={urlHintId} className="block text-xs text-slate-500 mb-1.5">
                                        Format: https://example.com/... (Secretary of State, assessor, or court filing)
                                    </span>
                                    <input
                                        ref={urlInputRef}
                                        id="feedback-evidence-url"
                                        name="evidence_url"
                                        type="url"
                                        autoCorrect="off"
                                        autoCapitalize="none"
                                        spellCheck={false}
                                        maxLength={500}
                                        value={evidenceUrl}
                                        onChange={e => setEvidenceUrl(e.target.value)}
                                        onBlur={() => setTouched(prev => ({ ...prev, url: true }))}
                                        aria-invalid={urlInvalid ? 'true' : 'false'}
                                        aria-describedby={urlInvalid ? `${urlHintId} ${urlErrorId}` : urlHintId}
                                        placeholder="https://..."
                                        className={`reviewer-field w-full px-3 py-2.5 border rounded-xl text-base sm:text-sm outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent ${
                                            urlInvalid ? 'user-invalid-fallback border-rose-500 bg-rose-50/40' : 'border-slate-300 bg-white'
                                        }`}
                                    />
                                    {urlInvalid && (
                                        <div id={urlErrorId} className="mt-1 text-xs font-semibold text-rose-700">
                                            Error: Enter a valid URL starting with https:// or http://.
                                        </div>
                                    )}
                                </div>

                                {/* Optional Reviewer Email */}
                                <div>
                                    <label htmlFor="feedback-reviewer-email" className="block text-sm font-bold text-slate-800 mb-0.5">
                                        Your email (optional — to get notified of the result)
                                    </label>
                                    <span id={emailHintId} className="block text-xs text-slate-500 mb-1.5">
                                        Format: you@example.com — we&rsquo;ll email you what changed (or why nothing changed) and ask if it looks fixed.
                                    </span>
                                    <input
                                        ref={emailInputRef}
                                        id="feedback-reviewer-email"
                                        name="reviewer_email"
                                        type="email"
                                        autoComplete="email"
                                        autoCorrect="off"
                                        autoCapitalize="none"
                                        spellCheck={false}
                                        maxLength={200}
                                        value={reviewerEmail}
                                        onChange={e => handleEmailChange(e.target.value)}
                                        onBlur={() => setTouched(prev => ({ ...prev, email: true }))}
                                        aria-invalid={emailInvalid ? 'true' : 'false'}
                                        aria-describedby={emailInvalid ? `${emailHintId} ${emailErrorId}` : emailHintId}
                                        placeholder="you@legalaid.org"
                                        className={`reviewer-field w-full px-3 py-2.5 border rounded-xl text-base sm:text-sm outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent ${
                                            emailInvalid ? 'user-invalid-fallback border-rose-500 bg-rose-50/40' : 'border-slate-300 bg-white'
                                        }`}
                                    />
                                    {emailInvalid && (
                                        <div id={emailErrorId} className="mt-1 text-xs font-semibold text-rose-700">
                                            Error: Enter an email address in the format you@example.com.
                                        </div>
                                    )}
                                </div>

                                {/* Automated System Explanation */}
                                <div className="flex items-start gap-2.5 rounded-xl border border-blue-100 bg-blue-50/70 px-3.5 py-2.5 text-xs text-blue-950 leading-relaxed">
                                    <Sparkles className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" aria-hidden="true" />
                                    <span>
                                        If our constantly-improving automated system has enough information from your request, it will apply verified changes automatically and email you (if provided) with what changed and a 1-click way to confirm or escalate for human review.
                                    </span>
                                </div>

                                {submitError && (
                                    <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-semibold text-rose-800">
                                        {submitError}
                                    </div>
                                )}
                            </div>

                            {/* Footer */}
                            <div className="sticky bottom-0 px-5 py-3.5 border-t border-slate-200 bg-slate-50/95 backdrop-blur-xs flex justify-between items-center gap-3">
                                <button
                                    type="button"
                                    onClick={() => setFlow('menu')}
                                    className="text-sm font-semibold text-slate-600 hover:text-slate-900 flex items-center gap-1 cursor-pointer"
                                >
                                    <ArrowLeft className="w-4 h-4" aria-hidden="true" /> Back
                                </button>

                                <div className="flex items-center gap-2.5">
                                    <button
                                        type="button"
                                        onClick={() => dialogRef.current?.close()}
                                        className="min-h-[42px] px-4 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-200/80 rounded-xl cursor-pointer transition-colors"
                                    >
                                        Cancel
                                    </button>
                                    <button
                                        type="submit"
                                        disabled={submitting}
                                        className="min-h-[42px] px-4 py-2 text-sm font-bold text-white rounded-xl flex items-center gap-2 bg-teal-600 hover:bg-teal-700 disabled:opacity-60 shadow-xs cursor-pointer transition-colors"
                                    >
                                        {submitting ? 'Submitting…' : (
                                            <>
                                                <span>Submit Feedback</span>
                                                <Send className="w-4 h-4" aria-hidden="true" />
                                            </>
                                        )}
                                    </button>
                                </div>
                            </div>
                        </form>
                    )}
                </div>
            )}
        </dialog>
    );
};

export default FeedbackModal;
