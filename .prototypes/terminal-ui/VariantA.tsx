import { useEffect } from 'react';
import { formatBytes, timeAgo } from '../../api/client';
import { ACTIONS, hms, isTyping, LegacyView, n, Sev, Shell, useClock, useShell, VIEWS } from './shell';

export const name = 'tmux panes';

const ACTION_KEYS: Record<string, (typeof ACTIONS)[number]['id']> = {
  h: 'hunt-cdn',
  f: 'full-scan',
  t: 'poll-telemetry',
  s: 'sync-local',
};

export function VariantA() {
  const s = useShell();
  const now = useClock();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      const view = VIEWS[Number(e.key) - 1];
      if (view) s.setTab(view.id);
      const action = ACTION_KEYS[e.key];
      if (action && s.tab === 'overview' && !s.busy) s.run(action);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const d = s.overview;
  const label = VIEWS.find((v) => v.id === s.tab)?.label;

  return (
    <div className="term flex h-screen flex-col">
      <main className="min-h-0 flex-1 overflow-auto p-2">
        {s.tab === 'overview' ? (
          <Overview s={s} />
        ) : (
          <fieldset className="pane min-h-full">
            <legend>{label}</legend>
            <LegacyView s={s} />
          </fieldset>
        )}
      </main>

      <footer className="flex shrink-0 items-center justify-between gap-4 bg-[#bdbdbd] px-1 whitespace-nowrap text-black">
        {s.toast ? (
          <span className="truncate">
            » {s.toast.title} — {s.toast.summary}
          </span>
        ) : (
          <span className="flex min-w-0 overflow-hidden">
            <span className="mr-2">[gtd]</span>
            {VIEWS.map((v, i) => (
              <button
                key={v.id}
                onClick={() => s.setTab(v.id)}
                className={`px-1 ${s.tab === v.id ? 'bg-black text-[#f0f0f0]' : 'hover:bg-[#9a9a9a]'}`}
              >
                {i + 1}:{v.label}
                {s.tab === v.id ? '*' : v.id === 'prerelease' && d ? `(${d.prerelease.unreleased_sprites_count})` : ''}
              </button>
            ))}
          </span>
        )}
        <span className="shrink-0">
          {s.busy ? `${s.busy}… | ` : ''}
          ws {s.wsUp ? 'up' : 'DOWN'} | {n(d?.telemetry?.detail?.online_user)} online | cdn{' '}
          {d?.telemetry?.stores?.windows?.cdn_bucket || '—'} | {now.toLocaleTimeString('en-GB')}
        </span>
      </footer>
    </div>
  );
}

function Overview({ s }: { s: Shell }) {
  const d = s.overview;
  if (!d) return <div className="dim p-2">loading /api/overview…</div>;

  const gt1 = d.telemetry?.server_data?.growtopia1;
  const gt2 = d.telemetry?.server_data?.growtopia2;
  const st = d.telemetry?.stores;
  const kv = (k: string, v: React.ReactNode) => (
    <div className="flex gap-3">
      <span className="dim w-36 shrink-0">{k}</span>
      <span className="min-w-0 truncate">{v}</span>
    </div>
  );

  return (
    <div className="grid grid-cols-12 gap-2">
      <fieldset className="pane col-span-12 lg:col-span-4">
        <legend>status</legend>
        {kv('servers', gt1?.maint_active ? <span className="inv">MAINT {gt1.maint_message}</span> : 'up')}
        {kv('gt1', `${gt1?.server}:${gt1?.port}`)}
        {kv('gt2', `${gt2?.server}:${gt2?.port}`)}
        {kv('client', `v${st?.ios?.version ?? '—'}`)}
        {kv('online', <span className="hi">{n(d.telemetry?.detail?.online_user)}</span>)}
        {kv('world of day', d.telemetry?.detail?.wotd_name || '—')}
        {kv('gt dir', d.gt_dir || '—')}
      </fieldset>

      <fieldset className="pane col-span-12 lg:col-span-4">
        <legend>counts</legend>
        {kv(
          'unreleased',
          <button className="lnk" onClick={() => s.setTab('prerelease')}>
            {d.prerelease.unreleased_sprites_count} sprites
          </button>
        )}
        {kv('sprite diffs', d.prerelease.total_sprite_diffs)}
        {kv('cdn buckets', `${d.prerelease.cdn_buckets_count} (${d.prerelease.staging_buckets_count} staging)`)}
        {kv(
          `items v${d.items.latest_snapshot?.version ?? 27}`,
          <button className="lnk" onClick={() => s.setTab('items')}>
            {n(d.items.total)}
          </button>
        )}
        {kv('null_item slots', d.items.null_placeholders)}
        {kv('rmlui screens', d.gamedata_counts.ui_screens || 0)}
        {kv('gamedata diffs', d.prerelease.gamedata_diffs_count)}
      </fieldset>

      <fieldset className="pane col-span-12 lg:col-span-4">
        <legend>actions</legend>
        {ACTIONS.map((a) => {
          const key = Object.keys(ACTION_KEYS).find((k) => ACTION_KEYS[k] === a.id);
          return (
            <div key={a.id}>
              <button disabled={!!s.busy} onClick={() => s.run(a.id)} className="lnk disabled:opacity-40">
                [{key}] {a.label}
              </button>
              {s.busy === a.id && <span className="cursor ml-2" />}
            </div>
          );
        })}
        <div className="dim mt-2">
          telemetry {timeAgo(d.scan_status.last_telemetry_at)} · hunt {timeAgo(d.scan_status.last_cdn_hunt_at)} · local{' '}
          {timeAgo(d.scan_status.last_local_sync_at)}
        </div>
      </fieldset>

      <fieldset className="pane col-span-12">
        <legend>
          unmapped sprites — {d.prerelease.unreleased_sprites_count} not in items.dat
        </legend>
        <div className="flex flex-wrap gap-3 pt-1">
          {d.prerelease.recent_unreleased.map((sp) => (
            <button
              key={sp.id}
              onClick={() => s.openSheet(sp.sheet_name)}
              className="group w-[88px] text-left"
              title={`${sp.sheet_name} (${sp.tx},${sp.ty}) ${sp.new_pixels}px`}
            >
              <div className="chk flex h-[72px] items-center justify-center border border-[var(--line)] group-hover:border-[var(--hi)]">
                <img src={`/renders/${sp.new_png}`} alt="" className="pixelated h-16 w-16 object-contain" />
              </div>
              <div className="truncate text-[11px] group-hover:text-[var(--hi)]">{sp.sheet_name.replace('.rttex', '')}</div>
              <div className="dim text-[11px]">
                {sp.tx},{sp.ty}
              </div>
            </button>
          ))}
        </div>
      </fieldset>

      <fieldset className="pane col-span-12 lg:col-span-7">
        <legend>events</legend>
        <div className="max-h-[420px] overflow-y-auto">
          {d.events.map((ev) => (
            <div key={ev.id} className="grid grid-cols-[9ch_5ch_10ch_1fr] gap-x-2 py-0.5 hover:bg-[var(--bg2)]">
              <span className="dim">{hms(ev.created_at)}</span>
              <Sev sev={ev.severity} />
              <span className="dim truncate">{ev.category.toLowerCase()}</span>
              <span className="min-w-0">
                <span className="hi">{ev.title}</span>
                <span className="dim block truncate">{ev.summary}</span>
              </span>
            </div>
          ))}
        </div>
      </fieldset>

      <div className="col-span-12 flex flex-col gap-2 lg:col-span-5">
        <fieldset className="pane">
          <legend>platforms</legend>
          {kv('windows', `${st?.windows?.cdn_bucket || '—'}  ${formatBytes(st?.windows?.content_length || 0)}`)}
          {kv('macos', `${st?.macos?.cdn_bucket || '—'}  ${formatBytes(st?.macos?.content_length || 0)}`)}
          {kv('ios', `v${st?.ios?.version || '—'}`)}
          {gt1?.betas?.map((b) => kv(b.label.toLowerCase(), `${b.server}:${b.port}`))}
        </fieldset>
        <fieldset className="pane">
          <legend>buckets</legend>
          {d.prerelease.buckets.map((b) => (
            <div key={b.bucket_id} className="flex gap-3">
              <span className="hi">{b.bucket_id}</span>
              <span className={b.is_live_installer ? '' : 'inv px-1'}>{b.is_live_installer ? 'live' : 'staging'}</span>
              <span className="dim truncate">
                {b.asset_count} assets · {b.anchor_last_modified || b.installer_last_modified}
              </span>
            </div>
          ))}
        </fieldset>
      </div>
    </div>
  );
}
