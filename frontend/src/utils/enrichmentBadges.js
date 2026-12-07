export const OWNER_TYPOLOGY_META = {
  institutional_sfr_reit: {
    label: 'Institutional SFR / REIT',
    pillClass: 'bg-purple-50 text-purple-800 border-purple-200',
  },
  corporate_multifamily: {
    label: 'Corporate Multifamily',
    pillClass: 'bg-indigo-50 text-indigo-800 border-indigo-200',
  },
  regional_operator: {
    label: 'Regional Operator',
    pillClass: 'bg-blue-50 text-blue-800 border-blue-200',
  },
  out_of_state_investor: {
    label: 'Out-of-State Investor',
    pillClass: 'bg-amber-50 text-amber-800 border-amber-200',
  },
  nonprofit_cdc_housing: {
    label: 'Nonprofit / CDC',
    pillClass: 'bg-teal-50 text-teal-800 border-teal-200',
  },
  public_housing_authority: {
    label: 'Public Housing Authority',
    pillClass: 'bg-cyan-50 text-cyan-800 border-cyan-200',
  },
  hoa_condo_coop: {
    label: 'HOA / Condo / Co-op',
    pillClass: 'bg-slate-100 text-slate-700 border-slate-200',
  },
  commercial_or_industrial: {
    label: 'Commercial / Industrial',
    pillClass: 'bg-zinc-100 text-zinc-700 border-zinc-200',
  },
  government_or_utility: {
    label: 'Government / Utility',
    pillClass: 'bg-stone-100 text-stone-700 border-stone-200',
  },
  local_small_owner: {
    label: 'Local Owner',
    pillClass: 'bg-emerald-50 text-emerald-800 border-emerald-200',
  },
};

export const OWNER_TYPOLOGY_FILTERS = [
  { key: 'all', label: 'All Portfolios' },
  { key: 'residential_landlords', label: 'Residential Landlords Only' },
  { key: 'institutional_sfr_reit', label: 'Institutional SFR / REIT' },
  { key: 'corporate_multifamily', label: 'Corporate Multifamily' },
  { key: 'regional_operator', label: 'Regional Operator' },
  { key: 'out_of_state_investor', label: 'Out-of-State' },
  { key: 'nonprofit_cdc_housing', label: 'Nonprofit / CDC' },
];

export const HABITABILITY_CATEGORY_META = {
  heat_hot_water: { label: 'Heat & Hot Water', tone: 'bg-red-50 text-red-800 border-red-200' },
  mold_moisture_leaks: { label: 'Mold & Moisture', tone: 'bg-orange-50 text-orange-800 border-orange-200' },
  pests_rodents_vermin: { label: 'Pests & Rodents', tone: 'bg-amber-50 text-amber-800 border-amber-200' },
  lead_paint_hazards: { label: 'Lead Paint', tone: 'bg-rose-100 text-rose-900 border-rose-300' },
  fire_egress_safety: { label: 'Fire & Egress Safety', tone: 'bg-red-100 text-red-900 border-red-300' },
  structural_roof_exterior: { label: 'Structural & Exterior', tone: 'bg-orange-50 text-orange-800 border-orange-200' },
  plumbing_sewage: { label: 'Plumbing & Sewage', tone: 'bg-amber-50 text-amber-800 border-amber-200' },
  electrical_gas: { label: 'Electrical & Gas', tone: 'bg-red-50 text-red-800 border-red-200' },
  unlicensed_illegal_occupancy: { label: 'Unlicensed / Illegal Occupancy', tone: 'bg-violet-50 text-violet-800 border-violet-200' },
  trash_sanitation: { label: 'Trash & Sanitation', tone: 'bg-yellow-50 text-yellow-800 border-yellow-200' },
  administrative_or_other: { label: 'Administrative / Zoning', tone: 'bg-slate-100 text-slate-700 border-slate-200' },
};

export function getTypologyMeta(slug) {
  if (!slug) return null;
  return OWNER_TYPOLOGY_META[slug] || null;
}
