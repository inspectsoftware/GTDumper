import React, { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost, formatBytes, StorageReport, timeAgo } from '../api/client';
import { Btn, inputCls, Kv, Loading, num, Panel } from './term';

interface Props {
  settings: Record<string, any>;
  onChange: (settings: Record<string, any>) => void;
  onSave: () => void;
  saving: boolean;
}

const SIZES: { key: 'database' | 'backups' | 'items_archive' | 'cdn_copies' | 'diff_images'; label: string }[] = [
  { key: 'database', label: 'database' },
  { key: 'backups', label: 'backups' },
  { key: 'items_archive', label: 'items.dat archive' },
  { key: 'cdn_copies', label: 'cdn copies' },
  { key: 'diff_images', label: 'diff images' },
];

const LIMITS = [
  { key: 'backup_keep', label: 'keep backups', unit: 'files' },
  { key: 'cdn_keep_days', label: 'keep old cdn copies', unit: 'days' },
  { key: 'diff_image_keep_days', label: 'keep before/heatmap images', unit: 'days' },
  { key: 'telemetry_full_days', label: 'keep every player sample', unit: 'days' },
  { key: 'telemetry_keep_days', label: 'keep hourly player samples', unit: 'days' },
];

export const StoragePanel: React.FC<Props> = ({ settings, onChange, onSave, saving }) => {
  const [report, setReport] = useState<StorageReport | null>(null);
  const [running, setRunning] = useState(false);
  const [message, setMessage] = useState('');

  const load = useCallback(() => apiGet<StorageReport>('/api/storage').then(setReport, () => setMessage('! could not read storage')), []);
  useEffect(() => {
    load();
  }, [load]);

  const run = async () => {
    setRunning(true);
    setMessage('');
    try {
      const r = await apiPost('/api/actions/maintenance');
      setMessage(`backup ${r.backup} written, ${formatBytes(r.cdn_freed + r.images_freed)} and ${num(r.telemetry_rows_removed)} samples removed`);
      await load();
    } catch (err) {
      setMessage(`! ${err instanceof Error ? err.message : err}`);
    } finally {
      setRunning(false);
    }
  };

  const enabled = !!settings.maintenance_enabled;
  return (
    <Panel title="storage and backups" bodyClassName="space-y-2 p-2">
      {report ? (
        <div>
          {SIZES.map((s) => (
            <Kv key={s.key} k={s.label} width="w-[20ch]">
              <span className="text-hi">{formatBytes(report[s.key])}</span>
              {s.key === 'backups' && report.backup_files[0] && (
                <span className="text-dim">
                  {' '}
                  {report.backup_files.length === 1 ? '1 file' : `${report.backup_files.length} files`}, newest {timeAgo(report.backup_files[0].created_at)}
                </span>
              )}
            </Kv>
          ))}
        </div>
      ) : (
        <Loading>measuring</Loading>
      )}
      <label className="flex cursor-pointer gap-2 border-t border-line pt-2 hover:text-hi has-focus-visible:text-hi">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => onChange({ ...settings, maintenance_enabled: e.target.checked })}
          className="sr-only"
        />
        <span className={enabled ? 'text-hi' : 'text-dim'}>[{enabled ? 'x' : ' '}]</span>
        daily backup, then cleanup
      </label>
      {LIMITS.map((l) => (
        <label key={l.key} className="flex items-center justify-between gap-2">
          <span className="text-dim">{l.label}</span>
          <span>
            <input
              type="number"
              min={1}
              value={settings[l.key] ?? ''}
              onChange={(e) => onChange({ ...settings, [l.key]: Number(e.target.value) })}
              className={`${inputCls} w-[9ch]`}
            />{' '}
            <span className="inline-block w-[5ch] text-dim">{l.unit}</span>
          </span>
        </label>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Btn onClick={onSave} disabled={saving}>
          save
        </Btn>
        <Btn onClick={run} disabled={running}>
          {running ? 'working…' : 'back up and clean now'}
        </Btn>
      </div>
      <div role="status">{message}</div>
    </Panel>
  );
};
