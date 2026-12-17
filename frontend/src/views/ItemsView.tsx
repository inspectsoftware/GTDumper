import React, { useEffect, useState } from 'react';
import { apiGet, ItemFull } from '../api/client';
import { GtColoredText } from '../utils/gtColor';
import { Btn, Empty, inputCls, Kv, Loading, num, Panel, Tag } from '../components/term';

interface ItemsViewProps {
  initialItemId?: number | null;
  onOpenSheet?: (sheetName: string) => void;
}

const rowCols = 'grid grid-cols-[2.25rem_7ch_minmax(0,1fr)_4ch_minmax(0,18ch)_13ch] items-center gap-x-2';

export const ItemsView: React.FC<ItemsViewProps> = ({ initialItemId, onOpenSheet }) => {
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('newest');
  const [hideSeeds, setHideSeeds] = useState(true);
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<ItemFull[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<any>({});
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<any>(null);
  const [subTab, setSubTab] = useState<'explorer' | 'diffs'>('explorer');
  const [diffs, setDiffs] = useState<any[]>([]);
  const [snapshots, setSnapshots] = useState<any[]>([]);

  const limit = 60;

  useEffect(() => {
    const t = setTimeout(async () => {
      setLoading(true);
      try {
        const params = new URLSearchParams({
          q,
          filter,
          hide_seeds: hideSeeds ? '1' : '0',
          limit: String(limit),
          offset: String(offset),
        });
        const res = await apiGet(`/api/items?${params}`);
        setItems(res.items || []);
        setTotal(res.total || 0);
        setStats(res.stats || {});
      } finally {
        setLoading(false);
      }
    }, 140);
    return () => clearTimeout(t);
  }, [q, filter, hideSeeds, offset]);

  useEffect(() => {
    if (subTab === 'diffs') {
      apiGet('/api/item-diffs').then((r) => {
        setDiffs(r.diffs || []);
        setSnapshots(r.snapshots || []);
      });
    }
  }, [subTab]);

  const openDetail = async (id: number) => {
    const detail = await apiGet(`/api/items/${id}`);
    setSelected(detail);
  };

  useEffect(() => {
    if (initialItemId !== null && initialItemId !== undefined) {
      openDetail(initialItemId);
    }
  }, [initialItemId]);

  const rangeLabel = `${total === 0 ? 0 : offset + 1}-${Math.min(offset + limit, total)} of ${num(total)}`;

  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Btn active={subTab === 'explorer'} onClick={() => setSubTab('explorer')}>
          browser
        </Btn>
        <Btn active={subTab === 'diffs'} onClick={() => setSubTab('diffs')}>
          diffs
        </Btn>
        <span className="ml-2 text-hi">items.dat</span>
        <span className="text-dim">v27 · {num(stats.total)} items</span>
      </div>

      {subTab === 'explorer' && (
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOffset(0);
            }}
            placeholder="/ id, name, lore, renderer, hit fx"
            className={`${inputCls} min-w-[32ch] flex-1`}
          />
          {[
            { id: 'newest', label: 'newest' },
            { id: 'all', label: 'id asc' },
            { id: 'null', label: `null_item ${stats.null_placeholders || 0}` },
            { id: 'immortal', label: `immortal ${stats.tiered_immortal || 0}` },
            { id: 'renderer', label: `xml ${stats.custom_renderers || 0}` },
            { id: 'hit_fx', label: `hit fx ${stats.hit_fx_items || 0}` },
            { id: 'clothing', label: 'wearables' },
          ].map((f) => (
            <Btn
              key={f.id}
              active={filter === f.id}
              onClick={() => {
                setFilter(f.id);
                setOffset(0);
              }}
            >
              {f.label}
            </Btn>
          ))}
          <label className="cursor-pointer select-none whitespace-pre hover:text-hi has-focus-visible:text-hi">
            <input
              type="checkbox"
              checked={hideSeeds}
              onChange={(e) => {
                setHideSeeds(e.target.checked);
                setOffset(0);
              }}
              className="sr-only"
            />
            {hideSeeds ? '[x]' : '[ ]'} hide seeds
          </label>
        </div>
      )}

      <div className={`grid grid-cols-1 gap-3 ${selected ? 'xl:grid-cols-[minmax(0,1fr)_minmax(0,60ch)]' : ''}`}>
        {subTab === 'explorer' ? (
          <Panel title="items" right={rangeLabel} bodyClassName="">
            <div className={`${rowCols} inv px-2`}>
              <span />
              <span className="text-right">id</span>
              <span>name</span>
              <span>rar</span>
              <span>type</span>
              <span>flags</span>
            </div>
            {loading ? (
              <Loading>querying items.dat</Loading>
            ) : items.length === 0 ? (
              <Empty>no items match</Empty>
            ) : (
              items.map((it) => (
                <button
                  key={it.id}
                  onClick={() => openDetail(it.id)}
                  className={`${rowCols} w-full px-2 py-px text-left ${
                    selected?.item?.id === it.id ? 'bg-sel text-hi' : 'hover:bg-bg2'
                  }`}
                >
                  <span className="checker-bg flex h-8 w-8 items-center justify-center">
                    <img
                      src={`/api/items/${it.id}/icon.png?scale=2`}
                      alt={it.name}
                      loading="lazy"
                      className="pixelated h-8 w-8 object-contain"
                    />
                  </span>
                  <span className="text-right text-dim">{it.id}</span>
                  <span className="truncate text-hi">{it.name}</span>
                  <span className="text-dim">{it.rarity}</span>
                  <span className="truncate text-dim">{it.clothing_name || it.action_name}</span>
                  <span className="flex gap-1 text-[12px]">
                    {it.tier === '6' && <span className="inv px-px">IMM</span>}
                    {it.is_null_placeholder && <span className="text-hi">NULL</span>}
                    {it.renderer_file && <span>XML</span>}
                    {it.hit_fx_name && <span>FX</span>}
                  </span>
                </button>
              ))
            )}
            <div className="flex items-center justify-between gap-2 border-t border-line px-2 py-px">
              <span className="text-dim">{rangeLabel}</span>
              <span className="flex gap-2">
                <Btn disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>
                  ← prev
                </Btn>
                <Btn disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>
                  next →
                </Btn>
              </span>
            </div>
          </Panel>
        ) : (
          <div className="min-w-0 space-y-3">
            <Panel title={`snapshots ${snapshots.length}`} bodyClassName="">
              <div className="grid grid-cols-[minmax(0,1fr)_14ch_10ch_22ch] gap-x-2 inv px-2">
                <span>label</span>
                <span>sha256</span>
                <span className="text-right">null</span>
                <span>created</span>
              </div>
              {snapshots.map((s) => (
                <div
                  key={s.id}
                  className="grid grid-cols-[minmax(0,1fr)_14ch_10ch_22ch] gap-x-2 px-2 py-px hover:bg-bg2"
                >
                  <span className="truncate text-hi">{s.label}</span>
                  <span className="text-dim">{s.sha256.slice(0, 12)}</span>
                  <span className="text-right">{s.meta?.null_placeholders}</span>
                  <span className="text-dim">{new Date(s.created_at * 1000).toLocaleString()}</span>
                </div>
              ))}
            </Panel>

            <Panel title={`mutations ${diffs.length}`} bodyClassName="">
              {diffs.length === 0 ? (
                <Empty>no mutations since baseline</Empty>
              ) : (
                diffs.map((d) => (
                  <div key={d.id} className="flex gap-2 px-2 py-px hover:bg-bg2">
                    <Tag>{d.change_type}</Tag>
                    <span className="text-hi">
                      #{d.item_id} {d.item_name}
                    </span>
                    {d.old_name && <span className="text-dim">was {d.old_name}</span>}
                  </div>
                ))
              )}
            </Panel>
          </div>
        )}

        {selected && (
          <Panel
            title={`#${selected.item.id} ${selected.item.name}`}
            right={
              <button onClick={() => setSelected(null)} className="px-1 hover:inv" aria-label="close">
                ×
              </button>
            }
            className="self-start xl:sticky xl:top-0"
            bodyClassName="space-y-3 p-2"
          >
            <div className="flex gap-3">
              <div className="checker-bg flex h-16 w-16 shrink-0 items-center justify-center border border-line">
                <img
                  src={`/api/items/${selected.item.id}/icon.png?scale=4`}
                  alt={selected.item.name}
                  className="pixelated h-16 w-16 object-contain"
                />
              </div>
              <div className="min-w-0 flex-1">
                <Kv k="id" width="w-[10ch]">
                  <span className="text-hi">{selected.item.id}</span>
                </Kv>
                <Kv k="rarity" width="w-[10ch]">
                  {selected.item.rarity}
                  {selected.item.tier && (
                    <>
                      {' '}
                      <Tag on>{selected.item.tier_name}</Tag>
                    </>
                  )}
                </Kv>
                <Kv k="kind" width="w-[10ch]">
                  {selected.item.action_name}
                  {selected.item.clothing_name ? ` / ${selected.item.clothing_name}` : ''} / {selected.item.collision_name}
                </Kv>
              </div>
            </div>

            {selected.item.info && selected.item.info !== 'No info.' && (
              <div className="border border-line px-2 py-1">
                <GtColoredText text={selected.item.info} />
              </div>
            )}

            {selected.item.flag_names?.length > 0 && (
              <div className="flex flex-wrap gap-1 text-[12px]">
                {selected.item.flag_names.map((fl: string) => (
                  <Tag key={fl}>{fl}</Tag>
                ))}
              </div>
            )}

            <div>
              {[
                ['texture', selected.item.texture],
                ['coords', `(${selected.item.texture_x}, ${selected.item.texture_y})`],
                ['break hits', String(Math.round((selected.item.break_hits || 0) / 6))],
                ['grow time', `${selected.item.grow_time}s`],
                ['max stack', String(selected.item.max_amount)],
                ['spread', String(selected.item.spread_type)],
                ['extra file', selected.item.extra_file || '-'],
                ['renderer', selected.item.renderer_file || '-'],
                ['hit fx', selected.item.hit_fx_name ? `${selected.item.hit_fx_name} (${selected.item.hit_fx_duration_ms}ms)` : '-'],
                ['tier', selected.item.tier ? `${selected.item.tier} (${selected.item.tier_name})` : 'standard'],
              ].map(([k, v]) => (
                <Kv key={k} k={k} width="w-[12ch]">
                  {k === 'texture' && onOpenSheet && v ? (
                    <button
                      onClick={() => {
                        setSelected(null);
                        onOpenSheet(v);
                      }}
                      className="lnk text-left"
                    >
                      {v} → sheet radar
                    </button>
                  ) : (
                    <span className="text-hi">{v}</span>
                  )}
                </Kv>
              ))}
            </div>

            {selected.recipe_items?.length > 0 && (
              <div>
                <div className="text-dim">recipe</div>
                {selected.recipe_items.map((r: any) => (
                  <div key={r.id} className="text-hi">
                    + #{r.id} {r.name}
                  </div>
                ))}
              </div>
            )}

            {selected.renderer_info && (
              <div className="border-t border-line pt-2">
                <div>
                  <span className="text-dim">renderer </span>
                  <span className="text-hi">{selected.renderer_info.filename}</span>
                </div>
                {selected.renderer_info.actions?.length > 0 && (
                  <div className="my-1 flex flex-wrap gap-1 text-[12px]">
                    {selected.renderer_info.actions.map((a: string) => (
                      <Tag key={a}>{a}</Tag>
                    ))}
                  </div>
                )}
                <div className="text-[12px]">
                  {selected.renderer_info.sprites?.slice(0, 8).map((sp: any, idx: number) => (
                    <div key={idx} className="truncate">
                      <span className="text-hi">{sp.name}</span> → {sp.file} <span className="text-dim">[{sp.frame}]</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </Panel>
        )}
      </div>
    </div>
  );
};
