import React, { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost, connectEventSocket, OverviewData, timeAgo } from './api/client';
import { CommandPalette } from './components/CommandPalette';
import { quietTrackers } from './components/Health';
import { Meter, num } from './components/term';
import { viewKey, VIEWS } from './components/views';
import { AutomationView } from './views/AutomationView';
import { DiffStudioView } from './views/DiffStudioView';
import { FeaturesCodeView } from './views/FeaturesCodeView';
import { GameDataView } from './views/GameDataView';
import { ItemsView } from './views/ItemsView';
import { OverviewView } from './views/OverviewView';
import { PreReleaseView } from './views/PreReleaseView';
import { SpritesView } from './views/SpritesView';
import { TelemetryView } from './views/TelemetryView';
import { UpdatesView } from './views/UpdatesView';

export type Action = 'full-scan' | 'hunt-cdn' | 'poll-telemetry' | 'sync-local';

const FKEYS: { key: string; action: Action; label: string }[] = [
  { key: 'F2', action: 'hunt-cdn', label: 'hunt cdn' },
  { key: 'F3', action: 'full-scan', label: 'full sweep' },
  { key: 'F4', action: 'poll-telemetry', label: 'poll telemetry' },
  { key: 'F5', action: 'sync-local', label: 'sync local' },
];

const tabFromHash = () => {
  const id = location.hash.slice(1);
  return VIEWS.some((v) => v.id === id) ? id : 'overview';
};

const isTyping = (e: KeyboardEvent) => {
  const el = e.target as HTMLElement | null;
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
};

export const App: React.FC = () => {
  const [tab, setTab] = useState(tabFromHash);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [jumpItemId, setJumpItemId] = useState<number | null>(null);
  const [jumpSheet, setJumpSheet] = useState<string | null>(null);
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [wsUp, setWsUp] = useState(false);
  const [busy, setBusy] = useState<Action | null>(null);
  const [toast, setToast] = useState<{ title: string; summary: string } | null>(null);

  const navigate = useCallback((id: string) => {
    location.hash = id;
  }, []);

  const jumpToItem = useCallback((id: number) => {
    setJumpItemId(id);
    location.hash = 'items';
  }, []);

  const jumpToSheet = useCallback((name: string) => {
    setJumpSheet(name);
    location.hash = 'sprites';
  }, []);

  const load = useCallback(() => apiGet<OverviewData>('/api/overview').then(setOverview, () => {}), []);

  const run = useCallback(
    async (action: Action) => {
      setBusy(action);
      try {
        await apiPost(`/api/actions/${action}`);
        await load();
      } finally {
        setBusy(null);
      }
    },
    [load]
  );

  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    load();
    return connectEventSocket((msg) => {
      if (msg.type === 'event' && msg.data) {
        setToast({ title: msg.data.title, summary: msg.data.summary });
        load();
      } else if (msg.type === 'telemetry' || msg.type === 'cdn_hunt') {
        load();
      }
    }, setWsUp);
  }, [load]);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
        return;
      }
      if (e.key === 'Escape') {
        setPaletteOpen(false);
        return;
      }
      const fkey = FKEYS.find((f) => f.key === e.key);
      if (fkey) {
        e.preventDefault();
        if (!busy) run(fkey.action);
        return;
      }
      if (paletteOpen || isTyping(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      const view = VIEWS.find((_, i) => viewKey(i) === e.key);
      if (view) navigate(view.id);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, paletteOpen, run, navigate]);

  return (
    <div className="flex h-screen flex-col overflow-hidden">
      <Header data={overview} wsUp={wsUp} />

      <div className="flex min-h-0 flex-1 border-y border-line">
        <nav className="flex w-[24ch] shrink-0 flex-col border-r border-line py-1">
          {VIEWS.map((v, i) => {
            const active = tab === v.id;
            const count = v.id === 'prerelease' ? overview?.prerelease.leaks.unreleased : undefined;
            return (
              <button
                key={v.id}
                onClick={() => navigate(v.id)}
                aria-current={active ? 'page' : undefined}
                className={`flex justify-between px-2 text-left ${active ? 'inv' : 'hover:bg-bg2'}`}
              >
                <span>
                  <span className={active ? '' : 'text-dim'}>{viewKey(i)} </span>
                  {v.label}
                </span>
                {count ? <span>{count}</span> : null}
              </button>
            );
          })}
          <button onClick={() => setPaletteOpen(true)} className="mt-auto px-2 text-left text-dim hover:text-hi">
            ^K search
          </button>
        </nav>

        <main className="min-w-0 flex-1 overflow-auto">
          {tab === 'overview' && <OverviewView data={overview} onNavigate={navigate} onOpenSheet={jumpToSheet} />}
          {tab === 'prerelease' && <PreReleaseView onOpenSheet={jumpToSheet} onOpenItem={jumpToItem} />}
          {tab === 'items' && <ItemsView initialItemId={jumpItemId} onOpenSheet={jumpToSheet} />}
          {tab === 'sprites' && <SpritesView initialSheet={jumpSheet} />}
          {tab === 'features' && <FeaturesCodeView />}
          {tab === 'gamedata' && <GameDataView />}
          {tab === 'telemetry' && <TelemetryView />}
          {tab === 'diff' && <DiffStudioView />}
          {tab === 'automation' && <AutomationView />}
          {tab === 'updates' && <UpdatesView onOpenItem={jumpToItem} />}
        </main>
      </div>

      <footer className="flex shrink-0 overflow-hidden whitespace-nowrap">
        {FKEYS.map((f) => (
          <button key={f.key} onClick={() => !busy && run(f.action)} className="flex">
            <span className="px-1 text-hi">{f.key}</span>
            <span className="w-[16ch] bg-sel px-1 text-left text-hi">{busy === f.action ? 'running…' : f.label}</span>
          </button>
        ))}
        {toast ? (
          <span role="status" className="inv ml-2 truncate px-2">
            » {toast.title} — {toast.summary}
          </span>
        ) : (
          <span className="px-2 text-dim">0-9 views · ^K search · alt+←/→ back/fwd</span>
        )}
      </footer>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onNavigate={navigate}
        onJumpToItem={jumpToItem}
        onJumpToSheet={jumpToSheet}
        onAction={run}
      />
    </div>
  );
};

function Header({ data, wsUp }: { data: OverviewData | null; wsUp: boolean }) {
  if (!data) return <div className="cursor-blink h-[4.65em] shrink-0 px-3 py-1 text-dim">gtdumper </div>;
  const gt1 = data.telemetry?.server_data?.growtopia1;
  const gt2 = data.telemetry?.server_data?.growtopia2;
  const pre = data.prerelease;
  const quiet = quietTrackers(data.health);
  return (
    <div className="grid shrink-0 grid-cols-1 gap-x-8 px-3 py-1 lg:grid-cols-2">
      <div>
        <Meter
          label="Leak"
          value={pre.leaks.unreleased}
          max={pre.leaks.total}
          note={`${pre.leaks.unreleased} unreleased, ${pre.leaks.released} released since`}
        />
        <Meter
          label="Stage"
          value={pre.staging_buckets_count}
          max={pre.cdn_buckets_count}
          note={`${pre.staging_buckets_count}/${pre.cdn_buckets_count} buckets`}
        />
        <Meter
          label="Null"
          value={data.items.null_placeholders}
          max={data.items.total}
          note={`${data.items.null_placeholders}/${num(data.items.total)} items`}
        />
      </div>
      <div className="min-w-0">
        <div className="truncate">
          <span className="text-dim">Players: </span>
          <span className="text-hi">{num(data.telemetry?.detail?.online_user)}</span>
          <span className="text-dim">  Maint: </span>
          {gt1?.maint_active ? <span className="inv">ON</span> : 'off'}
          <span className="text-dim">  Client: </span>ios {data.telemetry?.stores?.ios?.version || '—'} / android {data.telemetry?.stores?.android?.version || '—'}
          <span className="text-dim">  WS: </span>
          {wsUp ? 'up' : <span className="inv">DOWN</span>}
          {quiet.length > 0 && <span className="inv ml-2 px-1">QUIET: {quiet.map((h) => h.label).join(', ')}</span>}
        </div>
        <div className="truncate">
          <span className="text-dim">GT1: </span>
          {gt1?.server}:{gt1?.port}
          <span className="text-dim">  GT2: </span>
          {gt2?.server}:{gt2?.port}
        </div>
        <div className="truncate">
          <span className="text-dim">CDN: </span>
          {data.telemetry?.stores?.windows?.cdn_bucket || '—'}
          <span className="text-dim">  Hunt: </span>
          {timeAgo(data.scan_status.last_cdn_hunt_at)}
          <span className="text-dim">  Betas: </span>
          {gt1?.betas?.map((b) => b.label).join(', ') || '—'}
        </div>
      </div>
    </div>
  );
}
