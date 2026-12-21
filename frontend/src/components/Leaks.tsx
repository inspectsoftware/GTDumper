import React, { useEffect, useRef, useState } from 'react';
import { apiGet, Leak, LeakCounts, ProbableItem, SpriteDiffRecord, timeAgo } from '../api/client';
import { Btn, Empty, inputCls, Loading, Panel, Tag } from './term';

export type ShownSprite = SpriteDiffRecord | Leak;

const isLeak = (s: ShownSprite): s is Leak => 'status' in s;

const CLS_MARK: Record<string, string> = {
  NEW_SPRITE: '+ new',
  MODIFIED_SPRITE: '~ mod',
  REMOVED_SPRITE: '- rem',
};

function StateTag({ sprite }: { sprite: ShownSprite }) {
  if (isLeak(sprite)) {
    if (sprite.status === 'UNRELEASED') return <span className="inv px-1">LEAK</span>;
    return <span className="text-dim">released</span>;
  }
  const cls = sprite.classification;
  if (cls === 'UNRELEASED_PRE_RELEASE') return <span className="inv px-1">LEAK</span>;
  return <span className={cls === 'REMOVED_SPRITE' ? 'text-dim' : 'text-hi'}>{CLS_MARK[cls] ?? cls.toLowerCase()}</span>;
}

function caption(sprite: ShownSprite) {
  if (isLeak(sprite)) return sprite.status === 'RELEASED' ? sprite.status_label : sprite.kind.toLowerCase();
  return sprite.matched_items?.[0]?.name || 'no item uses it';
}

function SpriteGrid({ sprites, onSelect }: { sprites: ShownSprite[]; onSelect: (s: ShownSprite) => void }) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
      {sprites.map((sp) => (
        <button
          key={sp.id}
          onClick={() => onSelect(sp)}
          className={`flex min-w-0 flex-col border p-1 text-left hover:border-hi hover:bg-bg2 ${
            isLeak(sp) && sp.status === 'UNRELEASED' ? 'border-hi' : 'border-line'
          }`}
        >
          <span className="mb-1 flex w-full items-center justify-between gap-1 text-[12px]">
            <StateTag sprite={sp} />
            <span className="text-dim">
              {sp.tx},{sp.ty}
            </span>
          </span>
          <span className="checker-bg flex h-28 w-full items-center justify-center">
            <img
              src={`/renders/${sp.new_png || sp.old_png}`}
              alt={`${sp.sheet_name} (${sp.tx},${sp.ty})`}
              loading="lazy"
              className="pixelated h-24 w-24 object-contain"
            />
          </span>
          <span className="mt-1 line-clamp-2 text-hi">{caption(sp)}</span>
          <span className="w-full truncate text-[11px] text-dim">{sp.sheet_name}</span>
        </button>
      ))}
    </div>
  );
}

const LEAK_VIEWS = [
  { id: 'unreleased', label: 'unreleased', keep: (l: Leak) => l.status === 'UNRELEASED' && l.kind !== 'PARTICLE' },
  { id: 'particles', label: 'particles', keep: (l: Leak) => l.status === 'UNRELEASED' && l.kind === 'PARTICLE' },
  { id: 'released', label: 'released', keep: (l: Leak) => l.status === 'RELEASED' },
] as const;

export const LeakGrid: React.FC<{ leaks: Leak[]; counts: LeakCounts | null; onSelect: (l: ShownSprite) => void }> = ({ leaks, counts, onSelect }) => {
  const [viewId, setViewId] = useState<(typeof LEAK_VIEWS)[number]['id']>('unreleased');
  const [sheet, setSheet] = useState('');
  const view = LEAK_VIEWS.find((v) => v.id === viewId)!;
  const inView = leaks.filter(view.keep);
  const sheets = [...new Set(inView.map((l) => l.sheet_name))].sort();
  const activeSheet = sheets.includes(sheet) ? sheet : '';
  const visible = inView.filter((l) => !activeSheet || l.sheet_name === activeSheet);

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {LEAK_VIEWS.map((v) => (
          <Btn key={v.id} active={viewId === v.id} onClick={() => setViewId(v.id)}>
            {v.label} {counts?.[v.id] ?? 0}
          </Btn>
        ))}
        <select value={activeSheet} onChange={(e) => setSheet(e.target.value)} aria-label="sheet" className={`ml-auto ${inputCls}`}>
          <option value="">all sheets ({sheets.length})</option>
          {sheets.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </div>
      {visible.length === 0 ? <Empty>none. run a cdn hunt to look for new ones.</Empty> : <SpriteGrid sprites={visible} onSelect={onSelect} />}
    </div>
  );
};

const CHANGE_CLASSES = ['NEW_SPRITE', 'MODIFIED_SPRITE', 'REMOVED_SPRITE'];

export const SpriteChanges: React.FC<{ onSelect: (s: ShownSprite) => void }> = ({ onSelect }) => {
  const [cls, setCls] = useState(CHANGE_CLASSES[1]);
  const [found, setFound] = useState<{ cls: string; diffs: SpriteDiffRecord[] } | null>(null);

  useEffect(() => {
    let stale = false;
    const show = (diffs: SpriteDiffRecord[]) => !stale && setFound({ cls, diffs });
    apiGet<{ diffs: SpriteDiffRecord[] }>(`/api/sprites/diffs?classification=${cls}`).then(
      (r) => show(r.diffs),
      () => show([])
    );
    return () => {
      stale = true;
    };
  }, [cls]);

  return (
    <div className="space-y-2">
      <div className="flex gap-2">
        {CHANGE_CLASSES.map((c) => (
          <Btn key={c} active={cls === c} onClick={() => setCls(c)}>
            {c.replace('_', ' ').toLowerCase()}
          </Btn>
        ))}
      </div>
      {found?.cls !== cls ? (
        <Loading>loading sprite changes</Loading>
      ) : found.diffs.length === 0 ? (
        <Empty>none recorded</Empty>
      ) : (
        <SpriteGrid sprites={found.diffs} onSelect={onSelect} />
      )}
    </div>
  );
};

function evidenceList({ evidence: e }: ProbableItem): string[] {
  const found: (string | false)[] = [
    e.sprite && 'sprite',
    e.icon && 'inventory icon',
    !!e.renderer && `renderer ${e.renderer}`,
    !!e.reserved_id && `reserved id #${e.reserved_id}`,
    e.sound.length > 0 && `sound ${e.sound.map((s) => s.split('/').pop()).join(', ')}`,
    Object.keys(e.text).length > 0 && `text "${Object.values(e.text)[0]}"`,
    e.effects > 0 && `${e.effects} effect cells`,
    e.store_art > 0 && 'store art from the same days',
  ];
  return found.filter((f): f is string => f !== false);
}

export const ProbableItems: React.FC<{ groups: ProbableItem[]; onSelect: (l: ShownSprite) => void }> = ({ groups, onSelect }) => {
  if (groups.length === 0) return <Empty>no unreleased leaks to group</Empty>;
  return (
    <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
      {groups.map((g) => (
        <Panel
          key={g.key}
          title={g.name}
          right={
            <Tag on={g.confidence_label === 'high'}>
              {g.confidence}% {g.confidence_label}
            </Tag>
          }
          bodyClassName="flex gap-3 p-2"
        >
          {g.preview_png && (
            <img src={`/renders/${g.preview_png}`} alt="" loading="lazy" className="pixelated checker-bg h-16 w-16 shrink-0 object-contain" />
          )}
          <div className="min-w-0">
            {!g.name.toLowerCase().includes(g.guess.toLowerCase()) && <div className="text-hi">{g.guess}</div>}
            <div className="break-words text-dim">{evidenceList(g).join(' · ')}</div>
            <div className="flex flex-wrap gap-x-2">
              {[...g.cells, ...g.effect_cells].slice(0, 8).map((c) => (
                <button key={c.id} onClick={() => onSelect(c)} className="lnk">
                  {c.tx},{c.ty}
                </button>
              ))}
              {g.first_seen_at > 0 && <span className="text-dim">{timeAgo(g.first_seen_at)}</span>}
            </div>
          </div>
        </Panel>
      ))}
    </div>
  );
};

interface DialogProps {
  sprite: ShownSprite;
  onClose: () => void;
  onOpenSheet?: (sheet: string) => void;
  onOpenItem?: (id: number) => void;
}

export const SpriteDialog: React.FC<DialogProps> = ({ sprite, onClose, onOpenSheet, onOpenItem }) => {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  const leak = isLeak(sprite) ? sprite : null;
  const items = leak?.released_item ? [leak.released_item] : sprite.matched_items ?? [];
  const pictures = [
    { label: 'before', png: sprite.old_png, note: '' },
    { label: 'after', png: sprite.new_png, note: `${sprite.new_pixels} px` },
    { label: 'diff', png: sprite.diff_png, note: `${sprite.changed_pixels} px changed` },
    { label: 'icon', png: leak?.icon_png ?? '', note: 'inventory icon' },
  ].filter((p) => p.png);

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={(e) => e.target === e.currentTarget && onClose()}
      aria-labelledby="sprite-dialog-title"
      className="m-auto w-full max-w-2xl border border-hi bg-bg text-fg backdrop:bg-bg/90"
    >
      <header className="flex items-center justify-between gap-3 border-b border-line px-2">
        <span className="flex min-w-0 items-center gap-2 truncate">
          <StateTag sprite={sprite} />
          <h2 id="sprite-dialog-title" className="text-hi">
            {sprite.sheet_name} ({sprite.tx},{sprite.ty})
          </h2>
        </span>
        <button onClick={onClose} className="px-1 hover:inv" aria-label="close">
          ×
        </button>
      </header>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] gap-2 p-2">
        {pictures.map((p) => (
          <figure key={p.label} className="border border-line">
            <figcaption className="inv px-2">{p.label}</figcaption>
            <div className="checker-bg flex h-36 items-center justify-center">
              <img src={`/renders/${p.png}`} alt="" className="pixelated h-32 w-32 object-contain" />
            </div>
            <div className="px-2 text-[12px] text-dim">{p.note || '\u00a0'}</div>
          </figure>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-2 py-1">
        <div className="min-w-0">
          {leak && <div>{leak.status_label}</div>}
          {items.map((m) => (
            <button key={m.id} onClick={() => onOpenItem?.(m.id)} className="lnk mr-2">
              #{m.id} {m.name}
            </button>
          ))}
          <div className="text-[12px] text-dim">
            first seen {timeAgo(sprite.created_at)} · {leak ? leak.buckets.map((b) => b || 'local').join(', ') : sprite.bucket_id || 'local'}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {onOpenSheet && <Btn onClick={() => onOpenSheet(sprite.sheet_name)}>open sheet →</Btn>}
          {sprite.new_png && (
            <a
              href={`/renders/${sprite.new_png}`}
              download={`${sprite.sheet_name}_${sprite.tx}_${sprite.ty}.png`}
              className="border border-line px-2 hover:border-hi hover:text-hi"
            >
              download png
            </a>
          )}
        </div>
      </div>
    </dialog>
  );
};
