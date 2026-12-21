import React from 'react';
import { TrackerHealth, timeAgo } from '../api/client';
import { Tag } from './term';

export const quietTrackers = (health: TrackerHealth[] | undefined) => (health ?? []).filter((h) => h.status === 'quiet');

export const HealthList: React.FC<{ health: TrackerHealth[] }> = ({ health }) => (
  <ul>
    {health.map((h) => (
      <li key={h.key} className="flex flex-wrap gap-x-3">
        <span className="w-[8ch]">
          <Tag on={h.status === 'quiet'}>{h.status}</Tag>
        </span>
        <span className={h.status === 'ok' ? '' : 'text-hi'}>{h.label}</span>
        <span className="text-dim">
          {h.last_ok_at ? `last data ${timeAgo(h.last_ok_at)}` : 'no data yet'} · alerts after {Math.round(h.quiet_after_s / 60)} min
        </span>
        {h.status === 'quiet' && <span className="w-full pl-[8ch]">{h.hint.replaceAll('`', '')}</span>}
      </li>
    ))}
  </ul>
);
