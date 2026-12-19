// core/lgmdm.ts — Accesor ÚNICO al namespace global `window.LGMDM`.
//
// Antes cada módulo definía su propia copia de `lg()`/`lgmdm()` con un slice
// tipado ad-hoc (39 definiciones). Como los slices no coincidían entre sí,
// los módulos terminaban casteando (`as unknown as`) en cada frontera — la
// causa raíz del bug de contrato `metrics` (TS2345). Migration 2026-12-11:
//
//  - Los slices que montan los módulos core (api, ui, dom, utils, metrics,
//    state, formatters) tienen tipo concreto y compartido acá.
//  - Todos los slices montados por features están declarados acá con su
//    forma de uso real (ai, analysis, console/masterConsole, mixerEngine,
//    params, mastering, reference, previewController, …); ya no queda un
//    índice `[key: string]: any` de escape en el namespace raíz. Los
//    índices `[key: string]: unknown` internos de cada slice absorben las
//    extensiones dinámicas de los módulos que cuelgan props extra.
//  - `state` se intersecta con `Record<string, any>` porque el estado
//    público acumula props dinámicas por módulo (abSnapshotA, etc.) que
//    `PublicState` no declara; las props declaradas conservan su tipo.

import type { PublicState, ThemePalette } from './state';
import type { bindOnce, escapeHtml, getContent, safeAudioSrc, showStatus, showToast, clearResults } from './ui';
import type { byId, cachedEl, invalidateCachedEl, requireById } from './dom';
import type { clamp, clamp01, formatDbValue, formatLinearThresholdToDb, genUUID, logFreq, getPrefersReducedMotion, prefersReducedMotion } from './utils';
import type { MetricsEvent, MetricsSnapshot } from './metrics-store';
import type { ApiClient, DownloadResult, WsAuthTarget } from './api';
import type { ModalHandle, ModalOptions } from './modal-helper';

/** Slice `api` montado por core/api (bridge `window.LGMDM.api`). */
export interface LgmdmApiSlice {
  apiBase?: () => string;
  apiUrl?: (path?: string) => string;
  wsUrl?: (path?: string) => string;
  wsAuthUrl?: (path?: string) => Promise<WsAuthTarget>;
  hasSession?: () => boolean;
  /** @deprecated compat: devuelve 'cookie-session' si hay sesión, ya no un JWT. */
  authToken?: () => string;
  csrfToken?: () => string;
  authHeaders?: (extra?: HeadersInit, method?: string) => Record<string, string>;
  apiFetch?: <T>(endpoint: string, options?: RequestInit) => Promise<T>;
  downloadAuthenticated?: (endpoint: string, options?: { filename?: string } & RequestInit) => Promise<DownloadResult>;
  resolveApiTarget?: (path: string) => string;
  client?: ApiClient;
}

/** Slice `ui` montado por core/ui (bridge `window.LGMDM.ui`). El índice
 *  absorbe extensiones de otros módulos (modal-helper cuelga openModal…). */
export interface LgmdmUiSlice {
  bindOnce?: typeof bindOnce;
  initDeclarativeControls?: () => void;
  escapeHtml?: typeof escapeHtml;
  safeAudioSrc?: typeof safeAudioSrc;
  getContent?: typeof getContent;
  clearResults?: typeof clearResults;
  showStatus?: typeof showStatus;
  showToast?: typeof showToast;
  openModal?: (opts?: ModalOptions) => ModalHandle | null;
  closeModal?: (modalEl: HTMLElement) => void;
  isModalOpen?: (modalEl: HTMLElement) => boolean;
  closeAllModals?: () => void;
  teardownModals?: () => void;
  [key: string]: unknown;
}

/** Slice `dom` montado por core/dom (bridge `window.LGMDM.dom`). */
export interface LgmdmDomSlice {
  cachedEl?: typeof cachedEl;
  invalidateCachedEl?: typeof invalidateCachedEl;
  byId?: typeof byId;
  requireById?: typeof requireById;
  [key: string]: unknown;
}

/** Slice `utils` montado por core/utils (bridge `window.LGMDM.utils`). */
export interface LgmdmUtilsSlice {
  clamp?: typeof clamp;
  clamp01?: typeof clamp01;
  genUUID?: typeof genUUID;
  formatDbValue?: typeof formatDbValue;
  formatLinearThresholdToDb?: typeof formatLinearThresholdToDb;
  logFreq?: typeof logFreq;
  getPrefersReducedMotion?: typeof getPrefersReducedMotion;
  prefersReducedMotion?: typeof prefersReducedMotion;
  [key: string]: unknown;
}

/** Slice `metrics` (contrato real de core/metrics-store). */
export interface LgmdmMetricsSlice {
  subscribe?: (cb: (event: MetricsEvent) => void) => () => void;
  publish?: (data: unknown, meta?: { source?: string }) => MetricsSnapshot | null;
}

/** Instancia mínima de un widget pro (contrato runtime de premium-suite). */
export interface ProWidgetInstanceLike {
  init?(...args: unknown[]): unknown;
  update?(...args: unknown[]): unknown;
}

/** Clase widget montada en `LGMDM.proFeatures.<algo>Widget`. */
export type ProWidgetClassLike = new () => ProWidgetInstanceLike;

/** Slice `proFeatures.audioTap` (tipo exacto de core/audio-tap). */
export type LgmdmAudioTapSlice = typeof import('./audio-tap').audioTap;

/** Slice `proFeatures`: widgets por nombre legacy + registro `widgets` + tabs. */
export interface LgmdmProFeaturesSlice {
  widgets?: Record<string, unknown>;
  tabs?: Record<string, ((container: HTMLElement, metrics?: unknown) => void) | undefined>;
  audioTap?: LgmdmAudioTapSlice;
  crossDemaskWidget?: ProWidgetClassLike;
  drMeterWidget?: ProWidgetClassLike;
  isoCompensationWidget?: ProWidgetClassLike;
  loudnessPenaltyWidget?: ProWidgetClassLike;
  loudnessWarWidget?: ProWidgetClassLike;
  msImagerWidget?: ProWidgetClassLike;
  multibandTransientWidget?: ProWidgetClassLike;
  phantomSubWidget?: ProWidgetClassLike;
  phaseRotationWidget?: ProWidgetClassLike;
  referenceMatchWidget?: ProWidgetClassLike;
  resonanceTamerWidget?: ProWidgetClassLike;
  reverbWidget?: ProWidgetClassLike;
  saturationWidget?: ProWidgetClassLike;
  spectralTiltWidget?: ProWidgetClassLike;
  [key: string]: unknown;
}

/** Spec mínima aceptada por `proInsertRack.create` desde los widgets. */
export interface LgmdmInsertSpecLike {
  id: string;
  title?: string | undefined;
  endpoint?: string | undefined;
  widget?: unknown;
}

/** Slice `proInsertRack` (API pública de features/pro/insert-rack). */
export interface LgmdmProInsertRackSlice {
  create?(spec: LgmdmInsertSpecLike): unknown;
  CATALOG?: Record<string, unknown>;
  registry?: Record<string, unknown>;
  teardown?: () => void;
}

/** Slice `formatters` montado por core/state. */
export interface LgmdmFormattersSlice {
  formatDbValue: (v: unknown, digits?: number) => string;
  formatLinearThresholdToDb: (v: unknown, digits?: number) => string;
  genUUID: () => string;
  getTrackBaseName: () => string;
  currentTrackNameParam: () => string;
  prefillTrackNameFromFile: () => void;
}

/** Slice `ai` (features/ai/assistant): contexto del análisis para sugerencias. */
export interface LgmdmAiSlice {
  setContext?: (data: Record<string, unknown> | null) => void;
}

/** Slice `analysis` (features/analysis/view + features/ai/assistant). */
export interface LgmdmAnalysisSlice {
  request?(opts?: { clear?: boolean }): Promise<unknown>;
  redraw?: () => void;
  teardown?: () => void;
}

/** Slice `console`/`masterConsole` (features/canvas/master-console; mismo objeto). */
export interface LgmdmMasterConsoleSlice {
  getChainOverrides?: () => { comp_bypass: boolean; stereo_bypass: boolean; limiter_bypass: boolean };
  isPlaying?: () => boolean;
  setAB?: (mode: 'master' | 'original') => void;
  toggleAB?: () => void;
  schedulePreview?: () => void;
  stopAllPlayback?: () => void;
  syncChainMeters?: (metrics: Record<string, unknown> | null) => void;
  setStageBypass?(stage: string, bypass: boolean): void;
  teardown?: () => void;
  previewTimer?: ReturnType<typeof setTimeout> | null;
  consoleWired?: boolean;
  state?: { playing?: boolean; [key: string]: unknown };
  [key: string]: unknown;
}

/** Slice `params` (features/canvas/params-builder): colector y preview de parámetros. */
export interface LgmdmParamsSlice {
  collect?: () => Record<string, string | boolean | number | undefined>;
  build?: () => URLSearchParams;
  apply?: (params: Record<string, unknown>) => number;
  renderPreview?(paramsObj: Record<string, unknown>, opts?: {
    onConfirm?: () => void;
    onCancel?: () => void;
    confirmLabel?: string;
    readOnly?: boolean;
    title?: string;
  }): void;
  [key: string]: unknown;
}

/** Slice `mastering` (features/workspace/mastering-actions): submit sincrónico/async. */
export interface LgmdmMasteringSlice {
  submitJob?(...args: unknown[]): unknown;
  submitSync?(...args: unknown[]): unknown;
  [key: string]: unknown;
}

/** Slice `reference` (features/mastering/reference-mastering + library picker). */
export interface LgmdmReferenceSlice {
  onRefFileSelected?: () => void;
  updateRefPreviewBtn?: () => void;
  updateButtonState?: () => void;
  stopRefPreview?: () => void;
  bandEQ?: { getGainsArray?: () => unknown[]; [key: string]: unknown };
  renderAdvicePanel?: (data: Record<string, unknown>, title: string, suffix?: string) => void;
  [key: string]: unknown;
}

/** Slice `previewController` (features/audio/preview-controller). */
export interface LgmdmPreviewControllerSlice {
  start?(...args: unknown[]): unknown;
  stop?(...args: unknown[]): unknown;
  teardown?(...args: unknown[]): unknown;
  request?(...args: unknown[]): unknown;
  isEnabled?(): boolean;
  isRunning?(): boolean;
  isReady?(): boolean;
  getAudio?(): HTMLAudioElement | null;
  setServerState?(...args: unknown[]): unknown;
  getDurationSec?(): number;
  getSourceId?(): unknown;
  getSourceMeta?(): unknown;
  [key: string]: unknown;
}

/** Slice `mixerUI`/`mixerUi` (features/audio/mixer-ui). */
export interface LgmdmMixerUISlice {
  activate?: () => void;
  deactivate?: () => void;
  [key: string]: unknown;
}

/** Slice `mixer` (features/audio/mixer-engine: estado + transporte mínimo). */
export interface LgmdmMixerSlice {
  state?: unknown;
  previewEngine?: unknown;
  functions?: {
    playPreview?(): unknown;
    stopPreview?(...args: unknown[]): unknown;
    togglePreview?(): unknown;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

/**
 * Namespace global completo. Todas las claves montadas están declaradas
 * con tipo concreto o de registro (`Record<string, unknown>`); no hay
 * índice de escape en la raíz.
 */
export interface LgmdmNamespace {
  state?: PublicState & Record<string, any>;
  api?: LgmdmApiSlice & Record<string, any>;
  ui?: LgmdmUiSlice;
  dom?: LgmdmDomSlice;
  utils?: LgmdmUtilsSlice;
  metrics?: LgmdmMetricsSlice;
  formatters?: Readonly<LgmdmFormattersSlice>;
  themeColors?: () => ThemePalette;
  proFeatures?: LgmdmProFeaturesSlice;
  proInsertRack?: LgmdmProInsertRackSlice;
  config?: { maxFileBytes?: number; maxFileMb?: number; previewDurationSec?: number };
  errors?: {
    handleClientError?: (e: unknown, msg: string, ctx: Record<string, unknown>) => void;
    safeToast?: (title: string, err: unknown) => void;
    [key: string]: unknown;
  };
  storage?: {
    get?: (key: unknown, fallback?: unknown) => string | unknown | null;
    set?: (key: unknown, value: string) => boolean;
    remove?: (key: unknown) => boolean;
    getJSON?: <T = unknown>(key: unknown, fallback?: T) => T;
    setJSON?: (key: unknown, value: unknown) => boolean;
  };
  undo?: {
    manager?: unknown;
    undoLastChange?: () => void;
    redoLastChange?: () => void;
    toggleHistoryPanel?: () => void;
    [key: string]: unknown;
  };
  ab?: {
    // El player A/B real alterna 'master' | 'original' (visualizer-helpers).
    setMode?: (mode: 'master' | 'original') => void;
    getGainNode?: () => GainNode | null;
    isPlaying?: () => boolean;
    teardown?: () => void;
    stop?: () => void;
    toggle?: () => void;
    [key: string]: unknown;
  };
  visualizers?: {
    renderFFT?: (series: FftSeriesInput[]) => void;
    renderAnalysisSingle?: (a: Record<string, unknown>) => void;
    renderAnalysisComparison?: (before: Record<string, unknown>, after: Record<string, unknown>) => void;
    renderPerceptualStandalone?: (a: Record<string, unknown>) => void;
    setupABPlayer?: (blob: Blob) => Promise<void>;
    stopAB?: () => void;
    setPreviewStatus?: (msg: string) => void;
    [key: string]: unknown;
  };
  ai?: LgmdmAiSlice;
  analysis?: LgmdmAnalysisSlice;
  console?: LgmdmMasterConsoleSlice | undefined;
  masterConsole?: LgmdmMasterConsoleSlice | undefined;
  mixerEngine?: typeof import('../features/audio/mixer-engine').mixerEngine;
  mixer?: LgmdmMixerSlice;
  mixerUI?: LgmdmMixerUISlice;
  mixerUi?: LgmdmMixerUISlice;
  mixerUiModel?: {
    defaultStemParams?: () => unknown;
    detectStemType?: (filename: string) => string;
    stemEmoji?: (type: string) => string;
    [key: string]: unknown;
  };
  mixerState?: { stems: Record<string, unknown>; [key: string]: unknown };
  createMixerLibraryService?(...args: unknown[]): unknown;
  params?: LgmdmParamsSlice;
  mastering?: LgmdmMasteringSlice;
  reference?: LgmdmReferenceSlice;
  workspace?: { getCurrent?: () => string | undefined; setWorkspace?: (ws: string) => void; [key: string]: unknown };
  previewController?: LgmdmPreviewControllerSlice;
  eqWaveform?: { showLoudnessMeter?: (v: number | null | undefined) => void; [key: string]: unknown };
  premium?: { open?: () => void; [key: string]: unknown };
  playback?: { toggle?: () => unknown; stopAll?: () => void; [key: string]: unknown };
  shortcuts?: { show?: () => void; [key: string]: unknown };
  audio?: { getContext?: () => AudioContext | null; [key: string]: unknown };
  meters?: Record<string, unknown>;
  spectrum?: { clear?: () => void; [key: string]: unknown };
  visualSuite?: {
    updateMetrics?(...args: unknown[]): void;
    applyChassisTheme?(...args: unknown[]): void;
    [key: string]: unknown;
  };
  library?: Record<string, unknown>;
  tabs?: Record<string, unknown>;
  sliders?: Record<string, unknown>;
  pro?: Record<string, unknown>;
  /** Slice `presets` (features/presets/*: save + voice-mode). */
  presets?: {
    voiceMode?: {
      load: () => Promise<{ source: 'backend' | 'defaults'; params: Record<string, unknown> }>;
      apply: () => Promise<number>;
      isActive: () => boolean;
      bind: () => void;
    };
    [key: string]: unknown;
  };
  visualizerRender?: { drawWaterfallFrame?(...args: unknown[]): unknown; [key: string]: unknown };
  chainFamilyTabs?: Record<string, unknown>;
  sliderIdToParam?: Record<string, string>;
  // Flags de montaje único: persisten en el namespace entre HMR/reloads.
  fileHandlingBound?: boolean;
  flexLayoutBound?: boolean;
  workspaceTabsBound?: boolean;
  tabsHandlerBound?: boolean;
  referenceMasteringBound?: boolean;
  undoBound?: boolean;
  shortcutsBound?: boolean;
  analysisViewBound?: boolean;
  proInsertRackBound?: boolean;
  referencePickerBound?: boolean;
  slidersBound?: boolean;
  themeSwitcherBound?: boolean;
  soundBound?: boolean;
  midiBound?: boolean;
  visualSuiteBound?: boolean;
}

/**
 * Serie que acepta `renderFFT` (visualizer-helpers). Los campos son
 * `unknown` a propósito: los datos vienen de JSON del backend y el
 * renderer los coerciona/valida antes de dibujar. Compatible con el
 * `FftSeries` más estricto de analysis/view (contravarianza).
 */
export interface FftSeriesInput {
  label?: unknown;
  color?: unknown;
  data?: unknown;
}

/** Devuelve `window.LGMDM`, creándolo si falta (nunca pierde el bridge). */
export function lgmdm(): LgmdmNamespace {
  const w = window as Window & { LGMDM?: LgmdmNamespace };
  if (!w.LGMDM) w.LGMDM = {};
  return w.LGMDM;
}

/** Alias corto usado por la mayoría de los módulos (`lg().state…`). */
export const lg = lgmdm;
