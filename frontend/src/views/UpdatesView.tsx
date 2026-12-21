import React, { useEffect, useState } from 'react';
import { apiGet, ArchivedVersion, ItemsDiff, Recap } from '../api/client';
import { Btn, Empty, inputCls, Loading, num, Panel, Tag } from '../components/term';

interface Props {
  onOpenItem: (id: number) => void;
}

const versionLabel = (v: ArchivedVersion) =>
  `#${v.id} · ${new Date(v.created_at * 1000).toLocaleDateString('en-GB')} · ${num(v.item_count)} items (v${v.version})`;

export const UpdatesView: React.FC<Props> = ({ onOpenItem }) => {
  const [versions, setVersions] = useState<ArchivedVersion[] | null>(null);
  const [tab, setTab] = useState<'recap' | 'compare'>('recap');

  useEffect(() => {
    apiGet<{ versions: ArchivedVersion[] }>('/api/versions').then(
      (r) => setVersions(r.versions),
      () => setVersions([])
    );
  }, []);

  if (!versions) return <Loading>loading archived versions</Loading>;
  if (versions.length < 2) {
    return <Empty>only one items.dat version is archived so far. recaps and comparisons start with the next game update.</Empty>;
  }
  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Btn active={tab === 'recap'} onClick={() => setTab('recap')}>
          recap
        </Btn>
        <Btn active={tab === 'compare'} onClick={() => setTab('compare')}>
          compare versions
        </Btn>
        <span className="text-dim">{versions.length} versions archived</span>
      </div>
      {tab === 'recap' ? (
        <RecapPanel versions={versions} onOpenItem={onOpenItem} />
      ) : (
        <ComparePanel versions={versions} onOpenItem={onOpenItem} />
      )}
    </div>
  );
};

function VersionSelect({ label, versions, value, onChange }: { label: string; versions: ArchivedVersion[]; value: number; onChange: (id: number) => void }) {
  return (
    <label className="flex items-center gap-2">
      <span className="text-dim">{label}</span>
      <select value={value} onChange={(e) => onChange(Number(e.target.value))} className={inputCls}>
        {versions.map((v) => (
          <option key={v.id} value={v.id}>
            {versionLabel(v)}
          </option>
        ))}
      </select>
    </label>
  );
}

function useFetched<T>(path: string): { data: T | null; error: string } {
  const [state, setState] = useState<{ path: string; data: T | null; error: string }>({ path: '', data: null, error: '' });
  useEffect(() => {
    let stale = false;
    apiGet<T>(path).then(
      (data) => !stale && setState({ path, data, error: '' }),
      (err: Error) => !stale && setState({ path, data: null, error: err.message })
    );
    return () => {
      stale = true;
    };
  }, [path]);
  return state.path === path ? state : { data: null, error: '' };
}

function RecapPanel({ versions, onOpenItem }: { versions: ArchivedVersion[]; onOpenItem: (id: number) => void }) {
  const [version, setVersion] = useState(versions[0].id);
  const { data: recap, error } = useFetched<Recap>(`/api/recap?version=${version}`);

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <VersionSelect label="update" versions={versions.slice(0, -1)} value={version} onChange={setVersion} />
        <a href={`/api/recap.png?version=${version}`} download={`growtopia-update-${version}.png`} className="lnk">
          image
        </a>
        <a href={`/api/recap.md?version=${version}`} download={`growtopia-update-${version}.md`} className="lnk">
          markdown
        </a>
      </div>
      {error && <div role="alert">! {error}</div>}
      {!recap && !error && <Loading>building the recap</Loading>}
      {recap && (
        <>
          <p className="text-hi">{recap.summary}</p>
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <Panel title="new items" right={recap.items.length} bodyClassName="" className="self-start">
              {recap.items.length === 0 && <Empty>none</Empty>}
              {recap.items.map((it) => (
                <button
                  key={it.id}
                  onClick={() => onOpenItem(it.id)}
                  className="grid w-full grid-cols-[2.25rem_minmax(0,1fr)] items-center gap-x-2 px-2 py-px text-left hover:bg-bg2"
                >
                  <img
                    src={`/api/items/${it.id}/icon.png?scale=2`}
                    alt=""
                    loading="lazy"
                    className="pixelated checker-bg h-8 w-8 object-contain"
                  />
                  <span className="min-w-0">
                    <span className="block truncate">
                      <span className="text-dim">#{it.id}</span> {it.old_name && <span className="text-dim">{it.old_name} → </span>}
                      <span className="text-hi">{it.name}</span>
                    </span>
                    <span className="block truncate text-[12px] text-dim">
                      {[it.type, it.price, it.leaked_days_before !== null && `leaked ${it.leaked_days_before}d earlier`].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                </button>
              ))}
            </Panel>
            <div className="space-y-3">
              <Panel title="still unreleased" right={recap.leaks.length}>
                {recap.leaks.length === 0 ? (
                  <span className="text-dim">none</span>
                ) : (
                  <div className="grid grid-cols-[repeat(auto-fill,3rem)] gap-1">
                    {recap.leaks.map((l) => (
                      <img
                        key={l.id}
                        src={`/renders/${l.new_png}`}
                        alt={`${l.sheet_name} ${l.tx},${l.ty}`}
                        title={`${l.sheet_name} (${l.tx},${l.ty})`}
                        loading="lazy"
                        className="pixelated checker-bg h-12 w-12 border border-line object-contain"
                      />
                    ))}
                  </div>
                )}
              </Panel>
              <TextList title="data changes" rows={recap.gamedata.map((g) => [g.file, g.summary])} />
              <TextList title="new store packs" rows={recap.packs.map((p) => [p.title, `$${p.price}`])} />
              <TextList title="client and code" rows={recap.code.map((c) => [c.title, c.summary])} />
            </div>
          </div>
        </>
      )}
    </>
  );
}

function TextList({ title, rows }: { title: string; rows: [string, string][] }) {
  if (rows.length === 0) return null;
  return (
    <Panel title={title} right={rows.length}>
      <ul>
        {rows.map(([name, note], i) => (
          <li key={i} className="break-words">
            <span className="text-hi">{name}</span> <span className="text-dim">{note}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

const CHANGE_GROUPS = [
  { key: 'added', label: 'added', mark: '+' },
  { key: 'un_nulled', label: 'filled slots', mark: '!' },
  { key: 'renamed', label: 'renamed', mark: '~' },
  { key: 'modified', label: 'changed', mark: '~' },
  { key: 'removed', label: 'removed', mark: '-' },
] as const;

const shown = (value: unknown) => {
  const text = Array.isArray(value) ? value.join('/') : String(value ?? '');
  return text === '' ? '(empty)' : text.length > 80 ? `${text.slice(0, 80)}…` : text;
};

function ComparePanel({ versions, onOpenItem }: { versions: ArchivedVersion[]; onOpenItem: (id: number) => void }) {
  const [older, setOlder] = useState(versions[1].id);
  const [newer, setNewer] = useState(versions[0].id);
  const [hideSeeds, setHideSeeds] = useState(true);
  const { data: diff, error } = useFetched<ItemsDiff>(`/api/versions/compare?old=${older}&new=${newer}`);

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <VersionSelect label="from" versions={versions} value={older} onChange={setOlder} />
        <VersionSelect label="to" versions={versions} value={newer} onChange={setNewer} />
        <Btn
          onClick={() => {
            setOlder(newer);
            setNewer(older);
          }}
        >
          swap
        </Btn>
        <Btn active={hideSeeds} onClick={() => setHideSeeds(!hideSeeds)}>
          hide seeds
        </Btn>
      </div>
      {error && <div role="alert">! {error}</div>}
      {!diff && !error && <Loading>comparing</Loading>}
      {diff &&
        CHANGE_GROUPS.map((group) => {
          const entries = diff[group.key].filter((e) => !hideSeeds || !e.item.is_seed);
          if (entries.length === 0) return null;
          return (
            <Panel key={group.key} title={group.label} right={entries.length} bodyClassName="">
              {entries.map((e) => (
                <button key={e.id} onClick={() => onOpenItem(e.id)} className="block w-full px-2 py-px text-left hover:bg-bg2">
                  <span className="text-dim">{group.mark} </span>
                  <span className="text-dim">#{e.id}</span> {e.old_name && <span className="text-dim">{e.old_name} → </span>}
                  <span className="text-hi">{e.item.name}</span>
                  {group.key === 'modified' &&
                    Object.entries(e.changes ?? {}).map(([field, c]) => (
                      <span key={field} className="block break-words pl-[4ch] text-[12px]">
                        <Tag>{field}</Tag> <span className="text-dim">{shown(c.old)}</span> → {shown(c.new)}
                      </span>
                    ))}
                </button>
              ))}
            </Panel>
          );
        })}
      {diff && CHANGE_GROUPS.every((g) => diff[g.key].length === 0) && <Empty>these versions are identical</Empty>}
    </>
  );
}
