import React, { useEffect, useState } from 'react';
import { apiGet, formatBytes } from '../api/client';
import { Btn, inputCls, Loading, num, Panel } from '../components/term';

interface SpritesViewProps {
  initialSheet?: string | null;
}

const cellStatusCls = (status: string) =>
  status === 'unmapped' ? 'inv px-px' : status === 'mapped' ? 'text-hi' : 'text-dim';

export const SpritesView: React.FC<SpritesViewProps> = ({ initialSheet }) => {
  const [sheets, setSheets] = useState<any[]>([]);
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<string>(initialSheet || 'tiles_page18.rttex');
  const [source, setSource] = useState<'cdn' | 'local'>('cdn');
  const [audit, setAudit] = useState<any>(null);
  const [loadingAudit, setLoadingAudit] = useState(false);
  const [showOverlay, setShowOverlay] = useState(true);
  const [onlyUnmapped, setOnlyUnmapped] = useState(false);
  const [hoveredCell, setHoveredCell] = useState<any>(null);

  useEffect(() => {
    if (initialSheet) {
      setSelected(initialSheet.split('/').pop() || initialSheet);
    }
  }, [initialSheet]);

  useEffect(() => {
    apiGet('/api/sprites/sheets').then((r) => {
      const list = r.sheets || [];
      setSheets(list);
      if (list.length > 0 && !initialSheet && !list.some((s: any) => s.name === selected)) {
        setSelected(list[0].name);
      }
    });
  }, []);

  useEffect(() => {
    if (!selected) return;
    setLoadingAudit(true);
    setHoveredCell(null);
    apiGet(`/api/sprites/sheet/${encodeURIComponent(selected)}/audit?source=${source}`)
      .then((res) => setAudit(res))
      .catch(() => setAudit(null))
      .finally(() => setLoadingAudit(false));
  }, [selected, source]);

  const filteredSheets = sheets.filter((s) => s.name.toLowerCase().includes(search.toLowerCase()));

  return (
    <div className="grid grid-cols-1 gap-3 p-3 lg:grid-cols-[38ch_minmax(0,1fr)]">
      <Panel title="rttex sheets" right={`${filteredSheets.length}/${sheets.length}`} className="self-start" bodyClassName="">
        <div className="border-b border-line p-1">
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="/ filter"
            className={`${inputCls} w-full`}
          />
        </div>
        <div className="max-h-[680px] overflow-y-auto">
          {filteredSheets.map((s) => (
            <button
              key={s.name}
              onClick={() => setSelected(s.name)}
              className={`grid w-full grid-cols-[minmax(0,1fr)_3ch_9ch] gap-x-2 px-2 py-px text-left ${
                selected === s.name ? 'bg-sel text-hi' : 'hover:bg-bg2'
              }`}
            >
              <span className="truncate">{s.name}</span>
              <span className="text-hi">{s.has_cdn_update ? 'new' : ''}</span>
              <span className="text-right text-dim">{formatBytes(s.cdn_size || s.size)}</span>
            </button>
          ))}
        </div>
      </Panel>

      <div className="min-w-0 space-y-3">
        <Panel title={selected} bodyClassName="flex flex-wrap items-center justify-between gap-2 px-2 py-1">
          <div className="flex flex-wrap gap-x-3 text-dim">
            {audit && (
              <>
                <span>
                  {audit.width}×{audit.height}px
                </span>
                <span>
                  {audit.cols}×{audit.rows} @ {audit.cell_size}px
                </span>
                <span>
                  mapped <span className="text-hi">{num(audit.stats.mapped_direct)}</span>
                </span>
                <span>
                  unmapped/orphan <span className="inv px-px">{num(audit.stats.unmapped_orphans)}</span>
                </span>
              </>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Btn active={source === 'cdn'} onClick={() => setSource('cdn')}>
              cdn
            </Btn>
            <Btn active={source === 'local'} onClick={() => setSource('local')}>
              local
            </Btn>
            <span className="text-dim">|</span>
            <Btn active={showOverlay} onClick={() => setShowOverlay(!showOverlay)}>
              overlay
            </Btn>
            <Btn active={onlyUnmapped} onClick={() => setOnlyUnmapped(!onlyUnmapped)}>
              unmapped only
            </Btn>
          </div>
        </Panel>

        {hoveredCell && (
          <div className="flex items-center gap-3 border border-line p-2">
            <div className="checker-bg flex h-16 w-16 shrink-0 items-center justify-center border border-line">
              <img
                src={`/api/sprites/cell/${encodeURIComponent(selected)}/${hoveredCell.tx}/${hoveredCell.ty}.png?scale=4&source=${source}`}
                alt="cell"
                className="pixelated h-14 w-14 object-contain"
              />
            </div>
            <div className="min-w-0">
              <div>
                <span className="text-hi">
                  cell ({hoveredCell.tx}, {hoveredCell.ty})
                </span>{' '}
                <span className={cellStatusCls(hoveredCell.status)}>{hoveredCell.status.toUpperCase()}</span>
                <span className="ml-3 text-dim">{hoveredCell.visible_pixels} px visible</span>
              </div>
              <div className="truncate">
                {hoveredCell.items?.length > 0
                  ? hoveredCell.items.map((it: any) => `#${it.id} ${it.name}`).join(' · ')
                  : hoveredCell.status === 'unmapped'
                  ? '! no items.dat reference: possible hidden / pre-release asset'
                  : 'animation / auto-tile neighbor frame'}
              </div>
            </div>
          </div>
        )}

        <div className="overflow-auto border border-line p-2">
          {loadingAudit ? (
            <Loading>decoding rttex, auditing grid</Loading>
          ) : (
            <div className="checker-bg relative inline-block">
              <img
                src={`/api/sprites/sheet/${encodeURIComponent(selected)}.png?source=${source}`}
                alt={selected}
                className="pixelated block max-w-none"
                style={{ width: audit?.width || 1024, height: audit?.height || 1024 }}
              />
              {showOverlay &&
                audit?.grid_cells?.map((cell: any) => {
                  if (onlyUnmapped && cell.status !== 'unmapped') return null;
                  const border =
                    cell.status === 'unmapped'
                      ? 'border-hi bg-hi/15 hover:bg-hi/35'
                      : cell.status === 'mapped'
                      ? 'border-dim/40 hover:border-hi hover:bg-hi/15'
                      : 'border-line/40 hover:border-dim';
                  return (
                    <div
                      key={`${cell.tx}-${cell.ty}`}
                      onMouseEnter={() => setHoveredCell(cell)}
                      onClick={() => setHoveredCell(cell)}
                      style={{
                        left: cell.tx * audit.cell_size,
                        top: cell.ty * audit.cell_size,
                        width: audit.cell_size,
                        height: audit.cell_size,
                      }}
                      className={`absolute cursor-pointer border transition-colors ${border}`}
                      title={`(${cell.tx},${cell.ty}) ${cell.status}`}
                    />
                  );
                })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
