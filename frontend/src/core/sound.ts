// sound.ts — Efectos de sonido de interfaz (SoundWeaver, solo archivos WAV reales).
//
// Adaptación TS del SoundManager de la skill soundweaver: pool de nodos
// Audio clonados, volumen por sonido desde el manifiesto, preferencias
// persistidas y playback gateado por gesto del usuario (la promesa
// rechazada de play() se traga en silencio). Sin síntesis en runtime.
// Los WAV viven en public/sounds/ (subset elegido de la librería de 52).
import { lgmdm } from './lgmdm';

type SoundId =
  | 'click-crisp-primary'
  | 'loading-complete-chord'
  | 'error-soft-thud'
  | 'tab-switch'
  | 'toggle-switch-on'
  | 'toggle-switch-off'
  | 'modal-open-rise'
  | 'modal-close-fall'
  | 'notification-gentle-bell'
  | 'select-item'
  | 'success-subtle-ping'
  | 'warning-buzz'
  // audit 2026-12 (soundweaver plan): 4 sonidos nuevos del subset de los 52.
  | 'drawer-open'
  | 'drawer-close'
  | 'invalid-thunk'
  | 'error-sharp-alert';

const SOUNDS: Record<SoundId, { file: string; volume: number }> = {
  'click-crisp-primary': { file: '/sounds/click-crisp-primary.wav', volume: 0.42 },
  'loading-complete-chord': { file: '/sounds/loading-complete-chord.wav', volume: 0.42 },
  'error-soft-thud': { file: '/sounds/error-soft-thud.wav', volume: 0.4 },
  'tab-switch': { file: '/sounds/tab-switch.wav', volume: 0.32 },
  'toggle-switch-on': { file: '/sounds/toggle-switch-on.wav', volume: 0.4 },
  'toggle-switch-off': { file: '/sounds/toggle-switch-off.wav', volume: 0.38 },
  'modal-open-rise': { file: '/sounds/modal-open-rise.wav', volume: 0.34 },
  'modal-close-fall': { file: '/sounds/modal-close-fall.wav', volume: 0.32 },
  'notification-gentle-bell': { file: '/sounds/notification-gentle-bell.wav', volume: 0.42 },
  'select-item': { file: '/sounds/select-item.wav', volume: 0.35 },
  'success-subtle-ping': { file: '/sounds/success-subtle-ping.wav', volume: 0.38 },
  'warning-buzz': { file: '/sounds/warning-buzz.wav', volume: 0.42 },
  // Volúmenes = recommendedVolume del manifiesto (soundweaver v2.0.0).
  'drawer-open': { file: '/sounds/drawer-open.wav', volume: 0.32 },
  'drawer-close': { file: '/sounds/drawer-close.wav', volume: 0.3 },
  'invalid-thunk': { file: '/sounds/invalid-thunk.wav', volume: 0.4 },
  'error-sharp-alert': { file: '/sounds/error-sharp-alert.wav', volume: 0.45 },
};

const STORAGE_KEY = 'lgmdm-sfx-prefs';

interface SfxPrefs {
  masterVolume?: number;
  muted?: boolean;
  enabled?: boolean;
}

function readPrefs(): SfxPrefs {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}') as SfxPrefs;
  } catch {
    return {};
  }
}

function writePrefs(prefs: SfxPrefs): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    /* ignore */
  }
}

function respectsReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

class SoundManager {
  private pool = new Map<SoundId, HTMLAudioElement>();
  private masterVolume: number;
  private muted: boolean;
  private enabled: boolean;

  constructor() {
    const prefs = readPrefs();
    this.masterVolume = prefs.masterVolume ?? 0.5;
    this.muted = prefs.muted ?? false;
    // Sin preferencia guardada: prefers-reduced-motion arranca deshabilitado.
    this.enabled = prefs.enabled ?? !respectsReducedMotion();
    this.preloadAll();
  }

  private preloadAll(): void {
    if (typeof Audio === 'undefined') return;
    (Object.keys(SOUNDS) as SoundId[]).forEach((id) => {
      if (this.pool.has(id)) return;
      const a = new Audio();
      a.preload = 'auto';
      a.src = SOUNDS[id].file;
      this.pool.set(id, a);
    });
  }

  play(id: SoundId, volumeOverride?: number): void {
    if (!this.enabled || this.muted) return;
    if (typeof Audio === 'undefined') return;
    const base = this.pool.get(id);
    const node = base ? (base.cloneNode(true) as HTMLAudioElement) : new Audio(SOUNDS[id].file);
    const perSound = volumeOverride ?? SOUNDS[id].volume;
    node.volume = Math.min(1, Math.max(0, perSound * this.masterVolume));
    const p = node.play();
    if (p && typeof p.catch === 'function') p.catch(() => {});
  }

  setVolume(v: number): void {
    this.masterVolume = Math.min(1, Math.max(0, v));
    this.persist();
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
    this.persist();
  }

  toggleMute(): boolean {
    this.muted = !this.muted;
    this.persist();
    return this.muted;
  }

  getState(): { muted: boolean; volume: number; enabled: boolean } {
    return { muted: this.muted, volume: this.masterVolume, enabled: this.enabled };
  }

  private persist(): void {
    writePrefs({ masterVolume: this.masterVolume, muted: this.muted, enabled: this.enabled });
  }
}

export const sfx = new SoundManager();

export function playSound(id: SoundId, volumeOverride?: number): void {
  sfx.play(id, volumeOverride);
}

// audit 2026-12: `getSfxState` eliminado — 0 lectores en todo el frontend
// (src + index.html/login.html) y no estaba en window.LGMDM ni en window.

// ── Controles del header (#sound-toggle-btn + #sound-volume) ───────────

function refreshSoundControls(): void {
  const btn = document.getElementById('sound-toggle-btn') as HTMLButtonElement | null;
  const range = document.getElementById('sound-volume') as HTMLInputElement | null;
  const { muted, volume } = sfx.getState();
  if (btn) {
    btn.setAttribute('aria-pressed', String(muted));
    btn.setAttribute('aria-label', muted ? 'Activar sonidos de interfaz' : 'Silenciar sonidos de interfaz');
    btn.title = muted ? 'Sonidos desactivados — clic para activarlos' : 'Silenciar sonidos de interfaz';
  }
  if (range) range.value = String(Math.round(volume * 100));
}

export function initSoundControls(): void {
  const btn = document.getElementById('sound-toggle-btn') as HTMLButtonElement | null;
  const range = document.getElementById('sound-volume') as HTMLInputElement | null;
  if (btn && btn.dataset.sfxBound !== '1') {
    btn.dataset.sfxBound = '1';
    btn.addEventListener('click', () => {
      sfx.toggleMute();
      refreshSoundControls();
    });
  }
  if (range && range.dataset.sfxBound !== '1') {
    range.dataset.sfxBound = '1';
    range.addEventListener('input', () => {
      sfx.setVolume(Number(range.value) / 100);
      if (sfx.getState().muted && Number(range.value) > 0) sfx.setMuted(false);
      refreshSoundControls();
    });
  }
  refreshSoundControls();
}

// ── Delegación global: CTA primarios, tabs y premium (a prueba de lazy) ─

let delegatedBound = false;

function onDelegatedClick(e: MouseEvent): void {
  const target = e.target as HTMLElement | null;
  if (!target || typeof target.closest !== 'function') return;

  const premiumBtn = target.closest('#btnOpenPremiumSuite');
  if (premiumBtn) {
    playSound('modal-open-rise');
    return;
  }
  const closeBtn = target.closest('#closePremiumSuite');
  if (closeBtn) {
    playSound('modal-close-fall');
    return;
  }

  const downloadBtn = target.closest<HTMLButtonElement>('#btnDownload');
  if (downloadBtn && !downloadBtn.disabled) {
    playSound('success-subtle-ping');
    return;
  }

  if (target.closest('.preset-btn')) {
    playSound('select-item');
    return;
  }

  const primary = target.closest<HTMLButtonElement>(
    '#btnMaster, #btnAutoMaster, #btnMasterSync, #btnAnalyze, #btnAnalyzeGrid',
  );
  if (primary && !primary.disabled) {
    playSound('click-crisp-primary');
    return;
  }

  if (target.closest('#sidebarTabs .sidebar-tab, .mb-tab')) {
    playSound('tab-switch');
  }
}

function bindDelegatedClicks(): void {
  if (delegatedBound) return;
  delegatedBound = true;
  document.addEventListener('click', onDelegatedClick);
  window.addEventListener('lgmdm:preview-ready', (e) => {
    if ((e as CustomEvent<{ ready?: boolean }>).detail?.ready) {
      playSound('notification-gentle-bell');
    }
  });
}

// Auto-boot (mismo patrón que theme/switcher): bindea controles y delegación.
const _g = lgmdm();
if (!_g.soundBound) {
  _g.soundBound = true;
  bindDelegatedClicks();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initSoundControls(), { once: true });
  } else {
    initSoundControls();
  }
}
