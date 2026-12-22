// Filtering for the symbol search's chips and venue menu. Pure: rows in, rows out, so the rules
// are unit-tested without the DOM (test/search-filter.test.mjs). search.js owns the UI.

/** The asset chips, in display order. `watchlists` matches the symbols saved in the watchlist. */
export const ASSET_FILTERS = ['all', 'stocks', 'indices', 'crypto', 'forex', 'futures', 'watchlists'];

// Each search source already labels its rows with a category (datafeed.js, cryptocap.js, vci.js).
const ASSET_OF_CATEGORY = {
  stocks: 'stocks', funds: 'stocks', // ETFs sit with stocks, as on most platforms
  indices: 'indices',
  crypto: 'crypto', cryptocap: 'crypto',
  forex: 'forex',
  futures: 'futures',
  Vietnam: 'stocks', // Vietnamese stocks; a VN index row is still a chart of the index
  other: 'stocks',
};

/** The asset chip a row belongs to, from its category or, failing that, its type text. */
export function assetOf(row) {
  const byCategory = ASSET_OF_CATEGORY[row?.category];
  if (byCategory) return byCategory;
  const type = String(row?.type || '').toLowerCase();
  if (type.includes('index')) return 'indices';
  if (type.includes('crypto')) return 'crypto'; // before "currency": a cryptocurrency is not forex
  if (type.includes('forex') || type.includes('currency')) return 'forex';
  if (type.includes('future')) return 'futures';
  return 'stocks';
}

/** The venue (data source) of a row, from its "SOURCE:ticker" symbol. */
export function venueOf(row) {
  const full = String(row?.full || '');
  const i = full.indexOf(':');
  return i < 0 ? 'YAHOO' : full.slice(0, i).toUpperCase();
}

/**
 * The rows a chip and venue keep: `asset` one of ASSET_FILTERS, `venue` a source prefix ('all'
 * keeps every venue), `watchlist` the set of saved symbols the watchlists chip matches.
 */
export function filterRows(rows, { asset = 'all', venue = 'all', watchlist = new Set() } = {}) {
  return (rows || []).filter((r) => {
    if (asset === 'watchlists') {
      if (!watchlist.has(r.full)) return false;
    } else if (asset !== 'all' && assetOf(r) !== asset) return false;
    if (venue !== 'all' && venueOf(r) !== venue) return false;
    return true;
  });
}
