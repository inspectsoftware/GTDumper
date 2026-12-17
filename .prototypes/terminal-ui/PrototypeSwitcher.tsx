import { useEffect } from 'react';

interface Variant {
  key: string;
  name: string;
}

export function PrototypeSwitcher({ variants, current, onSelect }: { variants: Variant[]; current: string; onSelect: (key: string) => void }) {
  const idx = Math.max(0, variants.findIndex((v) => v.key === current));
  const step = (d: number) => onSelect(variants[(idx + d + variants.length) % variants.length].key);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) return;
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.key === 'ArrowLeft') step(-1);
      if (e.key === 'ArrowRight') step(1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  if (import.meta.env.PROD) return null;

  return (
    <div className="fixed bottom-24 left-1/2 z-[100] flex -translate-x-1/2 items-center gap-1 rounded-full bg-yellow-300 px-1 py-1 font-sans text-sm font-semibold text-black shadow-[0_4px_24px_rgba(0,0,0,.6)]">
      <button onClick={() => step(-1)} className="rounded-full px-3 py-1 hover:bg-yellow-400" aria-label="Previous variant">
        ←
      </button>
      <span className="min-w-[16ch] text-center">
        {variants[idx].key} ({variants[idx].name})
      </span>
      <button onClick={() => step(1)} className="rounded-full px-3 py-1 hover:bg-yellow-400" aria-label="Next variant">
        →
      </button>
    </div>
  );
}
