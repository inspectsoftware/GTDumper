import React from 'react';

const GT_COLORS: Record<string, string> = {
  '0': '#ffffff',
  '1': '#adf4ff',
  '2': '#49fc00',
  '3': '#bfdaff',
  '4': '#ff271d',
  '5': '#ebb7ff',
  '6': '#ffca6f',
  '7': '#e6e6e6',
  '8': '#ff9445',
  '9': '#ffee7d',
  '!': '#d1fff9',
  '@': '#ffcdc9',
  '#': '#ff8ff3',
  '$': '#fffcc5',
  '^': '#b5ff97',
  '&': '#feebff',
  w: '#ffffff',
  o: '#fce6ba',
  p: '#ffdff1',
  b: '#000000',
  q: '#0c60a4',
  e: '#19b9ff',
  r: '#6fd357',
  t: '#2f830d',
  a: '#515151',
  s: '#9e9e9e',
  c: '#50ffff',
  '`': '',
};

/** Render native Growtopia color-coded text (e.g. "`2Wolf Whistle``") cleanly in React. */
export const GtColoredText: React.FC<{ text: string; className?: string }> = ({ text, className }) => {
  if (!text) return null;
  const parts: { text: string; color?: string }[] = [];
  let currentColor: string | undefined;
  let buf = '';

  for (let i = 0; i < text.length; i++) {
    if (text[i] === '`' && i + 1 < text.length) {
      const code = text[i + 1];
      if (code in GT_COLORS) {
        if (buf) {
          parts.push({ text: buf, color: currentColor });
          buf = '';
        }
        currentColor = code === '`' ? undefined : GT_COLORS[code];
        i++;
        continue;
      }
    }
    buf += text[i];
  }
  if (buf) {
    parts.push({ text: buf, color: currentColor });
  }

  return (
    <span className={className}>
      {parts.map((p, idx) => (
        <span key={idx} style={p.color ? { color: p.color } : undefined}>
          {p.text}
        </span>
      ))}
    </span>
  );
};
