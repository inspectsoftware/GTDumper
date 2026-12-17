import { useState } from 'react';
import { App } from '../../App';
import { PrototypeSwitcher } from '../../components/PrototypeSwitcher';
import './terminal.css';
import * as A from './VariantA';
import * as B from './VariantB';
import * as C from './VariantC';

const VARIANTS = [
  { key: 'A', name: A.name, Component: A.VariantA },
  { key: 'B', name: B.name, Component: B.VariantB },
  { key: 'C', name: C.name, Component: C.VariantC },
  { key: 'Z', name: 'current UI', Component: App },
];

export function PrototypeRoot() {
  const [key, setKey] = useState(() => new URLSearchParams(location.search).get('variant') ?? 'A');
  const variant = VARIANTS.find((v) => v.key === key) ?? VARIANTS[0];

  const select = (k: string) => {
    const url = new URL(location.href);
    url.searchParams.set('variant', k);
    history.replaceState(null, '', url);
    setKey(k);
  };

  return (
    <>
      <variant.Component key={variant.key} />
      <PrototypeSwitcher variants={VARIANTS} current={variant.key} onSelect={select} />
    </>
  );
}
