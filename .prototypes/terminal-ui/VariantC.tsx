import { useEffect, useState } from 'react';
import { timeAgo } from '../../api/client';
import { ACTIONS, hms, isTyping, LegacyView, n, Sev, Shell, useShell, VIEWS } from './shell';

export const name = 'htop / commander';

const FKEYS: Record<string, (typeof ACTIONS)[number]['id']> = {
  F2: 'hunt-cdn',
  F3: 'full-scan',
  F4: 'poll-telemetry',
  F5: 'sync-local',
};

export function VariantC() {
  const s = useShell();
  const [sel, setSel] = useState(0);
  const events = s.overview?.events ?? [];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (FKEYS[e.key]) {
        e.preventDefault();
        if (!s.busy) s.run(FKEYS[e.key]);
        return;
      }
      if (isTyping(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      const view = VIEWS[Number(e.key) - 1];
      if (view) s.setTab(view.id);
      if (s.tab !== 'overview') return;
      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault();
        setSel((i) => Math.min(events.length - 1, i + 1));
      } else if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault();
        setSel((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  return (
    <div className="term flex h-screen flex-col">
      <Header s={s} />

      <div className="flex min-h-0 flex-1 border-y border-[var(--line)]">
        <nav className="w-[24ch] shrink-0 border-r border-[var(--line)] py-1">
          {VIEWS.map((v, i) => {
            const active = s.tab === v.id;
            const count = v.id === 'prerelease' ? s.overview?.prerelease.unreleased_sprites_count : undefined;
            return (
              <button
                key={v.id}
                onClick={() => s.setTab(v.id)}
                className={`flex w-full justify-between px-2 text-left ${active ? 'inv' : 'hover:bg-[var(--bg2)]'}`}
              >
                <span>
                  <span className={active ? '' : 'dim'}>{i + 1} </span>
                  {v.label}
                </span>
                {count ? <span>{count}</span> : null}
              </button>
            );
          })}
        </nav>

        <main className="min-w-0 flex-1 overflow-auto">
          {s.tab === 'overview' ? (
            <Overview s={s} sel={Math.min(sel, Math.max(0, events.length - 1))} onSel={setSel} />
          ) : (
            <div className="p-4">
              <LegacyView s={s} />
            </div>
          )}
        </main>
      </div>

      <footer className="flex shrink-0 overflow-hidden whitespace-nowrap">
        {Object.entries(FKEYS).map(([k, a]) => (
          <button key={k} onClick={() => !s.busy && s.run(a)} className="flex">
            <span className="hi px-1">{k}</span>
            <span className="w-[16ch] bg-[#3a3a3a] px-1 text-left text-[var(--hi)]">
              {s.busy === a ? 'running…' : ACTIONS.find((x) => x.id === a)?.label}
            </span>
          </button>
        ))}
        <span className="dim px-2">1-9 views · ↑↓/jk select</span>
      </footer>
    </div>
  );
}

function Meter({ label, value, max, note }: { label: string; value: number; max: number; note: string }) {
  const width = 30;
  const filled = max > 0 ? Math.round((Math.min(value, max) / max) * width) : 0;
  return (
    <div className="flex whitespace-pre">
      <span className="hi w-[6ch]">{label}</span>
      <span className="dim">[</span>
      <span className="hi">{'|'.repeat(filled)}</span>
      <span>{' '.repeat(width - filled)}</span>
      <span className="dim">]</span>
      <span className="ml-2">{note}</span>
    </div>
  );
}

function Header({ s }: { s: Shell }) {
  const d = s.overview;
  if (s.toast)
    return (
      <div className="inv shrink-0 px-3 py-1">
        » {s.toast.title} — {s.toast.summary}
      </div>
    );
  if (!d) return <div className="dim shrink-0 px-3 py-1">loading…</div>;
  const gt1 = d.telemetry?.server_data?.growtopia1;
  const gt2 = d.telemetry?.server_data?.growtopia2;
  return (
    <div className="grid shrink-0 grid-cols-1 gap-x-8 px-3 py-1 lg:grid-cols-2">
      <div>
        <Meter
          label="Leak"
          value={d.prerelease.unreleased_sprites_count}
          max={d.prerelease.total_sprite_diffs}
          note={`${d.prerelease.unreleased_sprites_count}/${d.prerelease.total_sprite_diffs} diffs unmapped`}
        />
        <Meter
          label="Stage"
          value={d.prerelease.staging_buckets_count}
          max={d.prerelease.cdn_buckets_count}
          note={`${d.prerelease.staging_buckets_count}/${d.prerelease.cdn_buckets_count} buckets`}
        />
        <Meter
          label="Null"
          value={d.items.null_placeholders}
          max={d.items.total}
          note={`${d.items.null_placeholders}/${n(d.items.total)} items`}
        />
      </div>
      <div>
        <div>
          <span className="dim">Players: </span>
          <span className="hi">{n(d.telemetry?.detail?.online_user)}</span>
          <span className="dim">  Maint: </span>
          {gt1?.maint_active ? <span className="inv">ON</span> : 'off'}
          <span className="dim">  Client: </span>v{d.telemetry?.stores?.ios?.version ?? '—'}
          <span className="dim">  WS: </span>
          {s.wsUp ? 'up' : 'DOWN'}
        </div>
        <div className="truncate">
          <span className="dim">GT1: </span>
          {gt1?.server}:{gt1?.port}
          <span className="dim">  GT2: </span>
          {gt2?.server}:{gt2?.port}
        </div>
        <div className="truncate">
          <span className="dim">CDN: </span>
          {d.telemetry?.stores?.windows?.cdn_bucket || '—'}
          <span className="dim">  Hunt: </span>
          {timeAgo(d.scan_status.last_cdn_hunt_at)}
          <span className="dim">  Betas: </span>
          {gt1?.betas?.map((b) => b.label).join(', ') || '—'}
        </div>
      </div>
    </div>
  );
}

function Overview({ s, sel, onSel }: { s: Shell; sel: number; onSel: (i: number) => void }) {
  const d = s.overview;
  if (!d) return null;
  const ev = d.events[sel];

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-[3] overflow-y-auto">
        <div className="inv sticky top-0 grid grid-cols-[6ch_5ch_10ch_9ch_1fr] gap-x-2 px-2">
          <span className="text-right">ID</span>
          <span>SEV</span>
          <span>CAT</span>
          <span>TIME</span>
          <span>TITLE</span>
        </div>
        {d.events.map((e, i) => (
          <button
            key={e.id}
            onClick={() => onSel(i)}
            className={`grid w-full grid-cols-[6ch_5ch_10ch_9ch_1fr] gap-x-2 px-2 text-left ${
              i === sel ? 'bg-[#3a3a3a] text-[var(--hi)]' : 'hover:bg-[var(--bg2)]'
            }`}
          >
            <span className="dim text-right">{e.id}</span>
            <Sev sev={e.severity} />
            <span className="truncate">{e.category.toLowerCase()}</span>
            <span className="dim">{hms(e.created_at)}</span>
            <span className="truncate">{e.title}</span>
          </button>
        ))}
      </div>

      <div className="flex min-h-0 flex-[2] border-t border-[var(--line)]">
        <div className="min-w-0 flex-1 overflow-auto px-3 py-2">
          {ev ? (
            <>
              <div className="hi">{ev.title}</div>
              <div>{ev.summary}</div>
              <pre className="dim mt-2 whitespace-pre-wrap break-all text-[12px]">{JSON.stringify(ev.payload, null, 2)}</pre>
            </>
          ) : (
            <span className="dim">no events</span>
          )}
        </div>
        <div className="w-[46ch] shrink-0 overflow-y-auto border-l border-[var(--line)] px-3 py-2">
          <div className="mb-1 flex justify-between">
            <span className="hi">unmapped sprites</span>
            <button className="lnk" onClick={() => s.setTab('prerelease')}>
              all {d.prerelease.unreleased_sprites_count}
            </button>
          </div>
          <div className="grid grid-cols-6 gap-1">
            {d.prerelease.recent_unreleased.map((sp) => (
              <button
                key={sp.id}
                title={`${sp.sheet_name} (${sp.tx},${sp.ty})`}
                onClick={() => s.openSheet(sp.sheet_name)}
                className="chk aspect-square border border-[var(--line)] p-0.5 hover:border-[var(--hi)]"
              >
                <img src={`/renders/${sp.new_png}`} alt="" className="pixelated h-full w-full object-contain" />
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
