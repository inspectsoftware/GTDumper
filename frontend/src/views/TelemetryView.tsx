import React, { useEffect, useState } from 'react';
import { apiGet, apiPost, formatBytes } from '../api/client';
import { HealthList } from '../components/Health';
import { Btn, Kv, Loading, Panel, num } from '../components/term';

interface PlayerSample {
  created_at: number;
  online_users: number;
}

const DAY_S = 86400;
const GAP_S = 1800;

function splitAtGaps(samples: PlayerSample[]): PlayerSample[][] {
  const runs: PlayerSample[][] = [];
  for (const s of samples) {
    const run = runs.at(-1);
    if (run && s.created_at - run[run.length - 1].created_at <= GAP_S) run.push(s);
    else runs.push([s]);
  }
  return runs;
}

export const TelemetryView: React.FC = () => {
  const [data, setData] = useState<any>(null);
  const [polling, setPolling] = useState(false);

  const load = async () => {
    const res = await apiGet('/api/telemetry');
    setData(res);
  };

  useEffect(() => {
    load();
  }, []);

  const pollNow = async () => {
    setPolling(true);
    try {
      await apiPost('/api/actions/poll-telemetry');
      await load();
    } finally {
      setPolling(false);
    }
  };

  if (!data?.latest) {
    return <Loading>loading telemetry</Loading>;
  }

  const latest = data.latest;
  const gt1 = latest.server_data?.growtopia1;
  const gt2 = latest.server_data?.growtopia2;
  const det = latest.detail;
  const ios = latest.stores?.ios;
  const win = latest.stores?.windows;
  const mac = latest.stores?.macos;
  const android = latest.stores?.android;
  const samples: PlayerSample[] = [...(data.history || [])].reverse();
  const counts = samples.map((h) => h.online_users);
  const maxU = Math.max(...counts, 0);
  const minU = counts.length ? Math.min(...counts) : 0;
  const span = Math.max(maxU - minU, 1);
  const end = Date.now() / 1000;
  const at = (h: PlayerSample) => ({
    x: Math.max(0, 1 - (end - h.created_at) / DAY_S) * 600,
    y: 110 - ((h.online_users - minU) / span) * 90,
  });
  const runs = splitAtGaps(samples);

  return (
    <div className="space-y-3 p-3">
      <div className="flex items-center justify-between gap-3">
        <span>
          <span className="text-hi">telemetry</span>
          <span className="text-dim"> server_data.php · stores · cdn redirects</span>
        </span>
        <Btn onClick={pollNow} disabled={polling} active={polling}>
          {polling ? 'polling…' : 'poll all'}
        </Btn>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
        <Panel title="players online, last 24 h" right={<span className="text-hi">{num(det?.online_user)}</span>} className="lg:col-span-7">
          <svg
            viewBox="0 0 600 120"
            preserveAspectRatio="none"
            className="h-32 w-full"
            role="img"
            aria-label={
              samples.length
                ? `Players online over the last 24 hours, between ${num(minU)} and ${num(maxU)}`
                : 'No player samples in the last 24 hours'
            }
          >
            {[20, 65, 110].map((y) => (
              <line key={y} x1="0" x2="600" y1={y} y2={y} className="stroke-line" strokeWidth="1" vectorEffect="non-scaling-stroke" />
            ))}
            {runs.map((run) => (
              <polyline
                key={run[0].created_at}
                fill="none"
                className="stroke-hi"
                strokeWidth="1.5"
                strokeLinecap="round"
                vectorEffect="non-scaling-stroke"
                points={(run.length > 1 ? run : [run[0], run[0]]).map((h) => `${at(h).x.toFixed(1)},${at(h).y.toFixed(1)}`).join(' ')}
              />
            ))}
          </svg>
          <div className="flex justify-between text-[11px] text-dim">
            <span>24 h ago</span>
            <span>{samples.length ? `min ${num(minU)} max ${num(maxU)}` : 'no samples in this period'}</span>
            <span>now</span>
          </div>
        </Panel>

        <Panel
          title={`wotd ${det?.wotd_name ?? ''}`}
          right={
            det?.wotd_url && (
              <a href={det.wotd_url} target="_blank" rel="noreferrer" className="lnk">
                open →
              </a>
            )
          }
          className="lg:col-span-5"
        >
          {det?.wotd_url && <img src={det.wotd_url} alt={det.wotd_name} className="h-40 w-full border border-line object-cover" />}
        </Panel>
      </div>

      {data.health && (
        <Panel title="tracker health">
          <HealthList health={data.health} />
        </Panel>
      )}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
        <Panel title={`ios app store v${ios?.version ?? ''}`}>
          <Kv k="released" width="w-[10ch]">
            {ios?.release_date ? new Date(ios.release_date).toLocaleString() : '—'}
          </Kv>
          <Kv k="size" width="w-[10ch]">
            {formatBytes(ios?.file_size_bytes || 0)}
          </Kv>
          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap border border-line p-2 text-[12px]">
            {ios?.release_notes || 'no release notes'}
          </pre>
        </Panel>

        <Panel title={`android google play ${android?.version ? `v${android.version}` : ''}`}>
          <Kv k="updated" width="w-[10ch]">
            {android?.updated_on || '—'}
          </Kv>
          {android?.store_url && (
            <a href={android.store_url} target="_blank" rel="noreferrer" className="lnk">
              store page →
            </a>
          )}
        </Panel>

        {[
          { title: 'windows installer', s: win },
          { title: 'macos dmg', s: mac },
        ].map(({ title, s }) => (
          <Panel key={title} title={title}>
            <Kv k="bucket" width="w-[10ch]">
              <span className="text-hi">{s?.cdn_bucket}</span>
            </Kv>
            <Kv k="size" width="w-[10ch]">
              {formatBytes(s?.content_length || 0)}
            </Kv>
            <Kv k="modified" width="w-[10ch]">
              {s?.last_modified}
            </Kv>
            <Kv k="etag" width="w-[10ch]">
              {s?.etag || '—'}
            </Kv>
            <div className="mt-1 break-all text-[11px] text-dim">{s?.target_url}</div>
          </Panel>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {[
          { label: 'growtopia1.com/growtopia/server_data.php', d: gt1 },
          { label: 'growtopia2.com/growtopia/server_data.php', d: gt2 },
        ].map(({ label, d }) => (
          <Panel key={label} title={label} bodyClassName="p-0">
            <pre className="max-h-60 overflow-auto p-2 text-[12px]">{d?.raw || 'unavailable'}</pre>
          </Panel>
        ))}
      </div>
    </div>
  );
};
