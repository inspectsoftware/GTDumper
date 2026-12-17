import React, { useEffect, useState } from 'react';
import { apiGet, apiPost, CdnBucket, formatBytes, GameDataDiffRecord, ItemFull, SpriteDiffRecord } from '../api/client';
import { Btn, Empty, inputCls, Kv, Loading, Panel, Tag } from '../components/term';

interface PreReleaseViewProps {
  onOpenSheet?: (sheetName: string) => void;
}

const CLS_MARK: Record<string, string> = {
  NEW_SPRITE: '+ new',
  MODIFIED_SPRITE: '~ mod',
  REMOVED_SPRITE: '- rem',
};

function ClsTag({ cls }: { cls: string }) {
  if (cls === 'UNRELEASED_PRE_RELEASE') return <span className="inv px-1">LEAK</span>;
  return <span className={cls === 'REMOVED_SPRITE' ? 'text-dim' : 'text-hi'}>{CLS_MARK[cls] ?? cls.toLowerCase()}</span>;
}

function diffLineCls(line: string) {
  if (line.startsWith('+') && !line.startsWith('+++')) return 'text-hi';
  if (line.startsWith('-') && !line.startsWith('---')) return 'text-dim';
  if (line.startsWith('@@')) return 'inv';
  return '';
}

export const PreReleaseView: React.FC<PreReleaseViewProps> = ({ onOpenSheet }) => {
  const [buckets, setBuckets] = useState<CdnBucket[]>([]);
  const [spriteDiffs, setSpriteDiffs] = useState<SpriteDiffRecord[]>([]);
  const [gdDiffs, setGdDiffs] = useState<GameDataDiffRecord[]>([]);
  const [nullItems, setNullItems] = useState<ItemFull[]>([]);
  const [loading, setLoading] = useState(true);
  const [hunting, setHunting] = useState(false);

  const [clsFilter, setClsFilter] = useState<string>('ALL');
  const [sheetFilter, setSheetFilter] = useState<string>('ALL');
  const [selectedDiff, setSelectedDiff] = useState<SpriteDiffRecord | null>(null);
  const [daysBack, setDaysBack] = useState(2);
  const [daysForward, setDaysForward] = useState(1);
  const [extraIds, setExtraIds] = useState('');
  const [activeSubTab, setActiveSubTab] = useState<'sprites' | 'buckets' | 'nulls' | 'gamedata'>('sprites');

  const load = async () => {
    setLoading(true);
    try {
      const res = await apiGet('/api/prerelease');
      setBuckets(res.buckets || []);
      setSpriteDiffs(res.sprite_diffs || []);
      setGdDiffs(res.gamedata_diffs || []);
      setNullItems(res.null_placeholders || []);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const runHunt = async () => {
    setHunting(true);
    try {
      await apiPost('/api/actions/hunt-cdn', {
        days_back: daysBack,
        days_forward: daysForward,
        extra_ids: extraIds,
      });
      await load();
    } finally {
      setHunting(false);
    }
  };

  const uniqueSheets = Array.from(new Set(spriteDiffs.map((d) => d.sheet_name))).sort();
  const filteredSprites = spriteDiffs.filter((d) => {
    if (clsFilter !== 'ALL' && d.classification !== clsFilter) return false;
    if (sheetFilter !== 'ALL' && d.sheet_name !== sheetFilter) return false;
    return true;
  });

  const unreleasedCount = spriteDiffs.filter((d) => d.classification === 'UNRELEASED_PRE_RELEASE').length;

  return (
    <div className="space-y-3 p-3">
      <Panel
        title="pre-release radar"
        right={
          <span className={unreleasedCount > 0 ? 'inv px-1' : ''}>
            {unreleasedCount} unreleased
          </span>
        }
        bodyClassName="space-y-2 p-2"
      >
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1">
            <span className="text-dim">-days</span>
            <input
              type="number"
              min={0}
              max={14}
              value={daysBack}
              onChange={(e) => setDaysBack(Number(e.target.value))}
              className={`${inputCls} w-[6ch]`}
            />
          </label>
          <label className="flex items-center gap-1">
            <span className="text-dim">+days</span>
            <input
              type="number"
              min={0}
              max={7}
              value={daysForward}
              onChange={(e) => setDaysForward(Number(e.target.value))}
              className={`${inputCls} w-[6ch]`}
            />
          </label>
          <input
            type="text"
            placeholder="extra bucket ids, comma sep"
            value={extraIds}
            onChange={(e) => setExtraIds(e.target.value)}
            className={`${inputCls} w-[32ch]`}
          />
          <Btn onClick={runHunt} disabled={hunting} active={hunting}>
            {hunting ? <span className="cursor-blink">hunting cdn </span> : 'run cdn hunt'}
          </Btn>
          <span className="text-[12px] text-dim">probes 0098/0DDMMYYYY[0-9] buckets, diffs 32x32 cells vs baseline</span>
        </div>
        <div className="flex flex-wrap gap-2 border-t border-line pt-2">
          {[
            { id: 'sprites', label: `sprites ${spriteDiffs.length}` },
            { id: 'buckets', label: `buckets ${buckets.length}` },
            { id: 'nulls', label: `null_item ${nullItems.length}` },
            { id: 'gamedata', label: `gamedata ${gdDiffs.length}` },
          ].map((tab) => (
            <Btn key={tab.id} active={activeSubTab === tab.id} onClick={() => setActiveSubTab(tab.id as any)}>
              {tab.label}
            </Btn>
          ))}
        </div>
      </Panel>

      {activeSubTab === 'sprites' && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {['ALL', 'UNRELEASED_PRE_RELEASE', 'NEW_SPRITE', 'MODIFIED_SPRITE', 'REMOVED_SPRITE'].map((cls) => (
                <Btn key={cls} active={clsFilter === cls} onClick={() => setClsFilter(cls)} className="text-[12px]">
                  {cls.replace(/_/g, ' ').toLowerCase()}
                </Btn>
              ))}
            </div>
            <select value={sheetFilter} onChange={(e) => setSheetFilter(e.target.value)} className={inputCls}>
              <option value="ALL">all sheets ({uniqueSheets.length})</option>
              {uniqueSheets.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>

          {loading ? (
            <Loading>loading sprite diffs</Loading>
          ) : filteredSprites.length === 0 ? (
            <Empty>no sprite diffs for this filter. run cdn hunt to scan live and staging buckets.</Empty>
          ) : (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
              {filteredSprites.map((sp) => (
                <button
                  key={sp.id}
                  onClick={() => setSelectedDiff(sp)}
                  className={`flex min-w-0 flex-col border p-1 text-left hover:border-hi hover:bg-bg2 ${
                    sp.classification === 'UNRELEASED_PRE_RELEASE' ? 'border-hi' : 'border-line'
                  }`}
                >
                  <div className="mb-1 flex items-center justify-between gap-1 text-[12px]">
                    <ClsTag cls={sp.classification} />
                    <span className="text-dim">
                      {sp.tx},{sp.ty}
                    </span>
                  </div>
                  <div className="checker-bg flex h-28 w-full items-center justify-center">
                    <img
                      src={`/renders/${sp.new_png || sp.old_png}`}
                      alt={`${sp.sheet_name} (${sp.tx},${sp.ty})`}
                      className="pixelated h-24 w-24 object-contain"
                    />
                  </div>
                  <div className="mt-1 truncate text-hi">{sp.matched_items?.[0]?.name || 'unmapped'}</div>
                  <div className="truncate text-[11px] text-dim">
                    {sp.sheet_name} {sp.changed_pixels}px
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {activeSubTab === 'buckets' && (
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
          {buckets.map((b) => (
            <Panel
              key={b.bucket_id}
              title={b.bucket_id}
              right={<Tag on={!b.is_live_installer}>{b.status}</Tag>}
            >
              <div className="mb-1 break-all text-[12px] text-dim">{b.base_url}</div>
              <Kv k="anchor modified">{b.anchor_last_modified || '-'}</Kv>
              <Kv k="installer size">{b.installer_size ? formatBytes(b.installer_size) : 'cache-only / staging'}</Kv>
              <Kv k="200 ok assets">
                <span className="text-hi">{b.asset_count}</span>
              </Kv>
              <Kv k="installer time">{b.installer_last_modified || '-'}</Kv>
            </Panel>
          ))}
        </div>
      )}

      {activeSubTab === 'nulls' && (
        <Panel title="null_item slots in items.dat" right={`${nullItems.length} armed`} bodyClassName="">
          <div className="max-h-[540px] overflow-y-auto">
            <table className="w-full border-collapse">
              <thead className="sticky top-0">
                <tr className="inv text-left">
                  <th className="px-2 font-normal">id</th>
                  <th className="px-2 font-normal">name</th>
                  <th className="px-2 font-normal">texture</th>
                  <th className="px-2 font-normal">cell</th>
                  <th className="px-2 font-normal">rarity</th>
                  <th className="px-2 font-normal">action</th>
                </tr>
              </thead>
              <tbody>
                {nullItems.map((it) => (
                  <tr key={it.id} className="hover:bg-bg2">
                    <td className="px-2 text-hi">{it.id}</td>
                    <td className="px-2">{it.name}</td>
                    <td className="px-2 text-dim">{it.texture}</td>
                    <td className="px-2 text-dim">
                      {it.texture_x},{it.texture_y}
                    </td>
                    <td className="px-2">{it.rarity}</td>
                    <td className="px-2 text-dim">{it.action_name}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      {activeSubTab === 'gamedata' && (
        <div className="space-y-2">
          {gdDiffs.length === 0 ? (
            <Empty>no live cdn gamedata changes recorded</Empty>
          ) : (
            gdDiffs.map((gd) => (
              <Panel
                key={gd.id}
                title={
                  <>
                    <Tag>{gd.category}</Tag> {gd.asset_path}
                  </>
                }
                right={gd.source}
              >
                <div className="text-[12px] text-dim">{gd.summary}</div>
                {gd.unified_diff && (
                  <pre className="mt-1 max-h-64 overflow-auto border border-line text-[12px]">
                    {gd.unified_diff.split('\n').map((line, i) => (
                      <div key={i} className={`px-2 ${diffLineCls(line)}`}>
                        {line}
                      </div>
                    ))}
                  </pre>
                )}
              </Panel>
            ))
          )}
        </div>
      )}

      {selectedDiff && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-bg p-4" onClick={() => setSelectedDiff(null)}>
          <div className="w-full max-w-2xl border border-hi bg-bg" onClick={(e) => e.stopPropagation()}>
            <header className="flex items-center justify-between gap-3 border-b border-line px-2">
              <span className="flex min-w-0 items-center gap-2 truncate">
                <ClsTag cls={selectedDiff.classification} />
                <span className="text-hi">
                  {selectedDiff.sheet_name} ({selectedDiff.tx},{selectedDiff.ty})
                </span>
                <span className="text-dim">bucket {selectedDiff.bucket_id}</span>
              </span>
              <button onClick={() => setSelectedDiff(null)} className="px-1 hover:inv">
                ×
              </button>
            </header>

            <div className="grid grid-cols-3 gap-2 p-2">
              {[
                { label: 'before', png: selectedDiff.old_png, note: `${selectedDiff.old_pixels} px` },
                { label: 'after', png: selectedDiff.new_png, note: `${selectedDiff.new_pixels} px` },
                { label: 'diff', png: selectedDiff.diff_png, note: `${selectedDiff.changed_pixels} changed` },
              ].map((cell) => (
                <div key={cell.label} className="border border-line">
                  <div className="inv px-2">{cell.label}</div>
                  <div className="checker-bg flex h-36 items-center justify-center">
                    <img src={`/renders/${cell.png}`} alt={cell.label} className="pixelated h-32 w-32 object-contain" />
                  </div>
                  <div className="px-2 text-[12px] text-dim">{cell.note}</div>
                </div>
              ))}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-2 py-1">
              <div className="min-w-0 text-[12px]">
                {selectedDiff.matched_items?.length > 0 ? (
                  <>
                    <span className="text-dim">items.dat: </span>
                    {selectedDiff.matched_items.map((m) => (
                      <span key={m.id} className="mr-2 text-hi">
                        #{m.id} {m.name}
                      </span>
                    ))}
                  </>
                ) : (
                  <span>
                    <span className="inv px-1">LEAK</span> <span className="text-hi">not referenced by any item</span>
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                {onOpenSheet && (
                  <Btn
                    onClick={() => {
                      const sheet = selectedDiff.sheet_name;
                      setSelectedDiff(null);
                      onOpenSheet(sheet);
                    }}
                  >
                    open sheet →
                  </Btn>
                )}
                <a
                  href={`/renders/${selectedDiff.new_png}`}
                  download={`${selectedDiff.sheet_name}_${selectedDiff.tx}_${selectedDiff.ty}.png`}
                  className="border border-line px-2 hover:border-hi hover:text-hi"
                >
                  download 4x png
                </a>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
