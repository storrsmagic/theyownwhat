import React from 'react';
import { ChevronRight, Building, User, MapPin, Search, ArrowRight } from 'lucide-react';

export default function SearchResults({ results, onSelect }) {
    if (!results || results.length === 0) return null;

    const getTypeInfo = (type) => {
        switch (type) {
            case 'business':
                return { label: 'Business', icon: Building, color: 'text-blue-500', bg: 'bg-blue-50' };
            case 'principal':
            case 'owner':
                return { label: 'Owner', icon: User, color: 'text-indigo-500', bg: 'bg-indigo-50' };
            case 'address':
                return { label: 'Address', icon: MapPin, color: 'text-rose-500', bg: 'bg-rose-50' };
            default:
                return { label: 'Result', icon: Search, color: 'text-slate-400', bg: 'bg-slate-50' };
        }
    };

    return (
        <div className="w-full max-w-4xl mx-auto mt-8 bg-white rounded-2xl shadow-xl border border-slate-100 overflow-hidden animate-in fade-in slide-in-from-bottom-4">
            <div className="bg-slate-50/50 px-6 py-4 border-b border-slate-100 flex justify-between items-center">
                <h3 className="font-bold text-slate-800 flex items-center gap-2">
                    <Search size={18} className="text-blue-500" />
                    Search Results ({results.length})
                </h3>
                <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Select a network to explore</p>
            </div>
            <div className="divide-y divide-slate-50">
                {results.map((result, idx) => {
                    const typeInfo = getTypeInfo(result.type);
                    const Icon = typeInfo.icon;

                    return (
                        <button
                            key={`${result.id}-${idx}`}
                            type="button"
                            onClick={() => onSelect(result.id, result.type, result.name)}
                            className="w-full text-left flex items-center justify-between gap-3 px-4 sm:px-6 py-4 sm:py-5 hover:bg-blue-50/60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-blue-600 cursor-pointer transition-colors group"
                        >
                            <div className="flex items-center gap-3.5 sm:gap-5 min-w-0">
                                <div className={`p-3 ${typeInfo.bg} ${typeInfo.color} rounded-xl transition-transform group-hover:scale-105 duration-150 shrink-0`}>
                                    <Icon size={20} aria-hidden="true" />
                                </div>
                                <div className="text-left min-w-0">
                                    <div className="flex items-center gap-2 flex-wrap mb-0.5">
                                        <h4 className="font-bold text-slate-900 group-hover:text-blue-700 text-base sm:text-lg leading-tight transition-colors break-words">{result.name}</h4>
                                        <span className={`text-[10px] font-black uppercase tracking-widest px-1.5 py-0.5 rounded ${typeInfo.bg} ${typeInfo.color} border border-current opacity-75 shrink-0`}>
                                            {typeInfo.label}
                                        </span>
                                    </div>
                                    {result.context && (
                                        <p className="text-sm font-medium text-slate-500 truncate">{result.context}</p>
                                    )}
                                </div>
                            </div>
                            <span className="shrink-0 inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50/90 px-2.5 sm:px-3 py-1.5 text-xs font-extrabold text-blue-700 group-hover:bg-blue-600 group-hover:border-blue-600 group-hover:text-white transition-colors whitespace-nowrap">
                                <span>Open Network</span>
                                <ArrowRight size={14} aria-hidden="true" className="transition-transform group-hover:translate-x-0.5" />
                            </span>
                        </button>
                    );
                })}
            </div>
        </div>
    );
}
