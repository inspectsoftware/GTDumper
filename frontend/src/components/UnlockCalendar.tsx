import React, { useEffect, useState } from 'react';
import { apiGet, TradeUnlock } from '../api/client';
import { Btn, Empty, Loading, Panel, Tag } from './term';

const RANGES = [30, 90, 180, 365];

const whenText = (days: number) => (days === 0 ? 'today' : days > 0 ? `in ${days}d` : `${-days}d ago`);

export const UnlockCalendar: React.FC<{ onOpenItem: (id: number) => void }> = ({ onOpenItem }) => {
  const [days, setDays] = useState(180);
  const [unlocks, setUnlocks] = useState<TradeUnlock[] | null>(null);

  useEffect(() => {
    let stale = false;
    apiGet<{ unlocks: TradeUnlock[] }>(`/api/unlocks?days=${days}`).then(
      (r) => !stale && setUnlocks(r.unlocks),
      () => !stale && setUnlocks([])
    );
    return () => {
      stale = true;
    };
  }, [days]);

  const months = new Map<string, TradeUnlock[]>();
  for (const u of unlocks ?? []) {
    const month = new Date(`${u.unlock_iso}T00:00:00Z`).toLocaleString('en', { month: 'long', year: 'numeric', timeZone: 'UTC' });
    months.set(month, [...(months.get(month) ?? []), u]);
  }

  return (
    <Panel
      title="trade unlock calendar"
      right={unlocks ? `${unlocks.length} items` : ''}
      bodyClassName="space-y-3 p-2"
      className="self-start"
    >
      <div className="flex gap-2">
        {RANGES.map((r) => (
          <Btn key={r} active={days === r} onClick={() => setDays(r)}>
            {r} days
          </Btn>
        ))}
      </div>
      {!unlocks ? (
        <Loading>reading lock dates</Loading>
      ) : unlocks.length === 0 ? (
        <Empty>nothing unlocks in this range</Empty>
      ) : (
        [...months].map(([month, items]) => (
          <section key={month}>
            <h3 className="border-b border-line text-hi">{month}</h3>
            {items.map((u) => (
              <button
                key={u.item_id}
                onClick={() => onOpenItem(u.item_id)}
                className="grid w-full grid-cols-[2.25rem_13ch_8ch_minmax(0,1fr)_auto] items-center gap-x-2 py-px text-left hover:bg-bg2"
              >
                <img
                  src={`/api/items/${u.item_id}/icon.png?scale=2`}
                  alt=""
                  loading="lazy"
                  className="pixelated checker-bg h-8 w-8 object-contain"
                />
                <span className="text-dim">{u.unlock_date}</span>
                <span className={u.days_left <= 7 ? 'text-hi' : ''}>{whenText(u.days_left)}</span>
                <span className="truncate text-hi">{u.name}</span>
                {u.is_immortal ? <Tag on>immortal</Tag> : <Tag>iap</Tag>}
              </button>
            ))}
          </section>
        ))
      )}
    </Panel>
  );
};
