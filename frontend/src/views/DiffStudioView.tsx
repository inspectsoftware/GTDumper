import React, { useState } from 'react';
import { apiPost } from '../api/client';
import { Btn, Panel, inputCls } from '../components/term';

export const DiffStudioView: React.FC = () => {
  const [mode, setMode] = useState<'items' | 'rttex' | 'binary' | 'gamedata'>('items');
  const [oldFile, setOldFile] = useState<File | null>(null);
  const [newFile, setNewFile] = useState<File | null>(null);
  const [oldDir, setOldDir] = useState('');
  const [newDir, setNewDir] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<any>(null);

  const runDiff = async () => {
    setBusy(true);
    setError('');
    setResult(null);
    try {
      if (mode === 'gamedata') {
        const res = await apiPost('/api/diff/gamedata-paths', { old_dir: oldDir, new_dir: newDir });
        setResult(res);
      } else {
        if (!oldFile || !newFile) {
          throw new Error('select both old and new files');
        }
        const fd = new FormData();
        fd.append('old', oldFile);
        fd.append('new', newFile);
        const endpoint =
          mode === 'items' ? '/api/diff/items' : mode === 'rttex' ? '/api/diff/rttex' : '/api/diff/binary';
        const res = await apiPost(endpoint, fd);
        setResult(res);
      }
    } catch (err: any) {
      setError(err.message || String(err));
    } finally {
      setBusy(false);
    }
  };

  const dropCls = 'flex cursor-pointer items-center justify-center border border-dashed border-line p-4 hover:border-hi hover:text-hi';

  return (
    <div className="space-y-3 p-3">
      <Panel title="diff studio" right="items.dat · rttex · apk/so/exe/mach-o · GameData" bodyClassName="space-y-2 p-2">
        <div className="flex flex-wrap gap-2">
          {[
            { id: 'items', label: 'items.dat' },
            { id: 'rttex', label: '.rttex pixels' },
            { id: 'binary', label: 'binary' },
            { id: 'gamedata', label: 'GameData dir' },
          ].map((m) => (
            <Btn
              key={m.id}
              active={mode === m.id}
              onClick={() => {
                setMode(m.id as any);
                setResult(null);
                setError('');
              }}
            >
              {m.label}
            </Btn>
          ))}
        </div>

        <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
          {mode === 'gamedata' ? (
            <>
              <input
                value={oldDir}
                onChange={(e) => setOldDir(e.target.value)}
                placeholder="old GameData path"
                className={inputCls}
              />
              <input
                value={newDir}
                onChange={(e) => setNewDir(e.target.value)}
                placeholder="new GameData path"
                className={inputCls}
              />
            </>
          ) : (
            <>
              <label className={dropCls}>
                {oldFile ? <span className="truncate text-hi">old: {oldFile.name}</span> : <span className="text-dim">old: select file</span>}
                <input type="file" className="hidden" onChange={(e) => setOldFile(e.target.files?.[0] || null)} />
              </label>
              <label className={dropCls}>
                {newFile ? <span className="truncate text-hi">new: {newFile.name}</span> : <span className="text-dim">new: select file</span>}
                <input type="file" className="hidden" onChange={(e) => setNewFile(e.target.files?.[0] || null)} />
              </label>
            </>
          )}
        </div>

        <div className="flex items-center gap-3">
          <Btn onClick={runDiff} disabled={busy} active={busy}>
            {busy ? 'diffing…' : 'run diff'}
          </Btn>
          {error && <span className="inv px-1">! {error}</span>}
        </div>
      </Panel>

      {result && (
        <Panel title="result" bodyClassName="space-y-3 p-2">
          {mode === 'rttex' && result.changes && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 md:grid-cols-6">
              {result.changes.slice(0, 36).map((c: any, idx: number) => (
                <div key={idx} className="border border-line p-1 text-center">
                  <div className="checker-bg flex h-24 items-center justify-center">
                    <img src={`/renders/${c.side_by_side_png || c.new_png}`} alt="diff" className="pixelated max-h-20 object-contain" />
                  </div>
                  <div className="text-[11px] text-hi">{c.classification}</div>
                  <div className="text-[11px] text-dim">
                    ({c.tx},{c.ty}) {c.changed_pixels}px
                  </div>
                </div>
              ))}
            </div>
          )}

          <pre className="max-h-[540px] overflow-auto border border-line p-2 text-[12px]">{JSON.stringify(result, null, 2)}</pre>
        </Panel>
      )}
    </div>
  );
};
