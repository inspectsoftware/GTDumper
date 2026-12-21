import React, { useEffect, useState } from 'react';
import { apiGet, formatBytes } from '../api/client';
import { Dossiers } from '../components/Dossiers';
import { Btn, Empty, Loading, Panel, Tag } from '../components/term';

const diffLineCls = (line: string) => {
  if (line.startsWith('@@')) return 'inv';
  if (line.startsWith('+')) return 'text-hi';
  if (line.startsWith('-')) return 'text-dim';
  return '';
};

const ENTROPY_WIDTH = 16;

export const FeaturesCodeView: React.FC = () => {
  const [data, setData] = useState<any>(null);
  const [tab, setTab] = useState<'flags' | 'dossiers' | 'rmlui' | 'binary' | 'diffs'>('flags');
  const [selectedConfig, setSelectedConfig] = useState<string>('FeatureEnableFlags.yaml');

  useEffect(() => {
    apiGet('/api/features').then((res) => {
      setData(res);
      const keys = Object.keys(res.configs || {});
      if (keys.length && !keys.includes(selectedConfig)) {
        setSelectedConfig(keys[0]);
      }
    });
  }, []);

  if (!data) {
    return <Loading>loading features</Loading>;
  }

  const configKeys = Object.keys(data.configs || {}).sort();
  const activeCfg = data.configs?.[selectedConfig];

  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap gap-2">
        {[
          { id: 'flags', label: `flags+configs ${configKeys.length}` },
          { id: 'dossiers', label: 'dossiers' },
          { id: 'rmlui', label: `rmlui models ${data.cpp_models?.length || 0}` },
          { id: 'binary', label: `binary ${data.binary_reports?.length || 0}` },
          { id: 'diffs', label: `live diffs ${data.gamedata_diffs?.length || 0}` },
        ].map((t) => (
          <Btn key={t.id} active={tab === t.id} onClick={() => setTab(t.id as any)}>
            {t.label}
          </Btn>
        ))}
      </div>

      {tab === 'dossiers' && <Dossiers />}

      {tab === 'flags' && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-[44ch_1fr]">
          <Panel title="GameData/Configs/*.yaml" right={configKeys.length} bodyClassName="">
            {configKeys.map((k) => (
              <button
                key={k}
                onClick={() => setSelectedConfig(k)}
                className={`flex w-full justify-between gap-3 px-2 py-px text-left ${
                  selectedConfig === k ? 'bg-sel text-hi' : 'hover:bg-bg2'
                }`}
              >
                <span className="truncate">{k}</span>
                <span className="shrink-0 text-dim">{formatBytes(data.configs[k].size)}</span>
              </button>
            ))}
          </Panel>
          {activeCfg ? (
            <Panel title={activeCfg.name} right={`sha256:${activeCfg.sha256.slice(0, 16)} origin:${activeCfg.origin}`}>
              <pre className="max-h-[560px] overflow-auto text-[12px] text-hi">{activeCfg.raw}</pre>
            </Panel>
          ) : (
            <Empty>no config selected</Empty>
          )}
        </div>
      )}

      {tab === 'rmlui' && (
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
          {(data.cpp_models || []).map((m: any) => (
            <Panel key={m.model} title={m.model} right={`${m.screens.length} rml screen(s)`}>
              <div className="flex flex-wrap gap-1 text-[12px]">
                {m.screens.map((s: string) => (
                  <Tag key={s}>{s}</Tag>
                ))}
              </div>
              {m.events?.length > 0 && (
                <div className="mt-2">
                  <div className="text-[12px] text-dim">event callbacks</div>
                  <div className="flex flex-wrap gap-x-3 text-[12px] text-hi">
                    {m.events.slice(0, 14).map((ev: string) => (
                      <span key={ev}>{ev}</span>
                    ))}
                  </div>
                </div>
              )}
              {m.bindings?.length > 0 && (
                <div className="mt-2">
                  <div className="text-[12px] text-dim">bound expressions</div>
                  <div className="max-h-28 overflow-y-auto border border-line px-2 text-[11px]">
                    {m.bindings.slice(0, 18).join('  ·  ')}
                  </div>
                </div>
              )}
            </Panel>
          ))}
        </div>
      )}

      {tab === 'binary' && (
        <div className="space-y-3">
          {(data.binary_reports || []).map((b: any) => (
            <Panel key={b.id} title={`${b.label}  ${b.filename}`} right={<Tag on>{b.packer}</Tag>} bodyClassName="">
              <div className="px-2 text-[12px] text-dim">
                {b.format} · {b.report?.header?.arch} · {formatBytes(b.file_size)} · sha256:{b.sha256.slice(0, 16)}
              </div>
              {b.report?.header?.sections?.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="inv text-left">
                        <th className="px-2 font-normal">section</th>
                        <th className="px-2 font-normal">vaddr</th>
                        <th className="px-2 font-normal">vsize</th>
                        <th className="px-2 font-normal">raw</th>
                        <th className="px-2 font-normal">entropy</th>
                      </tr>
                    </thead>
                    <tbody>
                      {b.report.header.sections.map((sec: any) => {
                        const filled = Math.round((Math.min(sec.entropy, 8) / 8) * ENTROPY_WIDTH);
                        const high = sec.entropy > 7.2;
                        return (
                          <tr key={sec.name} className="hover:bg-bg2">
                            <td className="px-2 text-hi">{sec.name}</td>
                            <td className="px-2">{sec.virtual_addr}</td>
                            <td className="px-2">{formatBytes(sec.virtual_size)}</td>
                            <td className="px-2">{formatBytes(sec.raw_size)}</td>
                            <td className="whitespace-pre px-2">
                              <span className="text-dim">[</span>
                              <span className={high ? 'text-hi' : 'text-dim'}>{'|'.repeat(filled)}</span>
                              {' '.repeat(ENTROPY_WIDTH - filled)}
                              <span className="text-dim">]</span> <span className={high ? 'inv' : ''}>{sec.entropy}</span>
                              {high && <span className="text-hi"> !</span>}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="px-2 text-[11px] text-dim">
                Growtopia.exe is XProtect-packed (.xps2); diff two .apk (libgrowtopia.so) or Mach-O builds in diff studio for symbols, On* handlers and ITEM_ID_* constants
              </div>
            </Panel>
          ))}
        </div>
      )}

      {tab === 'diffs' && (
        <div className="space-y-3">
          {(data.gamedata_diffs || []).map((gd: any) => (
            <Panel key={gd.id} title={`[${gd.category}] ${gd.asset_path}`} right={gd.source}>
              <div className="text-[12px]">{gd.summary}</div>
              {gd.unified_diff && (
                <pre className="mt-1 max-h-60 overflow-auto border border-line px-2 text-[12px]">
                  {String(gd.unified_diff)
                    .split('\n')
                    .map((line: string, i: number) => (
                      <div key={i} className={diffLineCls(line)}>
                        {line || ' '}
                      </div>
                    ))}
                </pre>
              )}
            </Panel>
          ))}
        </div>
      )}
    </div>
  );
};
