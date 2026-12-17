// core/job-poller.ts — Polling canónico de jobs (`GET {apiBase}/job/{id}`).
//
// audit 2026-12: consolida el esqueleto que estaba copiado en 4 pollers
// (pollStemsJob + startPolling en workspace/mastering-actions.ts,
// startReferencePolling en mastering/reference-mastering.ts y el poll
// inline del botón de stems en pro/premium-suite.ts). Semántica:
//  - Single-flight: el próximo setTimeout se agenda SOLO después de
//    resolver el request anterior → nunca hay dos polls en vuelo
//    (corrección histórica de la era setInterval(async), no romper).
//  - Backoff exponencial ante fallos consecutivos
//    (base * 2^fallos, cap maxMs), reset al primer éxito.
//  - Deadline global: vencido, onTimeout y stop.
//  - >= maxFailures fallos consecutivos (red/backend caído, response
//    no-OK, JSON inválido): onGiveUp y stop.
//  - El bridge API se lee con lgmdm() en CADA tick (robusto ante
//    montaje tardío); si no existe, lanza al path de fallos.
//
// Nota: `api.client.get` (core/api.ts) lanza ApiError en responses no-OK,
// así que un HTTP no-200 cae en el mismo path de fallos que una red caída.

import { lgmdm } from './lgmdm';

export interface JobStatus {
  status: string;
  progress?: number;
  stage?: string;
  error?: string;
  [key: string]: unknown;
}

export interface JobPollerOptions {
  jobId: string;
  /**
   * Estado no-terminal (queued / processing / unknown) → sigue polleando.
   * El call site decide la UI (p.ej. solo actualiza el status para
   * queued/processing y deja unknown en silencio, como antes).
   */
  onProgress?: (job: JobStatus) => void;
  /** Estado `done` → stop. */
  onDone: (job: JobStatus) => void;
  /** Estado `error` / `failed` → stop. */
  onFailed?: (job: JobStatus) => void;
  /** Deadline global vencido → stop. */
  onTimeout?: () => void;
  /** >= maxFailures fallos consecutivos → stop. */
  onGiveUp?: () => void;
  /** Etiqueta para console.debug. */
  label?: string;
  baseMs?: number;
  maxMs?: number;
  requestTimeoutMs?: number;
  deadlineMs?: number;
  maxFailures?: number;
  /**
   * Cada schedule() la llama con el id del setTimeout pendiente; el
   * primer stop() la llama una sola vez con null (para cleanup de
   * teardown que registra timers por afuera, p.ej. `_proIntervals` de
   * premium-suite).
   */
  onTimer?: (id: number | null) => void;
}

// Defaults = las constantes JOB_POLL_* / REF_JOB_POLL_* históricas (los 4
// pollers usaban los mismos valores).
const DEFAULT_BASE_MS = 1500;
const DEFAULT_MAX_MS = 15000;
const DEFAULT_REQUEST_TIMEOUT_MS = 5000;
const DEFAULT_DEADLINE_MS = 10 * 60 * 1000;
const DEFAULT_MAX_FAILURES = 5;

/**
 * Crea el poller de un job y devuelve `stop()`.
 *
 * `stop()` es idempotente: invalida el tick en vuelo (tras su await no
 * publica estado ni re-agenda — el guard `stopped` reemplaza al `seq`
 * de módulo de antes), limpia el timer pendiente y llama `onTimer(null)`.
 */
export function createJobPoller(opts: JobPollerOptions): () => void {
  const baseMs = opts.baseMs ?? DEFAULT_BASE_MS;
  const maxMs = opts.maxMs ?? DEFAULT_MAX_MS;
  const requestTimeoutMs = opts.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
  const deadlineMs = opts.deadlineMs ?? DEFAULT_DEADLINE_MS;
  const maxFailures = opts.maxFailures ?? DEFAULT_MAX_FAILURES;
  const label = opts.label || 'job';

  let stopped = false;
  let failures = 0;
  let timer: number | null = null;
  const startedAt = Date.now();

  function stop(): void {
    if (stopped) return;
    stopped = true;
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    opts.onTimer?.(null);
  }

  function schedule(): void {
    if (stopped) return;
    const delay = failures === 0 ? baseMs : Math.min(baseMs * (2 ** failures), maxMs);
    timer = window.setTimeout(() => { timer = null; void tick(); }, delay);
    opts.onTimer?.(timer);
  }

  async function tick(): Promise<void> {
    if (stopped) return;
    if (Date.now() - startedAt >= deadlineMs) {
      stop();
      opts.onTimeout?.();
      return;
    }
    try {
      // audit 2026-12: el bridge se lee en cada tick (robusto ante
      // montaje tardío); si falta, lanza al path de fallos.
      const api = lgmdm().api;
      if (!api?.client || !api.apiBase) throw new Error(`[job-poller:${label}] api bridge no inicializada`);
      const res = await api.client.get(`${api.apiBase()}/job/${opts.jobId}`, { timeoutMs: requestTimeoutMs, maxRetries: 0 });
      if (stopped) return;
      // Reset del backoff al primer éxito (tras la respuesta HTTP,
      // igual que los pollers originales).
      failures = 0;
      const data = await res.json() as JobStatus;
      // Guard extra (ausente en los originales, que solo checaban tras
      // el get): un stop durante el parse de JSON no debe publicar estado.
      if (stopped) return;
      if (data.status === 'done') {
        stop();
        opts.onDone(data);
      } else if (data.status === 'error' || data.status === 'failed') {
        stop();
        opts.onFailed?.(data);
      } else {
        // queued / processing / unknown → sigue; la UI la decide onProgress.
        opts.onProgress?.(data);
        schedule();
      }
    } catch (e) {
      if (stopped) return;
      console.debug(`[job-poller:${label}] poll error:`, e);
      failures += 1;
      if (failures >= maxFailures) {
        stop();
        opts.onGiveUp?.();
      } else {
        schedule();
      }
    }
  }

  schedule();
  return stop;
}
