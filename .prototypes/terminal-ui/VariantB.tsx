import { useEffect, useRef, useState } from 'react';
import { apiGet, formatBytes, ItemFull, timeAgo } from '../../api/client';
import { ACTIONS, hms, isTyping, LegacyView, n, Sev, Shell, useShell, VIEWS } from './shell';

export const name = 'REPL';

interface Block {
  id: number;
  cmd: string;
  kind: 'status' | 'leaks' | 'buckets' | 'help' | 'events' | 'text' | 'items';
  count?: number;
  text?: string;
  items?: ItemFull[];
}

const SCAN: Record<string, (typeof ACTIONS)[number]['id']> = {
  cdn: 'hunt-cdn',
  full: 'full-scan',
  telemetry: 'poll-telemetry',
  local: 'sync-local',
};

const HINTS = ['status', 'leaks', 'events 20', 'buckets', 'scan cdn', 'item wings', 'open radar', 'help', 'clear'];

let nextId = 0;

export function VariantB() {
  const s = useShell();
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [input, setInput] = useState('');
  const [past, setPast] = useState<string[]>([]);
  const [pastIdx, setPastIdx] = useState(-1);
  const [pager, setPager] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const booted = useRef(false);

  const push = (b: Omit<Block, 'id'>) => setBlocks((prev) => [...prev, { ...b, id: nextId++ }]);

  const exec = async (raw: string) => {
    const line = raw.trim();
    if (!line) return;
    setPast((p) => [...p, line]);
    setPastIdx(-1);
    const [cmd, ...args] = line.split(/\s+/);
    const arg = args.join(' ');
    const view = VIEWS.find((v) => v.label === (cmd === 'open' ? arg : cmd) || v.id === arg);

    if (cmd === 'clear') return setBlocks([]);
    if (cmd === 'status' || cmd === 'leaks' || cmd === 'buckets' || cmd === 'help') return push({ cmd: line, kind: cmd });
    if (cmd === 'events') return push({ cmd: line, kind: 'events', count: Number(arg) || 10 });
    if (view && view.id !== 'overview') {
      s.setTab(view.id);
      setPager(true);
      return push({ cmd: line, kind: 'text', text: `opened ${view.label}` });
    }
    if (cmd === 'scan') {
      const action = SCAN[arg];
      if (!action) return push({ cmd: line, kind: 'text', text: `scan: expected one of ${Object.keys(SCAN).join(', ')}` });
      if (s.busy) return push({ cmd: line, kind: 'text', text: `busy: ${s.busy} still running` });
      push({ cmd: line, kind: 'text', text: `${action} started…` });
      await s.run(action).then(
        () => push({ cmd: '', kind: 'text', text: `${action} done` }),
        (e) => push({ cmd: '', kind: 'text', text: `${action} failed: ${e.message}` })
      );
      return;
    }
    if (cmd === 'item' && arg) {
      const r = await apiGet<{ items: ItemFull[] }>(`/api/items?q=${encodeURIComponent(arg)}&hide_seeds=1&limit=12`).catch(() => ({ items: [] }));
      return push({ cmd: line, kind: 'items', items: r.items || [] });
    }
    push({ cmd: line, kind: 'text', text: `${cmd}: command not found. try help` });
  };

  useEffect(() => {
    if (booted.current || !s.overview) return;
    booted.current = true;
    ['status', 'leaks', 'events 8'].forEach((c) => exec(c));
  }, [s.overview]);

  useEffect(() => {
    if (s.toast) push({ cmd: '', kind: 'text', text: `» ${s.toast.title} — ${s.toast.summary}` });
  }, [s.toast]);

  useEffect(() => {
    if (!pager) endRef.current?.scrollIntoView({ block: 'end' });
  }, [blocks, pager]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (pager && e.key === 'Escape') setPager(false);
      else if (pager && e.key === 'q' && !isTyping(e)) setPager(false);
      else if (!pager && !isTyping(e) && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) inputRef.current?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [pager]);

  const d = s.overview;

  if (pager) {
    return (
      <div className="term flex h-screen flex-col">
        <div className="inv flex shrink-0 justify-between px-2">
          <span>{VIEWS.find((v) => v.id === s.tab)?.label}</span>
          <button onClick={() => setPager(false)}>q / esc → back to prompt</button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-4">
          <LegacyView s={s} />
        </div>
      </div>
    );
  }

  return (
    <div className="term flex h-screen flex-col" onClick={() => getSelection()?.isCollapsed && inputRef.current?.focus()}>
      <div className="dim shrink-0 border-b border-[var(--line)] px-4 py-1">
        gtdumper {d?.version ?? ''} · ws {s.wsUp ? 'up' : 'down'} · {n(d?.telemetry?.detail?.online_user)} online ·{' '}
        {d?.telemetry?.server_data?.growtopia1?.maint_active ? 'MAINTENANCE' : 'servers up'}
        {s.busy && ` · ${s.busy} running`}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[110ch] px-4 py-3">
          {blocks.map((b) => (
            <div key={b.id} className="mb-3">
              {b.cmd && (
                <div>
                  <span className="dim">gtd&gt; </span>
                  <span className="hi">{b.cmd}</span>
                </div>
              )}
              <Output b={b} s={s} run={exec} />
            </div>
          ))}
          <div ref={endRef} />
        </div>
      </div>

      <div className="shrink-0 border-t border-[var(--line)]">
        <div className="mx-auto max-w-[110ch] px-4 pt-1">
          {HINTS.map((h) => (
            <button key={h} onClick={() => exec(h)} className="dim mr-3 text-[12px] hover:text-[var(--hi)]">
              {h}
            </button>
          ))}
        </div>
        <form
          className="mx-auto flex max-w-[110ch] px-4 pb-3"
          onSubmit={(e) => {
            e.preventDefault();
            exec(input);
            setInput('');
          }}
        >
          <span className="hi">gtd&gt;&nbsp;</span>
          <input
            ref={inputRef}
            autoFocus
            value={input}
            spellCheck={false}
            aria-label="command"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
              e.preventDefault();
              const i = e.key === 'ArrowUp' ? (pastIdx < 0 ? past.length - 1 : Math.max(0, pastIdx - 1)) : pastIdx < 0 ? -1 : pastIdx + 1;
              const valid = i >= 0 && i < past.length;
              setPastIdx(valid ? i : -1);
              setInput(valid ? past[i] : '');
            }}
            className="flex-1 bg-transparent caret-[var(--hi)] outline-none"
          />
        </form>
      </div>
    </div>
  );
}

function Output({ b, s, run }: { b: Block; s: Shell; run: (c: string) => void }) {
  const d = s.overview;
  if (b.kind === 'text') return <div>{b.text}</div>;
  if (b.kind === 'help')
    return (
      <pre className="whitespace-pre-wrap">{`status            servers, client, counts
leaks             unmapped sprites found on the cdn
events [n]        last n intel events
buckets           akamai cdn buckets
scan <kind>       cdn | full | telemetry | local
item <query>      search items.dat
open <view>       ${VIEWS.slice(1).map((v) => v.label).join(' | ')}
clear             wipe scrollback
↑ ↓               command history`}</pre>
    );
  if (!d) return <div className="dim">no data yet</div>;

  if (b.kind === 'status') {
    const gt1 = d.telemetry?.server_data?.growtopia1;
    const st = d.telemetry?.stores;
    const rows: [string, React.ReactNode][] = [
      ['servers', gt1?.maint_active ? <span className="inv">MAINTENANCE {gt1.maint_message}</span> : 'up'],
      ['gateway', `${gt1?.server}:${gt1?.port}`],
      ['online', n(d.telemetry?.detail?.online_user)],
      ['client', `ios v${st?.ios?.version ?? '—'} · win ${st?.windows?.cdn_bucket ?? '—'} (${formatBytes(st?.windows?.content_length || 0)})`],
      ['items', `${n(d.items.total)} in items.dat v${d.items.latest_snapshot?.version ?? 27} · ${d.items.null_placeholders} null_item slots`],
      ['leaks', `${d.prerelease.unreleased_sprites_count} unmapped sprites · ${d.prerelease.total_sprite_diffs} sprite diffs`],
      ['cdn', `${d.prerelease.cdn_buckets_count} buckets · ${d.prerelease.staging_buckets_count} staging`],
      ['last hunt', timeAgo(d.scan_status.last_cdn_hunt_at)],
    ];
    return (
      <div>
        {rows.map(([k, v]) => (
          <div key={k} className="flex gap-3">
            <span className="dim w-24 shrink-0">{k}</span>
            <span>{v}</span>
          </div>
        ))}
      </div>
    );
  }

  if (b.kind === 'leaks')
    return (
      <div>
        <div className="dim">
          {d.prerelease.unreleased_sprites_count} sprites not referenced by items.dat · showing {d.prerelease.recent_unreleased.length}
        </div>
        <div className="mt-1 flex flex-wrap gap-1">
          {d.prerelease.recent_unreleased.map((sp) => (
            <button
              key={sp.id}
              title={`${sp.sheet_name} (${sp.tx},${sp.ty})`}
              onClick={() => {
                s.openSheet(sp.sheet_name);
                run('open sprites');
              }}
              className="chk border border-[var(--line)] p-1 hover:border-[var(--hi)]"
            >
              <img src={`/renders/${sp.new_png}`} alt="" className="pixelated h-12 w-12 object-contain" />
            </button>
          ))}
        </div>
        <button className="lnk mt-1" onClick={() => run('open radar')}>
          open radar
        </button>
      </div>
    );

  if (b.kind === 'events')
    return (
      <div>
        {d.events.slice(0, b.count ?? 10).map((ev) => (
          <div key={ev.id} className="flex gap-2">
            <span className="dim shrink-0">{hms(ev.created_at)}</span>
            <span className="w-[5ch] shrink-0">
              <Sev sev={ev.severity} />
            </span>
            <span className="min-w-0 truncate" title={ev.summary}>
              {ev.title} <span className="dim">— {ev.summary}</span>
            </span>
          </div>
        ))}
      </div>
    );

  if (b.kind === 'buckets')
    return (
      <div>
        {d.prerelease.buckets.map((bk) => (
          <div key={bk.bucket_id} className="flex gap-3">
            <span className="hi">{bk.bucket_id}</span>
            <span className="w-[8ch]">{bk.is_live_installer ? 'live' : 'STAGING'}</span>
            <span className="dim">
              {bk.asset_count} assets · first seen {timeAgo(bk.first_seen_at)}
            </span>
          </div>
        ))}
      </div>
    );

  if (!b.items?.length) return <div className="dim">no matches</div>;
  return (
    <div>
      {b.items.map((it) => (
        <div key={it.id} className="flex gap-3">
          <button className="lnk w-[7ch] shrink-0 text-right" onClick={() => {
              s.openItem(it.id);
              run('open items');
            }}>
            {it.id}
          </button>
          <span className="min-w-0 flex-1 truncate">{it.name}</span>
          <span className="dim">r{it.rarity}</span>
        </div>
      ))}
    </div>
  );
}
