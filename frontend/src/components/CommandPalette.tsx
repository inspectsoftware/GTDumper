import React, { useEffect, useRef, useState } from 'react';
import { apiGet, ItemFull } from '../api/client';

type Action = 'full-scan' | 'hunt-cdn' | 'poll-telemetry' | 'sync-local';

interface Props {
  open: boolean;
  onClose: () => void;
  onNavigate: (tab: string) => void;
  onJumpToItem: (itemId: number) => void;
  onJumpToSheet: (sheetName: string) => void;
  onAction: (action: Action) => void;
}

const VIEWS = [
  { id: 'overview', label: 'overview', desc: 'event table, unmapped sprites' },
  { id: 'prerelease', label: 'radar', desc: 'cdn buckets, unreleased sprites, null_item slots' },
  { id: 'telemetry', label: 'telemetry', desc: 'server_data.php, betas, players, wotd, stores' },
  { id: 'items', label: 'items', desc: 'items.dat browser and diff history' },
  { id: 'sprites', label: 'sprites', desc: 'rttex sheet viewer, unmapped cells' },
  { id: 'gamedata', label: 'gamedata', desc: 'renderers, buffs, pets, localization, iap, tribute' },
  { id: 'features', label: 'code', desc: 'feature flags, rmlui models, binary reports' },
  { id: 'diff', label: 'diff', desc: 'diff items.dat, rttex, binaries, gamedata' },
  { id: 'automation', label: 'watchers', desc: 'watchers, webhooks, changelog export' },
];

const ACTIONS: { id: Action; label: string; desc: string }[] = [
  { id: 'hunt-cdn', label: 'hunt cdn', desc: 'probe staging buckets, diff sprite sheets' },
  { id: 'full-scan', label: 'full sweep', desc: 'local sync + telemetry + cdn hunt' },
  { id: 'poll-telemetry', label: 'poll telemetry', desc: 'server_data.php, stores, installers, wotd' },
  { id: 'sync-local', label: 'sync local', desc: 're-index local items.dat, gamedata, exe' },
];

export const CommandPalette: React.FC<Props> = ({ open, onClose, onNavigate, onJumpToItem, onJumpToSheet, onAction }) => {
  const [query, setQuery] = useState('');
  const [itemHits, setItemHits] = useState<ItemFull[]>([]);
  const [sheets, setSheets] = useState<string[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setItemHits([]);
    setTimeout(() => inputRef.current?.focus(), 20);
    apiGet('/api/sprites/sheets')
      .then((r) => setSheets((r.sheets || []).map((s: any) => s.name)))
      .catch(() => {});
  }, [open]);

  useEffect(() => {
    if (!open || query.trim().length < 2) {
      setItemHits([]);
      return;
    }
    const t = setTimeout(() => {
      apiGet(`/api/items?q=${encodeURIComponent(query.trim())}&hide_seeds=1&limit=6`)
        .then((r) => setItemHits(r.items || []))
        .catch(() => {});
    }, 120);
    return () => clearTimeout(t);
  }, [query, open]);

  if (!open) return null;

  const ql = query.trim().toLowerCase();
  const matches = (s: { label: string; desc: string }) => !ql || s.label.includes(ql) || s.desc.includes(ql);
  const matchedSheets = ql ? sheets.filter((s) => s.toLowerCase().includes(ql)).slice(0, 5) : [];

  const results: { key: string; label: React.ReactNode; desc: string; run: () => void }[] = [
    ...itemHits.map((it) => ({
      key: `i${it.id}`,
      label: (
        <span className="flex items-center gap-2">
          <img src={`/api/items/${it.id}/icon.png?scale=2`} alt="" className="pixelated h-5 w-5 object-contain" />
          <span className="text-dim">#{it.id}</span> {it.name}
        </span>
      ),
      desc: `${it.texture} (${it.texture_x},${it.texture_y}) r${it.rarity}`,
      run: () => onJumpToItem(it.id),
    })),
    ...matchedSheets.map((s) => ({ key: `s${s}`, label: s, desc: 'sheet', run: () => onJumpToSheet(s) })),
    ...VIEWS.filter(matches).map((v) => ({ key: `v${v.id}`, label: `goto ${v.label}`, desc: v.desc, run: () => onNavigate(v.id) })),
    ...ACTIONS.filter(matches).map((a) => ({ key: `a${a.id}`, label: `run ${a.label}`, desc: a.desc, run: () => onAction(a.id) })),
  ];

  const pick = (r: (typeof results)[number]) => {
    r.run();
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/70 pt-20" onClick={onClose}>
      <div className="w-[90ch] max-w-[95vw] border border-hi bg-bg" onClick={(e) => e.stopPropagation()}>
        <form
          className="flex border-b border-line px-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (results[0]) pick(results[0]);
          }}
        >
          <span className="text-hi">&gt;&nbsp;</span>
          <input
            ref={inputRef}
            value={query}
            spellCheck={false}
            aria-label="search"
            onChange={(e) => setQuery(e.target.value)}
            placeholder="item, sheet, view or action"
            className="flex-1 bg-transparent text-hi caret-hi outline-none placeholder:text-dim"
          />
          <span className="text-dim">enter · esc</span>
        </form>
        <div className="max-h-[60vh] overflow-y-auto py-1">
          {results.length === 0 && <div className="px-2 text-dim">no matches</div>}
          {results.map((r, i) => (
            <button
              key={r.key}
              onClick={() => pick(r)}
              className={`flex w-full justify-between gap-4 px-2 text-left hover:bg-sel hover:text-hi ${i === 0 ? 'bg-bg2' : ''}`}
            >
              <span className="min-w-0 truncate">{r.label}</span>
              <span className="shrink-0 text-[12px] text-dim">{r.desc}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};
