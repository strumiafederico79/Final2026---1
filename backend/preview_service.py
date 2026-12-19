from __future__ import annotations

import os

# Configure native numerical runtimes before importing numpy/librosa. This is
# required because preview renders run in isolated multiprocessing children.
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("VECLIB_MAXIMUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

import hashlib
import json
import logging
import threading
import multiprocessing as mp
import re
import shutil
import signal
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import librosa
import numpy as np
import soundfile as sf

# NOTA (auditoría real-time 2026-12, hallazgo 1): antes este bloque seteaba
# NUMBA_DISABLE_JIT=1/LGMDM_DISABLE_NUMBA=1 en cada child del preview, con el
# resultado de que los kernels numba (envolventes/GR/limiter/dither) caían al
# fallback per-sample de Python puro a 4x oversampling — ~10-100x más lento
# (el propio mastering.py:301-304 los declara "inutilizables" sin numba).
# La justificación original ("segfault por extensión numba incompatible") no
# correspondía: el segfault -11 histórico era el `import torch` a nivel de
# módulo, que ya se reemplazó por lazy-import (ver mastering.py:311-322).
# Verificado el 2026-12-19: child spawn + 3 renders consecutivos con numba
# habilitado → estables (test-numba-spawn.py). Si un deployment específico
# volviera a crashear, se deshabilita con LGMDM_DISABLE_NUMBA=1 en el env del
# PADRE (el child lo hereda y mastering.py lo lee para fijar HAS_NUMBA=False).


_log = logging.getLogger("lgmdm.preview_service")

SOURCE_ID_PATTERN = re.compile(r"^[a-f0-9]{16,128}$")


def _safe_version(module_name: str) -> str:
    """Versión del paquete SIN importarlo.

    PERF (auditoría real-time 2026-12, hallazgo 2): antes esto hacía
    ``__import__(module_name)`` — en el log de boot del child de preview
    significaba un import COMPLETO de torch (carga de .so, ~1-3 s y cientos
    de MB de RAM) por cada render, solo para imprimir la versión.
    ``find_spec`` + ``importlib.metadata`` solo leen metadatos: cero carga
    de código nativo. Si el nombre de import no coincide con el nombre de
    distribución (no es el caso de numpy/scipy/numba/torch), devuelve "?"."""
    try:
        import importlib.util

        if importlib.util.find_spec(module_name) is None:
            return "absent"
    except Exception as exc:  # noqa: BLE001
        return f"absent({type(exc).__name__})"
    try:
        from importlib import metadata

        return metadata.version(module_name)
    except Exception:  # noqa: BLE001
        return "?"


def _is_valid_source_id(source_id: str) -> bool:
    return bool(SOURCE_ID_PATTERN.fullmatch(source_id or ""))


def _crop_preview(audio: np.ndarray, sr: int, preview_seconds: float) -> np.ndarray:
    max_samples = min(int(preview_seconds * sr), audio.shape[1])
    if max_samples <= 0:
        return audio
    start = min(int(15 * sr), max(0, audio.shape[1] - max_samples))
    cropped = audio[:, start:start + max_samples].copy()
    fade_in_len = min(int(0.005 * sr), max_samples // 4)
    fade_out_len = min(int(0.010 * sr), max_samples // 4)
    if fade_in_len > 0:
        t = np.linspace(0.0, 1.0, fade_in_len, dtype=cropped.dtype)
        cropped[:, :fade_in_len] *= t
    if fade_out_len > 0:
        t = np.linspace(1.0, 0.0, fade_out_len, dtype=cropped.dtype)
        cropped[:, -fade_out_len:] *= t
    return cropped


class PreviewSnapshotError(RuntimeError):
    pass


def _json_safe(value: Any) -> Any:
    """Convierte tipos numpy (float32/float64/int64/ndarray, etc.) a tipos
    nativos de Python antes de json.dumps. chain_meters ya viene mayormente
    redondeado con round(float(...), 2), pero esto es una red de seguridad
    barata por si algún sub-dict se cuela sin convertir."""
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, np.generic):
        return value.item()
    return value


# ─── Pool de workers persistentes para renders de preview ─────────────────────
# PERF (auditoría real-time 2026-12, hallazgo 3): antes CADA render spawneaba
# un proceso nuevo que re-importaba el stack completo (numpy/scipy/librosa/
# numba/soundfile + mastering) desde cero — 2-6 s de cold import por preview,
# además del JIT-cold de numba. El aislamiento por spawn se MANTIENE (un
# segfault de SciPy/numba/torch mata solo al worker, no al servidor; ver
# preview_service.py:212-230), pero el spawn se paga una vez por worker, no
# por render. Los workers son daemon y se recréan solos si mueren.

class _PoolWorker:
    __slots__ = ("proc", "task_q", "alive")

    def __init__(self) -> None:
        self.proc: Optional[mp.Process] = None
        self.task_q: Optional[mp.SimpleQueue] = None
        self.alive = False


def _pool_worker_main(task_q: "mp.SimpleQueue") -> None:
    """Loop de un worker de preview: recibe tasks por SU cola dedicada
    (solo este worker la lee → no hay ventana de pérdida de task) y
    devuelve el resultado por un Pipe efímero por task."""
    import faulthandler
    import logging
    import sys

    faulthandler.enable()
    logger = logging.getLogger("lgmdm.preview")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        try:
            handler = logging.FileHandler(
                os.environ.get("LGMDM_PREVIEW_LOG", "/tmp/lgmdm-preview.log"),
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(asctime)s [%(process)d] %(levelname)s %(message)s"))
            logger.addHandler(handler)
        except OSError:
            pass
    logger.info(
        "preview POOL worker boot pid=%d python=%s numpy=%s scipy=%s numba=%s torch=%s",
        os.getpid(),
        sys.version.split()[0],
        _safe_version("numpy"),
        _safe_version("scipy"),
        _safe_version("numba"),
        _safe_version("torch"),
    )

    # Los imports pesados se pagan UNA VEZ acá (el fix de fondo del
    # hallazgo 3), no por cada render.
    try:
        from backend import mastering as _mastering_mod
    except ImportError:  # pragma: no cover - ejecución directa desde backend/
        import mastering as _mastering_mod

    # Prewarm del JIT de numba (~1.2 s medidos): el primer llamado a cada
    # kernel lo compila; hacerlo acá en vez de en medio del primer render.
    try:
        if getattr(_mastering_mod, "HAS_NUMBA", False):
            _x = np.random.rand(1024).astype(np.float64)
            _mastering_mod._smooth_envelope_numba(_x, 0.5, 0.9)
            _mastering_mod._smooth_envelope_pdr_numba(_x, 0.5, 0.9, 0.8, 0.95)
            _mastering_mod._compute_gain_reduction_numba(_x * 30.0, -18.0, 4.0)
            _mastering_mod._limiter_gain_numba(_x, 0.999, 1.0)
            _mastering_mod._noise_shape_filter_numba(
                _x, np.array([1.0, 0.5, -0.25]), 16.0, np.random.rand(1024).astype(np.float64)
            )
    except Exception:  # pragma: no cover - prewarm nunca debe tumbar el worker
        pass

    while True:
        task = task_q.get()
        if task is None:  # poison pill (shutdown)
            return
        conn: Optional[mp.connection.Connection] = task.get("result_conn")
        try:
            PreviewRenderer._render_worker(
                task["source_path"], task["output_path"], task["meters_path"],
                task["params"], task["duration_sec"], task["progress_dict"],
                task["source_id"],
            )
            payload = {"ok": True}
        except BaseException as exc:  # noqa: BLE001 - se reporta vía pipe
            payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if conn is not None:
            try:
                conn.send(payload)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass


class _PreviewWorkerPool:
    """Pool de N workers `spawn` persistentes para renders de preview.

    Cada worker tiene su propia cola SimpleQueue (el parent elige un worker
    idle y le manda el task ahí — ningún otro worker puede robarlo) y el
    resultado de vuelta via Pipe efímero por task. Si un worker muere
    (segfault nativo, cancelación con kill) se marca dead y el siguiente
    acquire() respawnea uno; el servidor nunca queda sin workers.
    """

    def __init__(self, max_workers: int = 2) -> None:
        self._max_workers = max(1, int(max_workers))
        self._workers: list[_PoolWorker] = []
        self._idle: list[_PoolWorker] = []
        self._guard = threading.Lock()

    def _spawn(self) -> _PoolWorker:
        worker = _PoolWorker()
        worker.task_q = mp.SimpleQueue()
        worker.proc = mp.get_context("spawn").Process(
            target=_pool_worker_main,
            args=(worker.task_q,),
            daemon=True,
            name=f"lgmdm-preview-worker-{len(self._workers)}",
        )
        worker.proc.start()
        worker.alive = True
        self._workers.append(worker)
        self._idle.append(worker)
        return worker

    def _reap(self) -> None:
        """Marca dead y descarta (de la lista idle) workers que murieron."""
        for w in list(self._idle):
            if w.proc is None or not w.proc.is_alive():
                w.alive = False
                self._idle.remove(w)

    def _alive_count(self) -> int:
        return sum(1 for w in self._workers if w.proc is not None and w.proc.is_alive())

    def acquire(self) -> Optional[_PoolWorker]:
        """Devuelve un worker idle (respawn si hace falta) o None si todos
        los disponibles están ocupados."""
        with self._guard:
            self._reap()
            if self._idle:
                return self._idle.pop(0)
            if self._alive_count() < self._max_workers:
                return self._spawn()
            return None

    def release(self, worker: _PoolWorker) -> None:
        with self._guard:
            if worker.proc is not None and worker.proc.is_alive():
                worker.alive = True
                self._idle.append(worker)
            else:
                worker.alive = False

    def kill(self, worker: _PoolWorker) -> None:
        """Mata un worker (cancelación de render): el render muere con él."""
        with self._guard:
            if worker in self._idle:
                self._idle.remove(worker)
            worker.alive = False
        if worker.proc is not None and worker.proc.is_alive():
            worker.proc.terminate()
            worker.proc.join(timeout=5)
            if worker.proc.is_alive():
                worker.proc.kill()
                worker.proc.join(timeout=2)

    def shutdown(self) -> None:
        """Poison pill + kill de seguridad. Idempotente."""
        with self._guard:
            workers = list(self._workers)
            self._workers.clear()
            self._idle.clear()
        for w in workers:
            try:
                if w.task_q is not None:
                    w.task_q.put(None)
            except Exception:
                pass
            if w.proc is not None and w.proc.is_alive():
                w.proc.join(timeout=5)
                if w.proc.is_alive():
                    w.proc.kill()
                    w.proc.join(timeout=2)
            w.alive = False


class PreviewRenderer:
    """Owns immutable 25-second preview sources and cancellable renders."""

    def __init__(self, directory: str, duration_sec: int = 25, ttl_sec: int = 3600):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir = self.directory / "snapshots"
        self.renders_dir = self.directory / "renders"
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.renders_dir.mkdir(parents=True, exist_ok=True)
        self.duration_sec = duration_sec
        self.ttl_sec = ttl_sec
        # Progreso del render en curso, por source_id. Vive en un Manager
        # (proceso propio de multiprocessing) para que sea picklable y
        # compartible con el proceso hijo `spawn` que hace el render real
        # — un callback Python normal no se puede pasar a otro proceso.
        self._progress_manager = mp.Manager()
        self._progress = self._progress_manager.dict()
        # FIX M6: un lock por source_id para serializar renders concurrentes
        # del mismo snapshot (compartían clave de progreso y meters_path:
        # el último en escribir pisaba al otro en silencio).
        # FIX F7 (residuo documentado): NO se evictan — evictar un Lock que
        # otro thread acaba de obtener (aún sin acquire) crearía dos locks
        # distintos para el mismo source y rompería la serialización de M6.
        # El costo es ~100 bytes por snapshot único, acotado por la actividad
        # del usuario (no por polling).
        self._source_locks: dict[str, threading.Lock] = {}
        self._source_locks_guard = threading.Lock()
        # FIX F9: source_ids con render en curso. cleanup() (TTL horario) NO
        # debe borrar los snapshot .wav/.json/.meters de esos ids a mitad de
        # render — un render que arranca contra un snapshot viejo de >1 h
        # podía perder su fuente y fallar con error confuso.
        self._active_renders: set[str] = set()
        self._active_renders_guard = threading.Lock()
        # FIX F7: tope del dict de progreso del Manager (100 entradas). Sin
        # tope, crecía 1 entrada por snapshot único para siempre.
        self._progress_max_entries = 100
        # Pool de workers persistentes (lazy: se crea en el primer render,
        # no al arrancar el app).
        self._pool: Optional[_PreviewWorkerPool] = None
        self._pool_guard = threading.Lock()

    def _get_pool(self) -> _PreviewWorkerPool:
        with self._pool_guard:
            if self._pool is None:
                self._pool = _PreviewWorkerPool(max_workers=2)
            return self._pool

    def shutdown(self) -> None:
        """Apaga el pool de workers (idempotente). El lifespan del app puede
        llamarlo en el cierre; sin llamarlo, los workers (daemon) mueren con
        el proceso padre igual que los spawns anteriores."""
        pool = self._pool
        if pool is not None:
            pool.shutdown()

    def _lock_for_source(self, source_id: str) -> threading.Lock:
        with self._source_locks_guard:
            lock = self._source_locks.get(source_id)
            if lock is None:
                lock = threading.Lock()
                self._source_locks[source_id] = lock
            return lock

    def cleanup(self) -> None:
        cutoff = time.time() - self.ttl_sec
        # FIX F9: proteger los snapshot de renders en curso del barrido TTL
        # (los source_id son hex de 32 chars: el substring match es seguro).
        with self._active_renders_guard:
            protected = set(self._active_renders)
        for path in list(self.snapshots_dir.glob("*")) + list(self.renders_dir.glob("*")):
            try:
                if any(sid in path.name for sid in protected):
                    continue
                if path.stat().st_mtime < cutoff:
                    if path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        path.unlink(missing_ok=True)
            except OSError:
                continue

    def _source_paths(self, source_id: str) -> tuple[Path, Path]:
        return (
            self.snapshots_dir / f"{source_id}.wav",
            self.snapshots_dir / f"{source_id}.json",
        )

    def _meters_path(self, source_id: str) -> Path:
        return self.snapshots_dir / f"{source_id}.meters.json"

    def _full_source_path(self, source_id: str) -> Path:
        return self.snapshots_dir / f"{source_id}.full.wav"


    def create_snapshot(self, input_path: str, owner_id: str) -> dict[str, Any]:
        if not os.path.exists(input_path):
            raise PreviewSnapshotError("El archivo original no existe")

        source_id = uuid.uuid4().hex
        audio, sr = librosa.load(input_path, sr=None, mono=False)
        if audio.ndim == 1:
            audio = audio[np.newaxis, :]
        if audio.shape[1] == 0 or sr <= 0:
            raise PreviewSnapshotError("El archivo no contiene audio utilizable")

        # Validar que no haya NaN/Inf (causan SIGSEGV en scipy.fft)
        if not np.isfinite(audio).all():
            raise PreviewSnapshotError("El audio contiene valores NaN o Inf y no puede procesarse")

        # Guardar copia del archivo completo primero (para que /master pueda reusarlo
        # sin re-upload). Solo se guarda si el input_path existe y es accesible.
        try:
            full_path = self._full_source_path(source_id)
            shutil.copy2(input_path, full_path)
        except Exception as exc:
            # FIX M6: no es crítico (el master cae al flow de upload normal)
            # pero ya no es silencioso — queda en el log para diagnóstico.
            _log.warning("create_snapshot: no se pudo copiar el archivo completo a %s (%s); se usará el flujo de upload normal", full_path, exc)

        # Recortar el audio del snapshot a la duración configurada del preview (25s)
        # para que cada snapshot pese y dure exactamente 25s, evitando sobrecargar
        # memoria, disco y la cadena DSP durante los previews.
        audio_snap = _crop_preview(audio, sr, self.duration_sec)
        snap_duration = float(audio_snap.shape[1] / sr) if sr > 0 else float(self.duration_sec)

        source_path, meta_path = self._source_paths(source_id)
        tmp_audio = source_path.with_suffix(".tmp.wav")
        sf.write(tmp_audio, audio_snap.T, sr, subtype="PCM_16", format="WAV")
        os.replace(tmp_audio, source_path)

        digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
        duration = min(float(self.duration_sec), snap_duration)

        meta = {
            "source_id": source_id,
            "owner_id": owner_id,
            "duration_sec": duration,
            "sample_rate": int(sr),
            "channels": int(audio.shape[0]),
            "source_sha256": digest,
            "created_at": time.time(),
        }
        tmp_meta = meta_path.with_suffix(".tmp")
        tmp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_meta, meta_path)
        return meta

    def get_source(self, source_id: str, owner_id: str) -> tuple[str, dict[str, Any]]:
        if not _is_valid_source_id(source_id):
            raise PreviewSnapshotError("Identificador de snapshot inválido")
        source_path, meta_path = self._source_paths(source_id)
        if not source_path.exists() or not meta_path.exists():
            raise PreviewSnapshotError("Snapshot de Preview inexistente o expirado")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("owner_id") != owner_id:
            raise PreviewSnapshotError("El snapshot no pertenece al usuario actual")
        return str(source_path), meta

    @staticmethod
    def _render_worker(
        source_path: str,
        output_path: str,
        meters_path: str,
        params: dict[str, Any],
        duration_sec: int,
        progress_dict,
        source_id: str,
    ) -> None:
        """Render real-time del preview con la cadena DSP completa.

        El render corre dentro de un subproceso ``spawn`` para que cualquier
        segfault de las extensiones nativas (SciPy, Numba, Torch) quede
        contenido y el servidor principal siga respondiendo. Si el proceso
        muere por una señal, ``render_cancellable`` la decodifica y la
        expone como ``RuntimeError`` con el nombre real (``SIGSEGV``,
        ``SIGKILL``, etc.). No hay fallback: el preview siempre es render
        real, no copia del snapshot."""
        import faulthandler
        import logging
        import sys
        import traceback

        log_path = os.environ.get(
            "LGMDM_PREVIEW_LOG",
            "/tmp/lgmdm-preview.log",
        )
        logger = logging.getLogger("lgmdm.preview")
        logger.setLevel(logging.INFO)
        if not logger.handlers:
            try:
                handler = logging.FileHandler(log_path, encoding="utf-8")
                handler.setFormatter(
                    logging.Formatter(
                        "%(asctime)s [%(process)d] %(levelname)s %(message)s"
                    )
                )
                logger.addHandler(handler)
            except OSError:
                pass

        faulthandler.enable()
        logger.info(
            "render worker boot pid=%d python=%s numpy=%s scipy=%s numba=%s torch=%s",
            os.getpid(),
            sys.version.split()[0],
            _safe_version("numpy"),
            _safe_version("scipy"),
            _safe_version("numba"),
            _safe_version("torch"),
        )

        try:
            from backend.mastering import process_audio
        except ImportError:
            from mastering import process_audio

        # Validación rápida del snapshot. Si el WAV está corrupto o tiene
        # NaN/Inf, fallamos antes de entrar a la cadena DSP para que el
        # log muestre la causa real.
        audio_check, sr_check = sf.read(source_path, dtype="float32", always_2d=True)
        if not np.isfinite(audio_check).all():
            raise RuntimeError("Audio de snapshot contiene NaN/Inf")

        def _progress_cb(pct, stage):
            try:
                progress_dict[source_id] = {
                    "percent": int(pct),
                    "stage": str(stage),
                    "done": False,
                }
            except Exception:
                # El dict es un proxy de multiprocessing.Manager — si el
                # proceso padre ya lo cerró (render cancelado/servidor
                # bajando), escribir puede fallar. No debe tirar abajo el
                # render por esto, igual que _report() en mastering.py.
                pass

        clean = dict(params)
        clean.pop("progress_cb", None)
        clean["progress_cb"] = _progress_cb
        clean["input_path"] = source_path
        clean["preview_seconds"] = duration_sec
        clean["preview_start_sec"] = 0.0
        clean["output_format"] = "wav"
        clean["output_bit_depth"] = 16

        logger.info(
            "process_audio input=%s sr=%d shape=%s params=%d",
            source_path,
            sr_check,
            audio_check.shape,
            len(clean),
        )
        try:
            result = process_audio(**clean)
        except Exception as exc:
            logger.error("process_audio raised: %s", exc)
            logger.error("traceback:\n%s", traceback.format_exc())
            raise
        produced = result.get("output_path")
        if not produced or not os.path.exists(produced):
            raise RuntimeError("El motor de mastering no generó el Preview")
        if os.path.abspath(produced) != os.path.abspath(output_path):
            shutil.move(produced, output_path)
        else:
            os.replace(produced, output_path)

        chain_meters = result.get("chain_meters") or {}
        if not isinstance(chain_meters, dict):
            chain_meters = {"value": chain_meters}
        chain_meters.setdefault("preview_mode", "full-dsp")
        # Parte B: incluir métricas de analysis_after que NO están en
        # chain_meters (true_peak_db, mono_compatibility_db, spectrum) y
        # aplanar post_limiter al top-level para que el frontend pueda leer
        # peak/rms/lufs/stereo sin navegar. process_audio ya calcula
        # analysis_after; solo lo estamos exponiendo en el meters file.
        analysis_after = result.get("analysis_after") or {}
        if analysis_after:
            for key in ("true_peak_db", "mono_compatibility_db", "spectrum"):
                if key in analysis_after and key not in chain_meters:
                    chain_meters[key] = analysis_after[key]
        post = chain_meters.get("post_limiter")
        if isinstance(post, dict):
            for key in ("peak_db", "rms_db", "lufs", "stereo_correlation"):
                if key in post and key not in chain_meters:
                    chain_meters[key] = post[key]
        tmp_meters = f"{meters_path}.{os.getpid()}.tmp"
        with open(tmp_meters, "w", encoding="utf-8") as handle:
            json.dump(_json_safe(chain_meters), handle, ensure_ascii=False)
        os.replace(tmp_meters, meters_path)
        try:
            progress_dict[source_id] = {"percent": 100, "stage": "Completado", "done": True}
        except Exception:
            pass
        logger.info("render worker done output=%s", output_path)

    def render_cancellable(
        self,
        source_path: str,
        params: dict[str, Any],
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> str:
        """FIX M6: serializa renders del mismo source_id con un lock por
        snapshot y limpia el progreso stale al iniciar. Antes, dos renders
        concurrentes del mismo snapshot compartían la clave de progreso en
        ``self._progress`` y el mismo ``meters_path``, pisándose sin aviso.
        El lock se adquiere por source_id: snapshots distintos siguen
        renderizando en paralelo."""
        source_id = Path(source_path).stem
        with self._lock_for_source(source_id):
            try:
                self._progress.pop(source_id, None)
            except Exception:
                pass
            return self._render_cancellable_inner(source_path, params, cancel_check)

    def _render_cancellable_inner(
        self,
        source_path: str,
        params: dict[str, Any],
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> str:
        """Corre el render en un worker `spawn` del pool persistente para
        que un segfault del stack nativo afecte solo a ese worker, no a todo
        el servidor (el aislamiento original del spawn por render se
        mantiene; ver _PreviewWorkerPool). La cancelación mata al worker
        (el render muere con él) y el pool respawnea uno para el siguiente.

        PERF (auditoría real-time 2026-12, hallazgos 1+3): antes cada render
        spawneaba un proceso efímero que re-importaba todo el stack (2-6 s)
        y corría con Numba deshabilitado (fallbacks Python puros, 10-100x
        más lento). Ahora el worker es persistente (imports una vez) y con
        numba habilitado."""
        source_id = Path(source_path).stem
        output_path = str(self.renders_dir / f"render-{uuid.uuid4().hex}.wav")
        meters_path = str(self._meters_path(source_id))
        pool = self._get_pool()

        # FIX F9: registrar el render en curso ANTES de esperar un worker,
        # para que el TTL cleanup no le baje el snapshot a mitad de cola.
        with self._active_renders_guard:
            self._active_renders.add(source_id)
        worker: Optional[_PoolWorker] = None
        released = False
        parent_conn: Optional[mp.connection.Connection] = None
        deadline = time.time() + 120.0  # tope de espera por un worker libre
        worker = pool.acquire()
        while worker is None:
            if cancel_check is not None and cancel_check():
                raise InterruptedError("Render de Preview cancelado")
            if time.time() > deadline:
                raise RuntimeError("Render de Preview: sin workers disponibles (timeout)")
            time.sleep(0.20)
            worker = pool.acquire()
        assert worker is not None

        parent_conn, child_conn = mp.Pipe(duplex=False)
        task = {
            "source_path": source_path,
            "output_path": output_path,
            "meters_path": meters_path,
            "params": params,
            "duration_sec": self.duration_sec,
            "progress_dict": self._progress,
            "source_id": source_id,
            "result_conn": child_conn,
        }
        try:
            worker.task_q.put(task)
            while True:
                if parent_conn.poll(0.20):
                    payload = parent_conn.recv()
                    parent_conn.close()
                    parent_conn = None
                    pool.release(worker)
                    released = True
                    if not payload.get("ok"):
                        raise RuntimeError(
                            f"Render de Preview falló: {payload.get('error', 'error desconocido')}"
                        )
                    break
                if worker.proc is None or not worker.proc.is_alive():
                    # El worker murió sin enviar resultado (segfault nativo o
                    # kill externo): se decodifica la señal igual que el spawn
                    # original, y el pool respawnea un worker para el
                    # siguiente render.
                    exitcode = worker.proc.exitcode if worker.proc is not None else None
                    pool.kill(worker)
                    if exitcode is not None and exitcode < 0:
                        try:
                            signal_name = signal.Signals(-exitcode).name
                        except ValueError:
                            signal_name = f"SIG{-exitcode}"
                        raise RuntimeError(
                            f"Render de Preview terminó por señal {signal_name} "
                            f"(exitcode {exitcode})"
                        )
                    raise RuntimeError(
                        f"Render de Preview: el worker murió sin resultado (exitcode {exitcode})"
                    )
                if cancel_check is not None and cancel_check():
                    pool.kill(worker)
                    parent_conn.close()
                    parent_conn = None
                    self._set_progress_terminal(source_id, "Cancelado")
                    if os.path.exists(output_path):
                        os.remove(output_path)
                    raise InterruptedError("Render de Preview cancelado")
            if not os.path.exists(output_path):
                raise RuntimeError("Render de Preview finalizar sin archivo de salida")
            # FIX F7: render completo → la respuesta (WAV) va en este mismo
            # request; liberar la entrada del dict del Manager (antes
            # quedaba para siempre: 1 entrada por snapshot único).
            try:
                self._progress.pop(source_id, None)
            except Exception:
                pass
            return output_path
        except InterruptedError:
            # El kill del worker ya se hizo en el branch de cancelación;
            # esto cubre el cancel en la espera de un worker libre.
            self._set_progress_terminal(source_id, "Cancelado")
            if os.path.exists(output_path):
                os.remove(output_path)
            raise
        except BaseException:
            # FIX F7: estado terminal con LRU cap (el FE puede polllear
            # /preview/progress tras el 500/499 y ver el estado real).
            self._set_progress_terminal(source_id, "Error")
            if not released and worker is not None:
                pool.kill(worker)
            if parent_conn is not None:
                try:
                    parent_conn.close()
                except Exception:
                    pass
            if os.path.exists(output_path):
                os.remove(output_path)
            raise
        finally:
            # FIX F9: el render ya no está en curso — el TTL puede volver a
            # barrer su snapshot.
            with self._active_renders_guard:
                self._active_renders.discard(source_id)

    def get_meters(self, source_id: str) -> dict[str, Any]:
        if not _is_valid_source_id(source_id):
            raise PreviewSnapshotError("Identificador de snapshot inválido")
        path = self._meters_path(source_id)
        if not path.exists():
            raise PreviewSnapshotError("Todavía no hay telemetría de GR para este snapshot")
        return json.loads(path.read_text(encoding="utf-8"))

    def _set_progress_terminal(self, source_id: str, stage: str) -> None:
        """FIX F7: escribe un estado terminal de progreso (Cancelado/Error)
        con marca de tiempo y aplica el tope LRU del dict del Manager."""
        entry = {"percent": 0, "stage": stage, "done": True, "ts": time.time()}
        try:
            self._progress[source_id] = entry
            self._enforce_progress_cap()
        except Exception:
            # El dict es un proxy de mp.Manager: si el Manager ya murió no
            # debe tirar abajo el teardown del render.
            pass

    def _enforce_progress_cap(self) -> None:
        """FIX F7: si el dict del Manager superó el tope, expulsa las
        entradas terminales más viejas (por `ts`). Solo se toca terminales:
        una entrada en curso es la que un cliente está pollleando."""
        try:
            if len(self._progress) <= self._progress_max_entries:
                return
            entries = list(self._progress.items())
            terminal = [
                (jid, entry) for jid, entry in entries
                if isinstance(entry, dict) and entry.get("done")
            ]
            terminal.sort(key=lambda kv: float((kv[1] or {}).get("ts") or 0))
            excess = len(self._progress) - self._progress_max_entries
            for jid, _entry in terminal[:excess]:
                self._progress.pop(jid, None)
        except Exception:
            pass

    def get_progress(self, source_id: str) -> dict[str, Any]:
        """Estado más reciente reportado por el proceso de render para este
        source_id. Devuelve un estado neutro si todavía no arrancó a
        reportar (por ejemplo, justo al lanzar el proceso hijo) o si ya
        no hay nada corriendo para ese id."""
        if not _is_valid_source_id(source_id):
            raise PreviewSnapshotError("Identificador de snapshot inválido")
        # FIX F7: el poll de /preview/progress es el path más usado; aprovechar
        # la lectura (ya es 1 round-trip IPC) para aplicar el tope LRU.
        self._enforce_progress_cap()
        entry = self._progress.get(source_id)
        if not entry:
            return {"percent": 0, "stage": "Iniciando render...", "done": False}
        return dict(entry)

    @staticmethod
    def remove_render(path: Optional[str]) -> None:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
