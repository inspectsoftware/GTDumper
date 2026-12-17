import React, { useEffect, useState } from 'react';
import { OverviewData } from '../api/client';
import { hms, Loading, Sev } from '../components/term';

interface Props {
  data: OverviewData | null;
  onNavigate: (tab: string) => void;
  onOpenSheet: (sheet: string) => void;
}

const COLS = 'grid grid-cols-[6ch_5ch_12ch_9ch_1fr] gap-x-2 px-2';

export const OverviewView: React.FC<Props> = ({ data, onNavigate, onOpenSheet }) => {
  const [sel, setSel] = useState(0);
  const events = data?.events ?? [];
  const last = Math.max(0, events.length - 1);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return;
      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault();
        setSel((i) => Math.min(last, i + 1));
      } else if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault();
        setSel((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [last]);

  if (!data) return <Loading>loading /api/overview</Loading>;

  const ev = events[Math.min(sel, last)];

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-[3] overflow-y-auto">
        <div className={`inv sticky top-0 ${COLS}`}>
          <span className="text-right">ID</span>
          <span>SEV</span>
          <span>CAT</span>
          <span>TIME</span>
          <span>TITLE</span>
        </div>
        {events.map((e, i) => (
          <button
            key={e.id}
            onClick={() => setSel(i)}
            className={`w-full text-left ${COLS} ${e === ev ? 'bg-sel text-hi' : 'hover:bg-bg2'}`}
          >
            <span className="text-right text-dim">{e.id}</span>
            <Sev sev={e.severity} />
            <span className="truncate">{e.category.toLowerCase()}</span>
            <span className="text-dim">{hms(e.created_at)}</span>
            <span className="truncate">{e.title}</span>
          </button>
        ))}
      </div>

      <div className="flex min-h-0 flex-[2] border-t border-line">
        <div className="min-w-0 flex-1 overflow-auto px-3 py-2">
          {ev ? (
            <>
              <div className="text-hi">{ev.title}</div>
              <div>{ev.summary}</div>
              <pre className="mt-2 text-[12px] break-all whitespace-pre-wrap text-dim">{JSON.stringify(ev.payload, null, 2)}</pre>
            </>
          ) : (
            <span className="text-dim">no events</span>
          )}
        </div>
        <div className="w-[46ch] shrink-0 overflow-y-auto border-l border-line px-3 py-2">
          <div className="mb-1 flex justify-between">
            <span className="text-hi">unmapped sprites</span>
            <button className="lnk" onClick={() => onNavigate('prerelease')}>
              all {data.prerelease.unreleased_sprites_count}
            </button>
          </div>
          <div className="grid grid-cols-6 gap-1">
            {data.prerelease.recent_unreleased.map((sp) => (
              <button
                key={sp.id}
                title={`${sp.sheet_name} (${sp.tx},${sp.ty})`}
                onClick={() => onOpenSheet(sp.sheet_name)}
                className="checker-bg aspect-square border border-line p-0.5 hover:border-hi"
              >
                <img src={`/renders/${sp.new_png}`} alt="" className="pixelated h-full w-full object-contain" />
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
