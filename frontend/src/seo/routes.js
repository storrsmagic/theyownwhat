export const SITE_ORIGIN = 'https://theyownwhat.net';
export const SITE_NAME = 'they own WHAT??';
export const OG_IMAGE_URL = `${SITE_ORIGIN}/og-image.png`;
export const SITE_LOGO_URL = `${SITE_ORIGIN}/icon-512.png`;

export const DEFAULT_SEO_KEYWORDS = [
  'who owns an LLC',
  'find real owner behind LLC',
  'true owner behind LLC',
  'who owns this property LLC',
  'beneficial property owner lookup',
  'shell company landlord lookup',
  'unmask LLC landlord',
  'corporate landlord database',
  'LLC corporate officers search',
  'property ownership network',
  'housing code violations lookup',
  'landlord eviction records',
];

export function getKeywordsForRoute(route) {
  if (!route || route.key === 'LANDING') {
    return [...DEFAULT_SEO_KEYWORDS];
  }
  const combined = [
    `${route.name} LLC owner lookup`,
    `who owns ${route.name} LLC property`,
    `${route.name} corporate landlord search`,
    ...(route.keywords || []),
    ...DEFAULT_SEO_KEYWORDS,
  ];
  return Array.from(new Set(combined));
}

export const SEO_ROUTES = [
  {
    key: 'LANDING',
    path: '/',
    file: 'index.html',
    name: 'U.S. Property Owner & Corporate Network Explorer',
    scope: '20+ U.S. Jurisdictions',
    spatialCoverage: 'United States',
    title: 'they own WHAT?? — U.S. Property Owner & Corporate Network Explorer',
    description:
      'Find the real owner behind an LLC. Trace shell-company landlords, corporate officers, code violations, evictions, and subsidies across 20+ U.S. jurisdictions.',
    ogImageAlt: 'they own WHAT?? — Public property ownership and corporate network explorer',
    variablesMeasured: [
      'Property ownership records',
      'Corporate & LLC registrations',
      'Housing code violations',
      'Eviction filings',
      'Federal housing subsidies',
    ],
    highlights: [
      'Trace property deeds and tax-bill mailing addresses to parent LLCs and corporate officers',
      'Inspect municipal code enforcement, rental licenses, evictions, and HUD/USDA/NHPD subsidies',
      '100% public government tax rolls, corporate registries, and open-data filings',
    ],
  },
  {
    key: 'CT',
    path: '/ct',
    file: 'ct.html',
    name: 'Connecticut',
    scope: 'Statewide (169 Towns)',
    spatialCoverage: 'Connecticut, United States',
    title: 'Connecticut Property Owner & LLC Network Explorer | they own WHAT??',
    description:
      'Explore Connecticut property owner networks across all 169 towns, municipal CAMA records, Hartford code cases, eviction filings, and corporate links.',
    ogImageAlt: 'Connecticut Property Owner & LLC Network Explorer on they own WHAT??',
    variablesMeasured: [
      'Municipal CAMA property assessments',
      'Connecticut Secretary of the State business filings',
      'Hartford code violations',
      'Connecticut Superior Court eviction filings',
      'Federal housing subsidies',
    ],
    highlights: [
      'Statewide tax-assessor deeds across all 169 Connecticut municipalities',
      'Linked to Connecticut business registry principals and verified mailing addresses',
      'Hartford code enforcement, statewide court evictions, and subsidy overlays',
    ],
  },
  {
    key: 'NY',
    path: '/ny',
    file: 'ny.html',
    name: 'New York & NYC',
    scope: 'NYC & State Parcels',
    spatialCoverage: 'New York, United States',
    title: 'New York & NYC Landlord & Property Owner Explorer | they own WHAT??',
    description:
      'Explore unified New York City (HPD, PLUTO, code violations, evictions) and NY State county tax parcels linked to corporate officers and NHPD subsidies.',
    ogImageAlt: 'New York & NYC Landlord & Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'NYC HPD multiple dwelling registrations',
      'NYC PLUTO & NY State county tax parcels',
      'NYC Class C housing code violations & Marshal evictions',
      'NY DOS corporate filings & Buffalo code/court records',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Unified New York City HPD/PLUTO buildings and participating NY State county tax rolls',
      'NYC Housing Maintenance Code violations, Marshal evictions, and Buffalo enforcement records',
      'Corporate CEO/agent links and federal HUD/USDA/NHPD subsidy matching',
    ],
  },
  {
    key: 'MA',
    path: '/ma',
    file: 'ma.html',
    name: 'Massachusetts & Boston',
    scope: 'Statewide (351 Cities/Towns)',
    spatialCoverage: 'Massachusetts, United States',
    title: 'Massachusetts & Boston Property Owner Explorer | they own WHAT??',
    description:
      'Explore Massachusetts MassGIS Level 3 tax parcels across 351 municipalities, Boston Assessing and ISD code cases, nominee trusts, and NHPD subsidies.',
    ogImageAlt: 'Massachusetts & Boston Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'MassGIS Level 3 & Boston Assessing parcels',
      'Massachusetts corporate & nominee realty trust links',
      'Boston ISD code violations',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'MassGIS Level 3 tax parcels across all 351 Massachusetts cities and towns',
      'Boston Assessing records, ISD code enforcement, and nominee realty trust links',
      'Corporate registry officer matching and NHPD subsidy overlays',
    ],
  },
  {
    key: 'FL',
    path: '/fl',
    file: 'fl.html',
    name: 'Florida & Miami-Dade',
    scope: 'Statewide (67 Counties)',
    spatialCoverage: 'Florida, United States',
    title: 'Florida & Miami-Dade Property Owner Explorer | they own WHAT??',
    description:
      'Explore Florida non-homestead parcels across 67 counties (incl. Miami-Dade & Hillsborough), Sunbiz officers, DBPR apartment licenses, and code records.',
    ogImageAlt: 'Florida & Miami-Dade Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Florida DOR & County Property Appraiser CAMA parcels',
      'Florida Sunbiz corporate officers & managers',
      'DBPR Chapter 509 apartment licenses',
      'Miami-Dade RER, Orlando & Gainesville code enforcement',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Non-homestead residential & multifamily parcels across all 67 Florida counties',
      'Sunbiz corporate officer links, DBPR Ch. 509 apartment licenses, and CAMA records',
      'Miami-Dade RER, Orlando, and Gainesville code enforcement plus NHPD subsidies',
    ],
  },
  {
    key: 'IL',
    path: '/il',
    file: 'il.html',
    name: 'Illinois & Chicago',
    scope: '5-County Chicagoland',
    spatialCoverage: 'Chicago & Chicagoland, Illinois, United States',
    title: 'Illinois & Chicago Property Owner Explorer | they own WHAT??',
    description:
      'Explore 5-county Chicagoland parcels (Cook, DuPage, Lake, Kane, McHenry), Chicago building violations, IL SOS corporate filings, and HUD/USDA/NHPD subsidies.',
    ogImageAlt: 'Illinois & Chicago Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Cook, DuPage, Lake, Kane & McHenry County tax parcels',
      'Illinois Secretary of State & OpenCorporates corporate filings',
      'Chicago building code violations',
      'HUD, USDA & NHPD housing subsidies',
    ],
    highlights: [
      'Unified Chicagoland parcels covering Chicago, Cook suburbs, DuPage, Lake, Kane & McHenry',
      'Chicago Department of Buildings violations and Illinois corporate officer filings',
      'Federal HUD, USDA, and NHPD subsidy overlays',
    ],
  },
  {
    key: 'VA',
    path: '/va',
    file: 'va.html',
    name: 'Virginia',
    scope: 'Statewide GIS & CAMA',
    spatialCoverage: 'Virginia, United States',
    title: 'Virginia Statewide Property Owner Explorer | they own WHAT??',
    description:
      'Explore Virginia VGIN and county CAMA property parcels linked to Virginia SCC corporate officer filings, recent property sales, and NHPD subsidies.',
    ogImageAlt: 'Virginia Statewide Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Virginia VGIN, HRGeo & county CAMA property parcels',
      'Virginia SCC & OpenCorporates corporate filings',
      'Recorded property sale dates',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Virginia VGIN local-schema parcels, Hampton Roads HRGeo, and county CAMA rolls',
      'Linked to Virginia SCC corporate filings and verified mailing addresses',
      'NHPD and federal housing subsidy records',
    ],
  },
  {
    key: 'NC',
    path: '/nc',
    file: 'nc.html',
    name: 'North Carolina',
    scope: 'Statewide (100 Counties)',
    spatialCoverage: 'North Carolina, United States',
    title: 'North Carolina Property Owner & Network Explorer | they own WHAT??',
    description:
      'Explore North Carolina NC OneMap standardized property parcels across all 100 counties linked to corporate officer networks and NHPD housing subsidies.',
    ogImageAlt: 'North Carolina Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'NC OneMap standardized parcels across 100 counties',
      'Corporate & LLC ownership network links',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'NC OneMap standardized tax parcels spanning all 100 North Carolina counties',
      'Ownership network clustering across deeds, mailing addresses, and corporate filings',
      'NHPD and federal affordable housing subsidy overlays',
    ],
  },
  {
    key: 'MN',
    path: '/mn',
    file: 'mn.html',
    name: 'Minnesota & Minneapolis',
    scope: 'Twin Cities & Olmsted',
    spatialCoverage: 'Twin Cities Metro & Olmsted County, Minnesota, United States',
    title: 'Minnesota & Minneapolis Landlord & Owner Explorer | they own WHAT??',
    description:
      'Explore 7-county Twin Cities Metro and Olmsted County property parcels, Minneapolis rental licenses, Regulatory Services code cases, and MN SOS filings.',
    ogImageAlt: 'Minnesota & Minneapolis Landlord & Owner Explorer on they own WHAT??',
    variablesMeasured: [
      '7-County Twin Cities Metro & Olmsted County parcels',
      'Minneapolis & Rochester active rental licenses',
      'Minneapolis Regulatory Services code violations',
      'Minnesota Secretary of State corporate filings',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Unified parcels across Anoka, Carver, Dakota, Hennepin, Ramsey, Scott, Washington & Olmsted',
      'Minneapolis active rental licenses, Regulatory Services code cases, and Rochester rentals',
      'Minnesota corporate registry links and NHPD subsidy overlays',
    ],
  },
  {
    key: 'OH',
    path: '/oh',
    file: 'oh.html',
    name: 'Ohio',
    scope: '8 Major Auditor Counties',
    spatialCoverage: 'Ohio, United States',
    title: 'Ohio Property Owner & County Auditor Explorer | they own WHAT??',
    description:
      'Explore Ohio County Auditor improved CAMA parcels across 8 major counties (Franklin, Cuyahoga, Hamilton, Summit, Lucas, Stark, Lake, Delaware) and subsidies.',
    ogImageAlt: 'Ohio Property Owner & County Auditor Explorer on they own WHAT??',
    variablesMeasured: [
      'Ohio County Auditor improved CAMA property parcels',
      'Recorded property transfers & sale dates',
      'Corporate & LLC officer filings',
      'HUD, USDA & NHPD housing subsidies',
    ],
    highlights: [
      'County Auditor CAMA parcels across Columbus, Cleveland, Cincinnati, Akron, Toledo & Canton metros',
      'Recent deed transfers linked with corporate filings and shared mailing addresses',
      'HUD, USDA, and NHPD affordable housing subsidy records',
    ],
  },
  {
    key: 'MT',
    path: '/mt',
    file: 'mt.html',
    name: 'Montana',
    scope: 'Statewide (56 Counties)',
    spatialCoverage: 'Montana, United States',
    title: 'Montana Statewide Property Owner Explorer | they own WHAT??',
    description:
      'Explore Montana MSDI and DOR ORION Cadastral improved property parcels across all 56 counties linked to corporate filings and NHPD housing subsidies.',
    ogImageAlt: 'Montana Statewide Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Montana MSDI / DOR ORION Cadastral parcels across 56 counties',
      'Corporate & LLC officer filings',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Montana MSDI / DOR ORION Cadastral improved parcels across all 56 counties',
      'Linked corporate entity and officer networks from public filings',
      'NHPD and federal housing subsidy overlays',
    ],
  },
  {
    key: 'AR',
    path: '/ar',
    file: 'ar.html',
    name: 'Arkansas',
    scope: 'Statewide (75 Counties)',
    spatialCoverage: 'Arkansas, United States',
    title: 'Arkansas Statewide Property Owner Explorer | they own WHAT??',
    description:
      'Explore Arkansas GIS Office standardized property parcels across all 75 counties linked to corporate and LLC officer filings and NHPD housing subsidies.',
    ogImageAlt: 'Arkansas Statewide Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Arkansas GIS Office standardized parcels across 75 counties',
      'Arkansas corporate & LLC officer filings',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Arkansas GIS Office standardized property parcels across all 75 counties',
      'Linked corporate/LLC officer records and verified mailing networks',
      'NHPD and federal affordable housing subsidy records',
    ],
  },
  {
    key: 'WI',
    path: '/wi',
    file: 'wi.html',
    name: 'Wisconsin',
    scope: 'Statewide (72 Counties)',
    spatialCoverage: 'Wisconsin, United States',
    title: 'Wisconsin Statewide Property Owner Explorer | they own WHAT??',
    description:
      'Explore Wisconsin statewide V11 residential and multifamily property parcels across all 72 counties linked to owner networks and NHPD housing subsidies.',
    ogImageAlt: 'Wisconsin Statewide Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Wisconsin Statewide V11 parcel database across 72 counties',
      'Corporate & LLC ownership network links',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Wisconsin Statewide V11 residential and multifamily parcels across all 72 counties',
      'Ownership network linking across tax-roll deeds and corporate filings',
      'NHPD and federal housing subsidy overlays',
    ],
  },
  {
    key: 'CO',
    path: '/co',
    file: 'co.html',
    name: 'Colorado',
    scope: 'Statewide GIS & SOS',
    spatialCoverage: 'Colorado, United States',
    title: 'Colorado Statewide Property Owner Explorer | they own WHAT??',
    description:
      'Explore Colorado statewide public property parcels linked to Colorado Secretary of State filings, Denver active rental licenses, and NHPD subsidies.',
    ogImageAlt: 'Colorado Statewide Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Colorado statewide public property parcels',
      'Colorado Secretary of State corporate & True Name filings',
      'Denver active residential rental licenses',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Colorado statewide tax parcels linked to CO Secretary of State business filings',
      'True Name disclosures and Denver active residential rental license matches',
      'NHPD and federal housing subsidy overlays',
    ],
  },
  {
    key: 'VT',
    path: '/vt',
    file: 'vt.html',
    name: 'Vermont',
    scope: 'Statewide (250+ Towns)',
    spatialCoverage: 'Vermont, United States',
    title: 'Vermont Statewide Property Owner Explorer | they own WHAT??',
    description:
      'Explore Vermont VCGI standardized Grand List property parcels across 250+ municipalities linked to corporate ownership networks and NHPD subsidies.',
    ogImageAlt: 'Vermont Statewide Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Vermont VCGI standardized Grand List parcels',
      'Corporate & LLC ownership network links',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Vermont VCGI standardized Grand List property parcels across 250+ municipalities',
      'Ownership networks built from deed records, mailing addresses, and corporate filings',
      'NHPD and federal housing subsidy overlays',
    ],
  },
  {
    key: 'NJ',
    path: '/nj',
    file: 'nj.html',
    name: 'New Jersey',
    scope: 'Multi-family BHI',
    spatialCoverage: 'New Jersey, United States',
    title: 'New Jersey Multifamily BHI Property Owner Explorer | they own WHAT??',
    description:
      'Explore New Jersey DCA BHI active multifamily building registrations and conservative corporate ownership networks from official public filings.',
    ogImageAlt: 'New Jersey Multifamily BHI Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'New Jersey DCA Bureau of Housing Inspection active registrations',
      'Corporate & LLC ownership network links',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'New Jersey DCA Bureau of Housing Inspection (BHI) active multifamily building registrations',
      'Conservative owner and registered-agent network linking from state filings',
      'Federal affordable housing subsidy overlays',
    ],
  },
  {
    key: 'CA',
    path: '/ca',
    file: 'ca.html',
    name: 'California (LA & SF Partial)',
    scope: 'LA & SF Lessors (Partial)',
    spatialCoverage: 'Los Angeles & San Francisco, California, United States',
    title: 'LA & San Francisco Registered-Lessor Explorer | they own WHAT??',
    description:
      'Partial California coverage (Los Angeles & San Francisco): business-tax registered real-estate lessors, evictions, code cases, and CA SOS officer filings.',
    ogImageAlt: 'LA & San Francisco Registered-Lessor Explorer on they own WHAT??',
    variablesMeasured: [
      'LA & SF business-tax registered real-estate lessors',
      'LA & SF eviction notices & code enforcement',
      'California Secretary of State LLC & corporate officers',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Partial California coverage limited to Los Angeles and San Francisco public registries',
      'Business-tax registered real-estate lessors, eviction notices, and code cases',
      'California SOS corporate officer records and NHPD subsidy overlays',
    ],
  },
  {
    key: 'PHILADELPHIA',
    path: '/philadelphia',
    file: 'philadelphia.html',
    name: 'Philadelphia',
    scope: 'City & OPA',
    spatialCoverage: 'Philadelphia, Pennsylvania, United States',
    title: 'Philadelphia Landlord & Property Owner Explorer | they own WHAT??',
    description:
      'Explore Philadelphia OPA property assessments, L&I active rental licenses, code violations, PA DOS corporate Governor filings, and NHPD subsidies.',
    ogImageAlt: 'Philadelphia Landlord & Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Philadelphia OPA property assessments',
      'Philadelphia L&I active rental licenses & code violations',
      'PA DOS corporate Governor/Officer filings',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Philadelphia Office of Property Assessment (OPA) parcel and ownership records',
      'Department of Licenses & Inspections (L&I) active rental licenses and code violations',
      'Pennsylvania DOS corporate filings and NHPD subsidy overlays',
    ],
  },
  {
    key: 'DC',
    path: '/dc',
    file: 'dc.html',
    name: 'Washington, D.C.',
    scope: 'District',
    spatialCoverage: 'Washington, District of Columbia, United States',
    title: 'Washington, D.C. Property Owner & Landlord Explorer | they own WHAT??',
    description:
      'Explore Washington, D.C. OTR property assessment records, corporate ownership networks, housing code layers, and federal subsidy records.',
    ogImageAlt: 'Washington, D.C. Property Owner & Landlord Explorer on they own WHAT??',
    variablesMeasured: [
      'DC OTR property assessment & tax records',
      'Corporate & LLC ownership network links',
      'DC housing code enforcement & rental records',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'District of Columbia Office of Tax and Revenue (OTR) parcel and ownership records',
      'Corporate registry matching and shared mailing address network graphs',
      'Housing code enforcement and federal subsidy records',
    ],
  },
  {
    key: 'BALTIMORE',
    path: '/baltimore',
    file: 'baltimore.html',
    name: 'Baltimore',
    scope: 'City',
    spatialCoverage: 'Baltimore, Maryland, United States',
    title: 'Baltimore Landlord & Property Owner Explorer | they own WHAT??',
    description:
      'Explore Baltimore City property ownership records, housing and code enforcement layers, corporate registry links, and public subsidy data.',
    ogImageAlt: 'Baltimore Landlord & Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'Baltimore City parcel & property ownership records',
      'Baltimore housing code & enforcement records',
      'Maryland corporate & LLC registry links',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'Baltimore City property ownership and assessment rolls',
      'Housing code enforcement, eviction, and corporate registry linkage',
      'NHPD and federal housing subsidy overlays',
    ],
  },
  {
    key: 'DETROIT',
    path: '/detroit',
    file: 'detroit.html',
    name: 'Detroit',
    scope: 'City',
    spatialCoverage: 'Detroit, Michigan, United States',
    title: 'Detroit Landlord & Property Owner Explorer | they own WHAT??',
    description:
      'Explore Detroit parcel ownership records, active rental registrations, BSEED code enforcement, corporate links, and NHPD housing subsidies.',
    ogImageAlt: 'Detroit Landlord & Property Owner Explorer on they own WHAT??',
    variablesMeasured: [
      'City of Detroit parcel ownership records',
      'BSEED rental registrations & code enforcement',
      'Michigan corporate & LLC registry links',
      'NHPD & federal housing subsidies',
    ],
    highlights: [
      'City of Detroit parcel ownership and taxpayer mailing records',
      'BSEED active rental registrations and code enforcement history',
      'Corporate registry officer links and NHPD subsidy records',
    ],
  },
  {
    key: 'ATLANTA',
    path: '/atlanta',
    file: 'atlanta.html',
    name: 'Metro Atlanta',
    scope: '6-County Metro (Preview)',
    spatialCoverage: 'Metro Atlanta, Georgia, United States',
    title: 'Metro Atlanta Property Owner & Landlord Explorer | they own WHAT??',
    description:
      'Explore 6-county Metro Atlanta parcels (Fulton, Gwinnett, Cobb, DeKalb, Clayton, Fayette), GA SOS corporate filings, code cases, and subsidies.',
    ogImageAlt: 'Metro Atlanta Property Owner & Landlord Explorer on they own WHAT??',
    variablesMeasured: [
      '6-County Metro Atlanta tax parcels',
      'Georgia Secretary of State corporate filings',
      'DeKalb & Clayton code enforcement & ARC eviction hotspots',
      'HUD, USDA, REAC & NHPD housing subsidies',
    ],
    highlights: [
      'Fulton, Gwinnett, Cobb, DeKalb, Clayton, and Fayette County parcel records',
      'Georgia SOS corporate filings, DeKalb/Clayton code cases, and ARC eviction hotspots',
      'HUD, USDA, REAC inspection scores, and NHPD subsidy overlays',
    ],
  },
];

export const SEO_BY_DATASET_KEY = {
  ...Object.fromEntries(SEO_ROUTES.map((route) => [route.key, route])),
  NYS: SEO_ROUTES.find((r) => r.key === 'NY'),
  BOSTON: SEO_ROUTES.find((r) => r.key === 'MA'),
  MIAMI: SEO_ROUTES.find((r) => r.key === 'FL'),
  CHICAGO: SEO_ROUTES.find((r) => r.key === 'IL'),
  MINNEAPOLIS: SEO_ROUTES.find((r) => r.key === 'MN'),
};

export const DATASET_PATHS = {
  ...Object.fromEntries(
    SEO_ROUTES.filter((route) => route.key !== 'LANDING').map((route) => [route.key, route.path]),
  ),
  NYS: '/ny',
  BOSTON: '/ma',
  MIAMI: '/fl',
  CHICAGO: '/il',
  MINNEAPOLIS: '/mn',
};

export const PATH_DATASETS = {
  ...Object.fromEntries(
    SEO_ROUTES.filter((route) => route.key !== 'LANDING').map((route) => [route.path, route.key]),
  ),
  '/nyc': 'NY',
  '/boston': 'MA',
  '/miami': 'FL',
  '/chicago': 'IL',
  '/minneapolis': 'MN',
};

export function getDatasetPath(key) {
  if (!key) return '/';
  const upper = String(key).toUpperCase();
  return DATASET_PATHS[upper] || '/';
}

export function buildJsonLdForRoute(route) {
  const target = route || SEO_ROUTES[0];
  const canonicalUrl = `${SITE_ORIGIN}${target.path}`;
  const keywords = getKeywordsForRoute(target);
  const organizationRef = { '@id': `${SITE_ORIGIN}/#organization` };
  const websiteRef = { '@id': `${SITE_ORIGIN}/#website` };
  const catalogRef = { '@id': `${SITE_ORIGIN}/#catalog` };

  const organizationNode = {
    '@type': 'Organization',
    '@id': `${SITE_ORIGIN}/#organization`,
    name: SITE_NAME,
    alternateName: 'They Own WHAT??',
    url: SITE_ORIGIN,
    logo: {
      '@type': 'ImageObject',
      url: SITE_LOGO_URL,
      width: 512,
      height: 512,
    },
  };

  if (target.key === 'LANDING') {
    const jurisdictionRoutes = SEO_ROUTES.filter((item) => item.key !== 'LANDING');
    return {
      '@context': 'https://schema.org',
      '@graph': [
        organizationNode,
        {
          '@type': 'WebSite',
          '@id': `${SITE_ORIGIN}/#website`,
          name: SITE_NAME,
          alternateName: 'They Own WHAT??',
          url: SITE_ORIGIN,
          description: target.description,
          keywords,
          inLanguage: 'en-US',
          publisher: organizationRef,
        },
        {
          '@type': 'DataCatalog',
          '@id': `${SITE_ORIGIN}/#catalog`,
          name: 'they own WHAT?? Public Property Ownership & Corporate Network Catalog',
          description: target.description,
          keywords,
          url: `${SITE_ORIGIN}/`,
          publisher: organizationRef,
          dataset: jurisdictionRoutes.map((jr) => ({
            '@type': 'Dataset',
            '@id': `${SITE_ORIGIN}${jr.path}#dataset`,
            name: `${jr.name} Property Ownership & Corporate Network Dataset`,
            description: jr.description,
            url: `${SITE_ORIGIN}${jr.path}`,
            isAccessibleForFree: true,
            spatialCoverage: {
              '@type': 'Place',
              name: jr.spatialCoverage,
            },
          })),
        },
      ],
    };
  }

  const datasetId = `${canonicalUrl}#dataset`;
  return {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'Dataset',
        '@id': datasetId,
        name: `${target.name} Property Ownership & Corporate Network Dataset`,
        description: target.description,
        keywords,
        url: canonicalUrl,
        isAccessibleForFree: true,
        inLanguage: 'en-US',
        spatialCoverage: {
          '@type': 'Place',
          name: target.spatialCoverage,
        },
        includedInDataCatalog: {
          '@type': 'DataCatalog',
          '@id': catalogRef['@id'],
          name: 'they own WHAT?? Public Property Ownership & Corporate Network Catalog',
          url: `${SITE_ORIGIN}/`,
        },
        creator: organizationRef,
        publisher: organizationRef,
        variableMeasured: target.variablesMeasured,
      },
      {
        '@type': 'WebPage',
        '@id': `${canonicalUrl}#webpage`,
        url: canonicalUrl,
        name: target.title,
        description: target.description,
        inLanguage: 'en-US',
        isPartOf: websiteRef,
        about: { '@id': datasetId },
      },
      {
        '@type': 'BreadcrumbList',
        itemListElement: [
          {
            '@type': 'ListItem',
            position: 1,
            name: 'Home',
            item: `${SITE_ORIGIN}/`,
          },
          {
            '@type': 'ListItem',
            position: 2,
            name: `${target.name} Explorer`,
            item: canonicalUrl,
          },
        ],
      },
    ],
  };
}
