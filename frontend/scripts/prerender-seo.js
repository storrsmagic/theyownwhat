import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { SEO_ROUTES, SITE_ORIGIN, buildJsonLdForRoute, getKeywordsForRoute } from '../src/seo/routes.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const distDir = join(__dirname, '..', 'dist');
const indexPath = join(distDir, 'index.html');

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('"', '&quot;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;');
}

function serializeJsonLd(data) {
  return JSON.stringify(data).replaceAll('<', '\\u003c');
}

function replaceTag(html, pattern, replacement) {
  if (!pattern.test(html)) {
    throw new Error(`Could not find expected SEO tag pattern: ${pattern}`);
  }
  return html.replace(pattern, replacement);
}

function buildInitialRootShell(route) {
  const isLanding = route.key === 'LANDING';
  const heading = isLanding
    ? 'Who really owns our neighborhoods?'
    : `${route.name} Property Owner & Corporate Network Explorer`;
  const jurisdictionLinks = SEO_ROUTES.filter((item) => item.key !== 'LANDING')
    .map(
      (item) =>
        `<li><a href="${escapeHtml(item.path)}" style="color:#1d4ed8;text-decoration:none;font-weight:600">${escapeHtml(item.name)}</a> <span style="color:#64748b;font-size:0.875rem">(${escapeHtml(item.scope)})</span></li>`,
    )
    .join('\n          ');
  const highlights = (route.highlights || [])
    .map((bullet) => `<li>${escapeHtml(bullet)}</li>`)
    .join('\n          ');

  return `<div id="root"><main style="max-width:56rem;margin:0 auto;padding:2rem 1.25rem;font-family:Inter,system-ui,-apple-system,sans-serif;color:#0f172a;line-height:1.6">
      <header style="margin-bottom:1.5rem">
        <p style="margin:0 0 0.5rem;font-size:0.875rem;font-weight:700;color:#2563eb"><a href="/" style="color:#2563eb;text-decoration:none">they own WHAT??</a></p>
        <h1 style="margin:0 0 0.75rem;font-size:1.75rem;font-weight:800;line-height:1.2">${escapeHtml(heading)}</h1>
        <p style="margin:0;color:#475569">${escapeHtml(route.description)}</p>
      </header>
      <section aria-label="Dataset coverage" style="margin-bottom:1.5rem">
        <h2 style="margin:0 0 0.5rem;font-size:1.05rem;font-weight:700">Loaded Public Records</h2>
        <ul style="margin:0;padding-left:1.25rem;color:#334155">
          ${highlights}
        </ul>
      </section>
      <nav aria-label="Jurisdiction explorers">
        <h2 style="margin:0 0 0.5rem;font-size:1.05rem;font-weight:700">Explore U.S. Jurisdictions</h2>
        <ul style="margin:0;padding-left:1.25rem;columns:2;column-gap:2rem">
          <li><a href="/" style="color:#1d4ed8;text-decoration:none;font-weight:600">All U.S. Jurisdictions Directory</a></li>
          ${jurisdictionLinks}
        </ul>
      </nav>
    </main></div>`;
}

function renderRoute(baseHtml, route) {
  const url = `${SITE_ORIGIN}${route.path}`;
  const title = escapeHtml(route.title);
  const description = escapeHtml(route.description);
  const keywords = escapeHtml(getKeywordsForRoute(route).join(', '));
  const ogDescription = escapeHtml(route.ogDescription || route.description);
  const twitterDescription = escapeHtml(route.twitterDescription || route.description);
  const ogImageAlt = escapeHtml(route.ogImageAlt || route.title);
  const jsonLd = serializeJsonLd(buildJsonLdForRoute(route));

  let html = baseHtml;
  html = replaceTag(html, /<title>.*?<\/title>/s, `<title>${title}</title>`);
  html = replaceTag(
    html,
    /<meta\s+name="description"\s+content="[^"]*"\s*\/>/s,
    `<meta name="description" content="${description}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+name="keywords"\s+content="[^"]*"\s*\/>/s,
    `<meta name="keywords" content="${keywords}" />`,
  );
  html = replaceTag(
    html,
    /<link\s+rel="canonical"\s+href="[^"]*"\s*\/>/s,
    `<link rel="canonical" href="${url}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+property="og:url"\s+content="[^"]*"\s*\/>/s,
    `<meta property="og:url" content="${url}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+property="og:title"\s+content="[^"]*"\s*\/>/s,
    `<meta property="og:title" content="${title}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+property="og:description"\s+content="[^"]*"\s*\/>/s,
    `<meta property="og:description" content="${ogDescription}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+property="og:image:alt"\s+content="[^"]*"\s*\/>/s,
    `<meta property="og:image:alt" content="${ogImageAlt}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+name="twitter:title"\s+content="[^"]*"\s*\/>/s,
    `<meta name="twitter:title" content="${title}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+name="twitter:description"\s+content="[^"]*"\s*\/>/s,
    `<meta name="twitter:description" content="${twitterDescription}" />`,
  );
  html = replaceTag(
    html,
    /<meta\s+name="twitter:image:alt"\s+content="[^"]*"\s*\/>/s,
    `<meta name="twitter:image:alt" content="${ogImageAlt}" />`,
  );
  html = replaceTag(
    html,
    /<script\s+type="application\/ld\+json"\s+id="seo-jsonld">[\s\S]*?<\/script>/s,
    `<script type="application/ld+json" id="seo-jsonld">${jsonLd}</script>`,
  );
  html = replaceTag(
    html,
    /<div\s+id="root"><\/div>/s,
    buildInitialRootShell(route),
  );
  return html;
}

function renderNotFoundPage(baseHtml) {
  const title = 'Page Not Found | they own WHAT??';
  const description = 'The requested page could not be found on they own WHAT??.';
  const featuredLinks = SEO_ROUTES.filter((r) => ['CT', 'NY', 'MA', 'FL', 'IL', 'PHILADELPHIA', 'DC'].includes(r.key))
    .map((r) => `<li><a href="${escapeHtml(r.path)}" style="color:#1d4ed8;text-decoration:none;font-weight:600">${escapeHtml(r.name)} Explorer</a></li>`)
    .join('\n          ');

  let html = baseHtml;
  html = replaceTag(html, /<title>.*?<\/title>/s, `<title>${escapeHtml(title)}</title>`);
  html = replaceTag(
    html,
    /<meta\s+name="description"\s+content="[^"]*"\s*\/>/s,
    `<meta name="description" content="${escapeHtml(description)}" />`,
  );
  html = html.replace(/\s*<meta\s+name="keywords"\s+content="[^"]*"\s*\/>/s, '');
  html = replaceTag(
    html,
    /<meta\s+name="robots"\s+content="[^"]*"\s*\/>/s,
    `<meta name="robots" content="noindex, nofollow" />`,
  );
  html = html.replace(/\s*<link\s+rel="canonical"\s+href="[^"]*"\s*\/>/s, '');
  html = html.replace(/\s*<script\s+type="application\/ld\+json"\s+id="seo-jsonld">[\s\S]*?<\/script>/s, '');
  html = replaceTag(
    html,
    /<div\s+id="root"><\/div>/s,
    `<div id="root"><main style="max-width:42rem;margin:0 auto;padding:3rem 1.25rem;font-family:Inter,system-ui,-apple-system,sans-serif;color:#0f172a;line-height:1.6">
      <p style="margin:0 0 0.5rem;font-size:0.875rem;font-weight:700;color:#2563eb"><a href="/" style="color:#2563eb;text-decoration:none">they own WHAT??</a></p>
      <h1 style="margin:0 0 0.75rem;font-size:1.75rem;font-weight:800">Page Not Found (404)</h1>
      <p style="margin:0 0 1.25rem;color:#475569">We could not find that page. Return to the main directory or jump directly to one of our public property ownership explorers:</p>
      <nav aria-label="Main explorers">
        <ul style="margin:0;padding-left:1.25rem">
          <li><a href="/" style="color:#1d4ed8;text-decoration:none;font-weight:700">Home — All Jurisdictions Directory</a></li>
          ${featuredLinks}
        </ul>
      </nav>
    </main></div>`,
  );
  return html;
}

function buildStaticSitemapXml(lastmodDate) {
  const urls = SEO_ROUTES.map((route) => {
    const loc = `${SITE_ORIGIN}${route.path}`;
    return `  <url>\n    <loc>${escapeHtml(loc)}</loc>\n    <lastmod>${escapeHtml(lastmodDate)}</lastmod>\n  </url>`;
  }).join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`;
}

const baseHtml = readFileSync(indexPath, 'utf8');
mkdirSync(distDir, { recursive: true });

SEO_ROUTES.forEach((route) => {
  const html = renderRoute(baseHtml, route);
  writeFileSync(join(distDir, route.file), html);
});

writeFileSync(join(distDir, '404.html'), renderNotFoundPage(baseHtml));

const todayUtc = new Date().toISOString().slice(0, 10);
const sitemapXml = buildStaticSitemapXml(todayUtc);
writeFileSync(join(distDir, 'sitemap.xml'), sitemapXml);
writeFileSync(join(distDir, 'sitemap.static.xml'), sitemapXml);

console.log(`Prerendered SEO shells for ${SEO_ROUTES.length} routes, 404.html, and static sitemaps.`);
