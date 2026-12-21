import React, { useEffect, useState } from 'react';
import { apiGet, Dossier } from '../api/client';
import { Empty, Loading, Panel } from './term';

const ROWS: { key: 'flags' | 'cpp_models' | 'rpcs' | 'ui_screens' | 'localization_keys' | 'recent_diffs'; label: string }[] = [
  { key: 'flags', label: 'flags' },
  { key: 'cpp_models', label: 'models' },
  { key: 'rpcs', label: 'rpcs' },
  { key: 'ui_screens', label: 'screens' },
  { key: 'localization_keys', label: 'text' },
  { key: 'recent_diffs', label: 'changes' },
];

export const Dossiers: React.FC = () => {
  const [dossiers, setDossiers] = useState<Dossier[] | null>(null);

  useEffect(() => {
    apiGet<{ dossiers: Dossier[] }>('/api/dossiers?limit=30').then(
      (r) => setDossiers(r.dossiers),
      () => setDossiers([])
    );
  }, []);

  if (!dossiers) return <Loading>correlating features</Loading>;
  if (dossiers.length === 0) return <Empty>no feature shows up in more than one source yet</Empty>;
  return (
    <div className="grid grid-cols-1 gap-2 xl:grid-cols-2">
      {dossiers.map((d) => (
        <Panel key={d.key} title={d.title} right={`score ${d.score}`}>
          <dl className="grid grid-cols-[9ch_minmax(0,1fr)] gap-x-2">
            {ROWS.filter((r) => d[r.key].length > 0).map((r) => (
              <React.Fragment key={r.key}>
                <dt className="text-dim">{r.label}</dt>
                <dd className="break-words">
                  {d[r.key].slice(0, 6).join(', ')}
                  {d[r.key].length > 6 && <span className="text-dim"> +{d[r.key].length - 6}</span>}
                </dd>
              </React.Fragment>
            ))}
          </dl>
        </Panel>
      ))}
    </div>
  );
};
