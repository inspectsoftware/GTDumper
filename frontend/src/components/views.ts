export const VIEWS = [
  { id: 'overview', label: 'overview', desc: 'event table, unreleased sprites' },
  { id: 'prerelease', label: 'radar', desc: 'leaks, probable items, cdn buckets, null_item slots' },
  { id: 'telemetry', label: 'telemetry', desc: 'server_data.php, betas, players, wotd, stores' },
  { id: 'items', label: 'items', desc: 'items.dat browser, trade unlock calendar, diff history' },
  { id: 'sprites', label: 'sprites', desc: 'rttex sheet viewer, unmapped cells' },
  { id: 'gamedata', label: 'gamedata', desc: 'renderer previews, buffs, pets, localization, iap, tribute' },
  { id: 'features', label: 'code', desc: 'feature dossiers, flags, rmlui models, binary reports' },
  { id: 'diff', label: 'diff', desc: 'diff items.dat, rttex, binaries, gamedata' },
  { id: 'automation', label: 'watchers', desc: 'watchers, health, webhooks, storage, backups' },
  { id: 'updates', label: 'updates', desc: 'update recaps, compare archived versions' },
];

export const viewKey = (index: number) => String((index + 1) % 10);
