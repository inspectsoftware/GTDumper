import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost, connectEventSocket, OverviewData } from '../../api/client';
import { AutomationView } from '../../views/AutomationView';
import { DiffStudioView } from '../../views/DiffStudioView';
import { FeaturesCodeView } from '../../views/FeaturesCodeView';
import { GameDataView } from '../../views/GameDataView';
import { ItemsView } from '../../views/ItemsView';
import { PreReleaseView } from '../../views/PreReleaseView';
import { SpritesView } from '../../views/SpritesView';
import { TelemetryView } from '../../views/TelemetryView';

export type Action = 'full-scan' | 'hunt-cdn' | 'poll-telemetry' | 'sync-local';

export const VIEWS = [
  { id: 'overview', label: 'overview' },
  { id: 'prerelease', label: 'radar' },
  { id: 'telemetry', label: 'telemetry' },
  { id: 'items', label: 'items' },
  { id: 'sprites', label: 'sprites' },
  { id: 'gamedata', label: 'gamedata' },
  { id: 'features', label: 'code' },
  { id: 'diff', label: 'diff' },
  { id: 'automation', label: 'watchers' },
];

export const ACTIONS: { id: Action; label: string }[] = [
  { id: 'hunt-cdn', label: 'hunt cdn' },
  { id: 'full-scan', label: 'full sweep' },
  { id: 'poll-telemetry', label: 'poll telemetry' },
  { id: 'sync-local', label: 'sync local' },
];

export function useShell() {
  const [tab, setTab] = useState('overview');
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [wsUp, setWsUp] = useState(false);
  const [busy, setBusy] = useState<Action | null>(null);
  const [toast, setToast] = useState<{ title: string; summary: string; at: number } | null>(null);
  const [jumpItemId, setJumpItemId] = useState<number | null>(null);
  const [jumpSheet, setJumpSheet] = useState<string | null>(null);

  const load = useCallback(() => apiGet<OverviewData>('/api/overview').then(setOverview, () => {}), []);

  useEffect(() => {
    load();
    return connectEventSocket((msg) => {
      if (msg.type === 'event' && msg.data) {
        setToast({ title: msg.data.title, summary: msg.data.summary, at: Date.now() });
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

  const run = async (action: Action) => {
    setBusy(action);
    try {
      await apiPost(`/api/actions/${action}`);
      await load();
    } finally {
      setBusy(null);
    }
  };

  return {
    tab,
    setTab,
    overview,
    wsUp,
    busy,
    run,
    toast,
    jumpItemId,
    jumpSheet,
    openItem: (id: number) => {
      setJumpItemId(id);
      setTab('items');
    },
    openSheet: (name: string) => {
      setJumpSheet(name);
      setTab('sprites');
    },
  };
}

export type Shell = ReturnType<typeof useShell>;

export function LegacyView({ s }: { s: Shell }) {
  return (
    <div className="legacy-gray">
      {s.tab === 'prerelease' && <PreReleaseView onOpenSheet={s.openSheet} />}
      {s.tab === 'items' && <ItemsView initialItemId={s.jumpItemId} onOpenSheet={s.openSheet} />}
      {s.tab === 'sprites' && <SpritesView initialSheet={s.jumpSheet} />}
      {s.tab === 'features' && <FeaturesCodeView />}
      {s.tab === 'gamedata' && <GameDataView />}
      {s.tab === 'telemetry' && <TelemetryView />}
      {s.tab === 'diff' && <DiffStudioView />}
      {s.tab === 'automation' && <AutomationView />}
    </div>
  );
}

export function useClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(t);
  }, []);
  return now;
}

export function isTyping(e: KeyboardEvent) {
  const el = e.target as HTMLElement | null;
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
}

export const hms = (ts: number) => new Date(ts * 1000).toLocaleTimeString('en-GB');
export const n = (v: number | undefined) => (v ?? 0).toLocaleString();

const SEV: Record<string, { tag: string; cls: string }> = {
  LEAK: { tag: 'LEAK', cls: 'inv' },
  CRITICAL: { tag: 'CRIT', cls: 'hi font-bold' },
  FEATURE: { tag: 'FEAT', cls: 'hi' },
  UPDATE: { tag: 'UPDT', cls: '' },
  INFO: { tag: 'INFO', cls: 'dim' },
};

export function Sev({ sev }: { sev: string }) {
  const s = SEV[sev] ?? { tag: sev.slice(0, 4), cls: 'dim' };
  return <span className={`px-[1px] ${s.cls}`}>{s.tag}</span>;
}
