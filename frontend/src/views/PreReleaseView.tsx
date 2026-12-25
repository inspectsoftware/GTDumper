import React, { useEffect, useState } from 'react';
import { apiGet, apiPost, CdnBucket, formatBytes, GameDataDiffRecord, ItemFull, Leak, LeakCounts, ProbableItem } from '../api/client';
import { LeakGrid, ProbableItems, ShownSprite, SpriteChanges, SpriteDialog } from '../components/Leaks';
import { Btn, Empty, inputCls, Kv, Loading, Panel, Tag } from '../components/term';

interface PreReleaseViewProps {
  onOpenSheet?: (sheetName: string) => void;
  onOpenItem?: (id: number) => void;
}

function diffLineCls(line: string) {
  if (line.startsWith('+') && !line.startsWith('+++')) return 'text-hi';
  if (line.startsWith('-') && !line.startsWith('---')) return 'text-dim';
  if (line.startsWith('@@')) return 'inv';
  return '';
}

export const PreReleaseView: React.FC<PreReleaseViewProps> = ({ onOpenSheet, onOpenItem }) => {
  const [buckets, setBuckets] = useState<CdnBucket[]>([]);
  const [leaks, setLeaks] = useState<Leak[]>([]);
  const [counts, setCounts] = useState<LeakCounts | null>(null);
  const [groups, setGroups] = useState<ProbableItem[]>([]);
  const [gdDiffs, setGdDiffs] = useState<GameDataDiffRecord[]>([]);
  const [nullItems, setNullItems] = useState<ItemFull[]>([]);
  const [loading, setLoading] = useState(true);
  const [hunting, setHunting] = useState(false);

  const [selectedDiff, setSelectedDiff] = useState<ShownSprite | null>(null);
  const [daysBack, setDaysBack] = useState(2);
  const [daysForward, setDaysForward] = useState(1);
  const [extraIds, setExtraIds] = useState('');
  const [activeSubTab, setActiveSubTab] = useState<'leaks' | 'groups' | 'changes' | 'buckets' | 'nulls' | 'gamedata'>('leaks');

  const load = async () => {
    setLoading(true);
    try {
      const res = await apiGet('/api/prerelease');
      setBuckets(res.buckets || []);
      setLeaks(res.leaks || []);
      setCounts(res.leak_counts);
      setGroups(res.groups || []);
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

  return (
    <div className="space-y-3 p-3">
      <Panel
        title="pre-release radar"
        right={
          <span className={counts?.unreleased ? 'inv px-1' : ''}>
            {counts?.unreleased ?? 0} unreleased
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
          <span className="text-[12px] text-dim">probes 0098/ buckets named by date, diffs 32x32 cells vs baseline</span>
        </div>
        <div className="flex flex-wrap gap-2 border-t border-line pt-2">
          {[
            { id: 'leaks', label: `leaks ${leaks.length}` },
            { id: 'groups', label: `probable items ${groups.length}` },
            { id: 'changes', label: 'other sprite changes' },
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

      {activeSubTab === 'leaks' &&
        (loading ? <Loading>loading leaks</Loading> : <LeakGrid leaks={leaks} counts={counts} onSelect={setSelectedDiff} />)}

      {activeSubTab === 'groups' &&
        (loading ? <Loading>grouping leaks</Loading> : <ProbableItems groups={groups} onSelect={setSelectedDiff} />)}

      {activeSubTab === 'changes' && <SpriteChanges onSelect={setSelectedDiff} />}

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
        <SpriteDialog sprite={selectedDiff} onClose={() => setSelectedDiff(null)} onOpenSheet={onOpenSheet} onOpenItem={onOpenItem} />
      )}
    </div>
  );
};
