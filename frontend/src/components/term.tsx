import React from 'react';

const SEV: Record<string, { tag: string; cls: string }> = {
  LEAK: { tag: 'LEAK', cls: 'inv' },
  CRITICAL: { tag: 'CRIT', cls: 'font-bold text-hi' },
  FEATURE: { tag: 'FEAT', cls: 'text-hi' },
  UPDATE: { tag: 'UPDT', cls: '' },
  INFO: { tag: 'INFO', cls: 'text-dim' },
};

export function Sev({ sev }: { sev: string }) {
  const s = SEV[sev] ?? { tag: sev.slice(0, 4), cls: 'text-dim' };
  return <span className={`px-px ${s.cls}`}>{s.tag}</span>;
}

export function Panel({
  title,
  right,
  className = '',
  bodyClassName = 'p-2',
  children,
}: {
  title: React.ReactNode;
  right?: React.ReactNode;
  className?: string;
  bodyClassName?: string;
  children: React.ReactNode;
}) {
  return (
    <section className={`min-w-0 border border-line ${className}`}>
      <header className="flex items-center justify-between gap-3 border-b border-line px-2">
        <span className="truncate text-hi">{title}</span>
        {right && <span className="shrink-0 text-dim">{right}</span>}
      </header>
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

export function Kv({ k, children, width = 'w-36' }: { k: React.ReactNode; children: React.ReactNode; width?: string }) {
  return (
    <div className="flex gap-3">
      <span className={`shrink-0 text-dim ${width}`}>{k}</span>
      <span className="min-w-0 truncate">{children}</span>
    </div>
  );
}

export function Btn({
  active,
  className = '',
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { active?: boolean }) {
  return (
    <button
      aria-pressed={active}
      {...props}
      className={`border px-2 disabled:opacity-40 ${
        active ? 'inv border-hi' : 'border-line hover:border-hi hover:text-hi'
      } ${className}`}
    />
  );
}

export const inputCls = 'border border-line bg-bg px-2 text-hi outline-none placeholder:text-dim focus:border-hi';

export function Tag({ on, children }: { on?: boolean; children: React.ReactNode }) {
  return <span className={`px-1 ${on ? 'inv' : 'border border-line text-dim'}`}>{children}</span>;
}

export function Loading({ children = 'loading' }: { children?: React.ReactNode }) {
  return <div className="cursor-blink p-3 text-dim">{children} </div>;
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="p-3 text-dim">{children}</div>;
}

export function Meter({ label, value, max, note, width = 30 }: { label: string; value: number; max: number; note: string; width?: number }) {
  const filled = max > 0 ? Math.round((Math.min(value, max) / max) * width) : 0;
  return (
    <div className="flex whitespace-pre">
      <span className="w-[6ch] text-hi">{label}</span>
      <span className="text-dim">[</span>
      <span className="text-hi">{'|'.repeat(filled)}</span>
      <span>{' '.repeat(width - filled)}</span>
      <span className="text-dim">]</span>
      <span className="ml-2 truncate">{note}</span>
    </div>
  );
}

export const hms = (ts: number) => new Date(ts * 1000).toLocaleTimeString('en-GB');
export const num = (v: number | undefined | null) => (v ?? 0).toLocaleString();
