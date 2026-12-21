import React, { useEffect, useState } from 'react';
import { apiGet } from '../api/client';
import { GtColoredText } from '../utils/gtColor';
import { Btn, Empty, Loading, Panel, Tag, inputCls, num } from '../components/term';

function RendererPreview({ category, name }: { category: string; name: string }) {
  const [state, setState] = useState<'closed' | 'loading' | 'shown' | 'failed'>('closed');
  const open = state !== 'closed';
  return (
    <div className="mt-2">
      <Btn active={open} onClick={() => setState(open ? 'closed' : 'loading')} className="text-[12px]">
        preview
      </Btn>
      {state === 'loading' && (
        <div role="status">
          <Loading>rendering</Loading>
        </div>
      )}
      {state === 'failed' && <div className="text-dim">no artwork to draw</div>}
      {(state === 'loading' || state === 'shown') && (
        <img
          src={`/api/renderers/${category}/${encodeURIComponent(name)}/preview`}
          alt={`${name} preview`}
          onLoad={() => setState('shown')}
          onError={() => setState('failed')}
          className={state === 'shown' ? 'checker-bg mt-1 max-w-full border border-line' : 'h-0'}
        />
      )}
    </div>
  );
}

export const GameDataView: React.FC = () => {
  const [data, setData] = useState<any>(null);
  const [tab, setTab] = useState<'renderers' | 'buffs' | 'pets' | 'loc' | 'iap' | 'tribute'>('renderers');
  const [rendererCat, setRendererCat] = useState('ItemRenderers');
  const [q, setQ] = useState('');

  useEffect(() => {
    apiGet('/api/gamedata').then(setData);
  }, []);

  if (!data) {
    return <Loading>loading gamedata</Loading>;
  }

  const ql = q.toLowerCase();

  const renderers = (data.renderers?.[rendererCat] || [])
    .filter((r: any) => !ql || r.name.toLowerCase().includes(ql) || JSON.stringify(r.sprites).toLowerCase().includes(ql))
    .slice(0, 90);
  const buffs = (data.buffs || []).filter((b: any) => !ql || JSON.stringify(b).toLowerCase().includes(ql));
  const pets = (data.battle_pets || []).filter((p: any) => !ql || JSON.stringify(p).toLowerCase().includes(ql)).slice(0, 120);
  const locEntries = Object.entries(data.localization || {}).filter(
    ([k, v]) => !ql || k.toLowerCase().includes(ql) || String(v).toLowerCase().includes(ql),
  );
  const iap = (data.iap_packs || []).filter((p: any) => !ql || JSON.stringify(p).toLowerCase().includes(ql));
  const players = (data.tribute?.all_players || []).filter((p: string) => !ql || p.toLowerCase().includes(ql));

  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center gap-2">
        {[
          { id: 'renderers', label: `renderers ${(data.counts?.item_renderers || 0) + (data.counts?.npc_renderers || 0) + (data.counts?.tile_renderers || 0) + (data.counts?.weather_renderers || 0) + (data.counts?.world_renderers || 0)}` },
          { id: 'buffs', label: `buffs ${data.buffs?.length || 0}` },
          { id: 'pets', label: `pets ${data.battle_pets?.length || 0}` },
          { id: 'loc', label: `loc ${Object.keys(data.localization || {}).length} + filter` },
          { id: 'iap', label: `iap ${data.iap_packs?.length || 0}` },
          { id: 'tribute', label: `tribute ${data.tribute?.total_players || 0}` },
        ].map((t) => (
          <Btn key={t.id} active={tab === t.id} onClick={() => setTab(t.id as any)}>
            {t.label}
          </Btn>
        ))}
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="filter tab" className={`ml-auto w-[32ch] ${inputCls}`} />
      </div>

      {tab === 'renderers' && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {Object.keys(data.renderers || {}).map((cat) => (
              <Btn key={cat} active={rendererCat === cat} onClick={() => setRendererCat(cat)}>
                {cat} {data.renderers[cat]?.length || 0}
              </Btn>
            ))}
          </div>
          {renderers.length === 0 ? (
            <Empty>no renderers</Empty>
          ) : (
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
              {renderers.map((r: any) => (
                <Panel key={`${rendererCat}/${r.filename}`} title={r.name} right={r.origin === 'cache' && <Tag on>cache hotfix</Tag>}>
                  {r.actions?.length > 0 && (
                    <div className="mb-1 flex flex-wrap gap-1 text-[12px]">
                      {r.actions.map((a: string) => (
                        <Tag key={a}>{a}</Tag>
                      ))}
                    </div>
                  )}
                  <div className="text-[12px]">
                    {r.sprites?.slice(0, 4).map((sp: any, i: number) => (
                      <div key={i} className="truncate">
                        <span className="text-hi">{sp.name || 'sprite'}</span> <span className="text-dim">→</span> {sp.file}{' '}
                        <span className="text-dim">[{sp.frame}]</span>
                      </div>
                    ))}
                  </div>
                  <RendererPreview category={rendererCat} name={r.filename} />
                </Panel>
              ))}
            </div>
          )}
        </div>
      )}

      {tab === 'buffs' &&
        (buffs.length === 0 ? (
          <Empty>no buffs</Empty>
        ) : (
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
            {buffs.map((b: any, idx: number) => (
              <Panel key={idx} title={<GtColoredText text={b.display_name} />} right={`${b.type || b.tag} ${b.id}`}>
                <div className="text-[12px]">
                  <GtColoredText text={b.description} />
                </div>
                <div className="mt-1 text-[11px]">
                  {Object.entries(b.params || {})
                    .filter(([k]) => !['name', 'description', 'buffsPopupDescription', 'icon'].includes(k))
                    .slice(0, 6)
                    .map(([k, v]) => (
                      <div key={k} className="truncate">
                        <span className="text-dim">{k}</span> <span className="text-hi">{String(v)}</span>
                      </div>
                    ))}
                </div>
              </Panel>
            ))}
          </div>
        ))}

      {tab === 'pets' &&
        (pets.length === 0 ? (
          <Empty>no pets</Empty>
        ) : (
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
            {pets.map((p: any, idx: number) => (
              <Panel key={idx} title={p.Name || p.name || p.id || `pet #${idx + 1}`}>
                <div className="text-[12px]">
                  {Object.entries(p)
                    .slice(0, 8)
                    .map(([k, v]) => (
                      <div key={k} className="truncate">
                        <span className="text-dim">{k}</span> {typeof v === 'object' ? JSON.stringify(v) : String(v)}
                      </div>
                    ))}
                </div>
              </Panel>
            ))}
          </div>
        ))}

      {tab === 'loc' && (
        <div className="space-y-3">
          {data.chat_filter?.total_rules > 0 && (
            <Panel title="chat filter  Localization/file.db" right={`${num(data.chat_filter.total_rules)} rules`}>
              <div className="flex flex-wrap gap-x-4">
                {Object.entries(data.chat_filter.by_locale || {}).map(([loc, cnt]) => (
                  <span key={loc}>
                    <span className="text-dim">{loc}</span> <span className="text-hi">{String(cnt)}</span>
                  </span>
                ))}
              </div>
            </Panel>
          )}

          <Panel title="localization" right={locEntries.length} bodyClassName="">
            {locEntries.length === 0 ? (
              <Empty>no strings</Empty>
            ) : (
              locEntries.map(([k, v]) => (
                <div key={k} className="grid grid-cols-[32ch_1fr] gap-3 px-2 py-px hover:bg-bg2">
                  <span className="truncate text-hi">{k}</span>
                  <span className="min-w-0 whitespace-pre-wrap">
                    <GtColoredText text={String(v)} />
                  </span>
                </div>
              ))
            )}
          </Panel>
        </div>
      )}

      {tab === 'iap' && (
        <Panel title="iap store packs" right={iap.length} bodyClassName="">
          <div className="inv grid grid-cols-[1fr_16ch_8ch_10ch] gap-3 px-2">
            <span>id</span>
            <span>type</span>
            <span>tier</span>
            <span className="text-right">price</span>
          </div>
          {iap.length === 0 ? (
            <Empty>no packs</Empty>
          ) : (
            iap.map((p: any, idx: number) => (
              <div key={idx} className="grid grid-cols-[1fr_16ch_8ch_10ch] gap-3 px-2 py-px hover:bg-bg2">
                <span className="truncate text-hi">{p.id}</span>
                <span className="truncate text-dim">{p.type}</span>
                <span>{p.tier}</span>
                <span className="text-right text-hi">${p.price}</span>
              </div>
            ))
          )}
        </Panel>
      )}

      {tab === 'tribute' && (
        <Panel title="hall of fame  player_tribute.dat" right={`${data.tribute?.total_players || 0} players`}>
          {players.length === 0 ? (
            <Empty>no players</Empty>
          ) : (
            <div className="flex flex-wrap gap-x-4">
              {players.map((p: string) => (
                <span key={p}>{p}</span>
              ))}
            </div>
          )}
        </Panel>
      )}
    </div>
  );
};
