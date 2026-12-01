// Modo avançado: o app abre no simples (só o que serve para fazer o vídeo) e quem quer ver tudo liga aqui. Nada é
// removido: painéis técnicos, avisos e telas de gestão voltam com ele ligado. A escolha fica neste navegador.
import { useSyncExternalStore } from 'react';
import { isBoolean, readLocal, writeLocal } from './data';

const KEY = 'vulto.avancado';
const listeners = new Set<() => void>();
let current: boolean | null = null;

const read = () => {
  if (current === null) current = readLocal<boolean>(KEY, false, isBoolean);
  return current;
};

export const setAdvanced = (on: boolean) => {
  current = on;
  writeLocal(KEY, on);
  listeners.forEach((l) => l());
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  // Outra aba do app mudou a escolha: esta acompanha.
  const onStorage = (e: StorageEvent) => {
    if (e.key !== KEY) return;
    current = null;
    listener();
  };
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
};

/** O modo avançado está ligado? */
export const useAdvanced = () => useSyncExternalStore(subscribe, read, () => false);
