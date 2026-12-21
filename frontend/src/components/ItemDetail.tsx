import React, { useEffect, useState } from 'react';
import { apiGet, ItemDetailData, SpliceNode, SpliceTree } from '../api/client';
import { GtColoredText } from '../utils/gtColor';
import { Btn, Kv, Loading, Panel, Tag } from './term';

interface Props {
  itemId: number;
  onClose: () => void;
  onOpenItem: (id: number) => void;
  onOpenSheet?: (sheet: string) => void;
}

const plain = (markdown: string) => markdown.replace(/\*\*|`/g, '');

export const ItemDetail: React.FC<Props> = ({ itemId, onClose, onOpenItem, onOpenSheet }) => {
  const [data, setData] = useState<ItemDetailData | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let stale = false;
    setData(null);
    setError('');
    apiGet<ItemDetailData>(`/api/items/${itemId}`).then(
      (d) => !stale && setData(d),
      () => !stale && setError(`could not load item #${itemId}`)
    );
    return () => {
      stale = true;
    };
  }, [itemId]);

  const close = (
    <button onClick={onClose} className="px-1 hover:inv" aria-label="close item">
      ×
    </button>
  );
  const frame = 'self-start xl:sticky xl:top-0';

  if (!data) {
    return (
      <Panel title={`#${itemId}`} right={close} className={frame}>
        {error ? <span role="alert">! {error}</span> : <Loading>loading item</Loading>}
      </Panel>
    );
  }

  const { item, obtain, release_status: release, lifecycle } = data;
  return (
    <Panel title={`#${item.id} ${item.name}`} right={close} className={frame} bodyClassName="space-y-3 p-2">
      <ItemPreview key={item.id} id={item.id} name={item.name} />

      <div>
        <Kv k="status" width="w-[12ch]">
          <span className="text-hi">{release.label.toLowerCase()}</span>
          <span className="text-dim"> {release.projected}</span>
        </Kv>
        <Kv k="kind" width="w-[12ch]">
          {item.action_name}
          {item.clothing_name ? ` / ${item.clothing_name}` : ''} / {item.collision_name}
        </Kv>
        <Kv k="rarity" width="w-[12ch]">
          {item.rarity} {item.tier && <Tag on>{item.tier_name}</Tag>}
        </Kv>
      </div>

      {item.info && item.info !== 'No info.' && (
        <div className="border border-line px-2 py-1">
          <GtColoredText text={item.info} />
        </div>
      )}

      <Section title="how to get">
        {obtain.methods.map((m) => (
          <div key={m}>· {plain(m)}</div>
        ))}
        <div>
          <span className="text-dim">price </span>
          <span className="text-hi">{plain(obtain.price)}</span>
        </div>
        {obtain.notes.map((n) => (
          <div key={n} className="text-dim">
            {plain(n)}
          </div>
        ))}
      </Section>

      {lifecycle.timeline.length > 0 && (
        <Section title="timeline">
          <ol>
            {lifecycle.timeline.map((step, i) => (
              <li key={i} className="grid grid-cols-[17ch_minmax(0,1fr)] gap-x-2">
                <span className="text-dim">{step.date.replace(' UTC', '')}</span>
                <span className="break-words">
                  <span className="text-hi">{step.stage.toLowerCase()}</span> {plain(step.detail)}
                </span>
              </li>
            ))}
          </ol>
        </Section>
      )}

      <Splicing key={`s${item.id}`} id={item.id} onOpenItem={onOpenItem} />

      <Section title="raw fields">
        {(
          [
            ['coords', `(${item.texture_x}, ${item.texture_y})`],
            ['break hits', String(Math.round((item.break_hits || 0) / 6))],
            ['grow time', `${item.grow_time}s`],
            ['max stack', String(item.max_amount)],
            ['spread', String(item.spread_type)],
            ['extra file', item.extra_file || '-'],
            ['renderer', item.renderer_file || '-'],
            ['hit fx', item.hit_fx_name ? `${item.hit_fx_name} (${item.hit_fx_duration_ms}ms)` : '-'],
          ] as const
        ).map(([k, v]) => (
          <Kv key={k} k={k} width="w-[12ch]">
            <span className="text-hi">{v}</span>
          </Kv>
        ))}
        {item.texture && (
          <Kv k="texture" width="w-[12ch]">
            {onOpenSheet ? (
              <button onClick={() => onOpenSheet(item.texture)} className="lnk text-left">
                {item.texture} → sheet
              </button>
            ) : (
              item.texture
            )}
          </Kv>
        )}
        {item.flag_names?.length > 0 && (
          <div className="mt-1 flex flex-wrap gap-1 text-[12px]">
            {item.flag_names.map((flag) => (
              <Tag key={flag}>{flag}</Tag>
            ))}
          </div>
        )}
      </Section>
    </Panel>
  );
};

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-line pt-1">
      <h3 className="text-dim">{title}</h3>
      {children}
    </section>
  );
}

function ItemPreview({ id, name }: { id: number; name: string }) {
  const [animated, setAnimated] = useState(true);
  const [loading, setLoading] = useState(true);
  const [card, setCard] = useState(false);

  return (
    <div>
      <div className="checker-bg relative flex min-h-44 items-center justify-center border border-line">
        {animated ? (
          <img
            src={`/api/items/${id}/animate.gif`}
            alt={`${name}, animated`}
            onLoad={() => setLoading(false)}
            onError={() => setAnimated(false)}
            className={`max-w-full ${loading ? 'opacity-0' : ''}`}
          />
        ) : (
          <img src={`/api/items/${id}/icon.png?scale=4`} alt={name} className="pixelated h-32 w-32 object-contain" />
        )}
        {animated && loading && (
          <div className="absolute inset-0 flex items-center justify-center" role="status">
            <Loading>rendering</Loading>
          </div>
        )}
      </div>
      <Btn active={card} onClick={() => setCard(!card)} className="mt-1 text-[12px]">
        full item card
      </Btn>
      {card && <img src={`/api/items/${id}/showitem.gif`} alt={`${name}: stats, price and avatar preview`} className="mt-1 max-w-full" />}
    </div>
  );
}

function Splicing({ id, onOpenItem }: { id: number; onOpenItem: (id: number) => void }) {
  const [tree, setTree] = useState<SpliceTree | null>(null);

  useEffect(() => {
    let stale = false;
    apiGet<SpliceTree>(`/api/items/${id}/recipe`).then(
      (t) => !stale && setTree(t),
      () => {}
    );
    return () => {
      stale = true;
    };
  }, [id]);

  if (!tree || (!tree.is_spliceable && tree.used_in.length === 0)) return null;
  return (
    <Section title={tree.is_spliceable ? `splicing, ${tree.total_steps} steps` : 'splicing'}>
      {tree.is_spliceable && (
        <>
          <ul>
            {tree.tree.children.map((child, i) => (
              <SpliceBranch key={i} node={child} onOpenItem={onOpenItem} />
            ))}
          </ul>
          <div className="mt-1 text-dim">
            base seeds: {tree.base_ingredients.map((b) => `${b.name} ×${b.count}`).join(', ')}
          </div>
        </>
      )}
      {tree.used_in.length > 0 && (
        <div className="mt-1 flex flex-wrap gap-x-3">
          <span className="text-dim">used in</span>
          {tree.used_in.map((u) => (
            <button key={u.id} className="lnk" onClick={() => onOpenItem(u.id)}>
              {u.name}
            </button>
          ))}
        </div>
      )}
    </Section>
  );
}

function SpliceBranch({ node, onOpenItem }: { node: SpliceNode; onOpenItem: (id: number) => void }) {
  const label = (
    <>
      {node.name} <span className="text-dim">r{node.rarity}</span>
    </>
  );
  if (node.children.length === 0) {
    return (
      <li className="pl-[2ch]">
        <button className="hover:text-hi" onClick={() => onOpenItem(node.id)}>
          {label}
        </button>
      </li>
    );
  }
  return (
    <li>
      <details>
        <summary className="cursor-pointer marker:text-dim hover:text-hi">{label}</summary>
        <ul className="ml-[1ch] border-l border-line pl-[2ch]">
          <li>
            <button className="lnk" onClick={() => onOpenItem(node.id)}>
              open {node.name}
            </button>
          </li>
          {node.children.map((child, i) => (
            <SpliceBranch key={i} node={child} onOpenItem={onOpenItem} />
          ))}
        </ul>
      </details>
    </li>
  );
}
