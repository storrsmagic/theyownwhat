/**
 * Smoothly scrolls an element into view and resolves when scrolling settles.
 * Uses native scroll method Promises when supported (Chrome/Edge 150+),
 * with a scrollend + idle-timeout fallback for Firefox/Safari.
 */
export function scrollIntoViewAsync(element, options = { behavior: 'smooth', block: 'center' }, scroller = window) {
  if (!element || typeof element.scrollIntoView !== 'function') {
    return Promise.resolve();
  }
  const result = element.scrollIntoView(options);
  if (result instanceof Promise) {
    return result;
  }
  return new Promise((resolve) => {
    let timeoutId;
    const target = scroller || window;
    const finish = () => {
      clearTimeout(timeoutId);
      target.removeEventListener('scrollend', finish);
      target.removeEventListener('scroll', onScroll);
      resolve();
    };
    const onScroll = () => {
      clearTimeout(timeoutId);
      timeoutId = setTimeout(finish, 120);
    };
    target.addEventListener('scrollend', finish, { once: true });
    target.addEventListener('scroll', onScroll, { passive: true });
    timeoutId = setTimeout(finish, 120);
  });
}

/**
 * Formats a unified "Parent Brand + Primary Individual" header pair cleanly
 * without duplicating identical names.
 */
export function buildNetworkHeaderParts({ parentBrand, operatorName, primaryIndividual, displayName, formatFn = (s) => s }) {
  const brandRaw = parentBrand || operatorName || '';
  const personRaw = primaryIndividual || '';
  const fallbackRaw = displayName || 'Unknown Network';

  const brand = brandRaw ? formatFn(brandRaw) : '';
  const person = personRaw ? formatFn(personRaw) : '';

  if (brand && person && brand.toUpperCase() !== person.toUpperCase()) {
    return {
      headline: brand,
      primaryIndividual: person,
      hasParentBrand: Boolean(parentBrand),
    };
  }
  if (brand) {
    return {
      headline: brand,
      primaryIndividual: '',
      hasParentBrand: Boolean(parentBrand),
    };
  }
  if (person) {
    return {
      headline: person,
      primaryIndividual: '',
      hasParentBrand: false,
    };
  }
  return {
    headline: formatFn(fallbackRaw),
    primaryIndividual: '',
    hasParentBrand: false,
  };
}
