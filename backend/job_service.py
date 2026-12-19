from __future__ import annotations

import copy
import functools
import json
import logging
import os
import tempfile
import threading
import time
from typing import Any, Optional

try:
    from .job_store import JobStore
except ImportError:  # pragma: no cover - fallback for direct script execution
    from job_store import JobStore

_log = logging.getLogger("lgmdm.job_service")

# FIX F3: estados terminales de un job (ya no mutan salvo delete/podado).
TERMINAL_JOB_STATUSES = frozenset({"done", "failed", "error", "canceled", "archived"})

# FIX F3: tope de entries por `logs` de cada job — append_log sin tope
# crecía el jobs.json sin bound (1,4 MB y subiendo).
_LOGS_CAP = 500

# FIX F3: parámetros del podado de jobs.json (conservar últimos N jobs en
# total + TTL sobre terminales). Configurables por env.
try:
    _JOBS_KEEP_MAX = int(os.getenv("JOBS_KEEP_MAX", "200"))
except ValueError:
    _JOBS_KEEP_MAX = 200
try:
    _JOBS_TERMINAL_TTL_SEC = float(os.getenv("JOBS_TERMINAL_TTL_DAYS", "7")) * 86400
except ValueError:
    _JOBS_TERMINAL_TTL_SEC = 7 * 86400


def _locked(fn):
    """FIX M4: serializa métodos públicos con el RLock propio del servicio.

    RLock (reentrante) porque varios métodos se llaman entre sí
    (create_job -> enqueue_job -> get_job, add_export -> add_version).
    El JobStore ya tenía su lock para el dict de jobs, pero _queue y
    _projects vivían sin ninguna sincronización."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper


class JobService:
    """Servicio de jobs con workflow profesional para mastering y exports."""

    VALID_STAGES = {
        "queued",
        "analyzing",
        "preparing_assets",
        "rendering",
        "generating_preview",
        "preview_ready",
        "failed",
        "archived",
        "canceled",
    }

    # FIX F2/F3: estados terminales (mismos que el constante de módulo;
    # se expone también como class attr para acceso por instancia).
    TERMINAL_JOB_STATUSES = TERMINAL_JOB_STATUSES

    def __init__(self, storage_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self._store = JobStore(storage_dir=storage_dir)
        self._queue = []
        self._projects: dict[str, dict] = {}
        # FIX M4: los proyectos también persisten a disco (antes solo en
        # memoria — se perdían al reiniciar mientras los jobs sí sobrevivían).
        resolved_dir = storage_dir or os.getenv("JOB_STORE_DIR") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "data", "jobs"
        )
        os.makedirs(resolved_dir, exist_ok=True)
        self._projects_path = os.path.join(resolved_dir, "projects.json")
        self._load_projects()

    def _load_projects(self) -> None:
        if not os.path.exists(self._projects_path):
            return
        try:
            with open(self._projects_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            _log.error("JobService: projects.json corrupto en %s (%s) — abortando", self._projects_path, exc)
            raise RuntimeError(f"projects.json corrupto en {self._projects_path}: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"projects.json inválido en {self._projects_path}: se esperaba un objeto JSON")
        self._projects = data

    def _persist_projects(self) -> None:
        """Escritura atómica (tmp + replace). Caller debe tener self._lock."""
        fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(self._projects_path), prefix=".projects_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._projects, handle, ensure_ascii=False, indent=2, default=str)
            os.replace(tmp_path, self._projects_path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            _log.exception("JobService: error persistiendo projects.json")
            raise

    @_locked
    def create_project(self, project_id: str, payload: Optional[dict] = None) -> dict:
        project = copy.deepcopy(dict(payload or {}))
        project.setdefault("project_id", str(project_id))
        project.setdefault("status", "active")
        project.setdefault("created_at", time.time())
        project.setdefault("updated_at", project["created_at"])
        project.setdefault("versions", [])
        self._projects[str(project_id)] = project
        self._persist_projects()
        return self.get_project(str(project_id))

    @_locked
    def get_project(self, project_id: str) -> dict:
        # KeyError deliberado si falta: routers/projects.py lo captura -> 404.
        # FIX M4: copia PROFUNDA (antes dict() shallow: las versiones anidadas
        # devueltas eran referencias vivas al estado interno).
        try:
            project = self._projects[str(project_id)]
        except KeyError:
            raise KeyError(f"Proyecto no encontrado: {project_id}") from None
        return copy.deepcopy(project)

    @_locked
    def list_projects(self) -> dict:
        return copy.deepcopy(self._projects)

    @_locked
    def _ensure_project_version(self, project_id: str, version_name: str) -> dict:
        project = self._projects.setdefault(str(project_id), {"project_id": str(project_id), "versions": []})
        project.setdefault("status", "active")
        project.setdefault("created_at", time.time())
        project.setdefault("updated_at", project["created_at"])
        project.setdefault("versions", [])
        for version in project["versions"]:
            if version.get("version_name") == str(version_name):
                return version
        version = {
            "version_name": str(version_name),
            "created_at": time.time(),
            "exports": [],
        }
        project["versions"].append(version)
        project["updated_at"] = time.time()
        self._persist_projects()
        return version

    @_locked
    def enqueue_job(self, job_id: str, *, priority: int = 5, metadata: Optional[dict] = None) -> dict:
        job = self._store.setdefault(job_id, {})
        job["priority"] = int(priority)
        job["status"] = "queued"
        job["stage"] = "queued"
        if metadata:
            job.setdefault("queue_metadata", {}).update(metadata)
        # BUGFIX: evitar llamar get_job() dos veces por cada job en la llave
        # Cachear los datos necesarios para sorting
        # FIX M4: podar ids stale (jobs borrados vía delete() u otro camino)
        # ANTES de ordenar — get_job sobre un id stale era KeyError.
        self._queue = [jid for jid in dict.fromkeys([*self._queue, job_id]) if jid in self._store]
        def _sort_key(jid):
            # FIX F12: leer priority/created_at DIRECTO del store en vez de
            # get_job() (deepcopy de cada job por cada job en la cola, en
            # cada enqueue). Todo corre bajo self._lock (RLock), igual que
            # antes — la diferencia es solo el deepcopy eliminado.
            j = self._store.get(jid)
            if not isinstance(j, dict):
                return (0, 0)
            return (-(j.get("priority", 0) or 0), j.get("created_at", 0) or 0)
        self._queue = sorted(self._queue, key=_sort_key)
        return self.get_job(job_id)

    @_locked
    def create_job(self, job_id: str, payload: Optional[dict] = None) -> dict:
        job = dict(payload or {})
        job.setdefault("status", "queued")
        job.setdefault("stage", "queued")
        job.setdefault("progress", 0)
        job.setdefault("created_at", time.time())
        job.setdefault("logs", [])
        self._store[job_id] = job
        priority = int(job.get("priority", 5))
        self.enqueue_job(job_id, priority=priority, metadata={"source": job.get("type", "mastering")})
        return self.get_job(job_id)

    @_locked
    def get_job(self, job_id: str) -> dict:
        # FIX M4: copia profunda (logs/versiones anidados ya no aliasan el store).
        return copy.deepcopy(dict(self._store[job_id]))

    @_locked
    def get_all(self) -> dict:
        return copy.deepcopy({job_id: dict(job) for job_id, job in self._store.items()})

    # PERF (auditoría real-time 2026-12, hallazgo 8): get_all() deepcopy-eara
    # TODOS los jobs (con result completo: análisis + chain_meters con curvas
    # GR) solo para que get_system_stats contara status y leyera started_at/
    # filename/params._input_duration_sec. Esta proyección ligera da justo lo
    # que esa función consume — sin las cargas — para el tick del
    # /ws/dashboard (1 s) y el GET /dashboard. Los endpoints que necesitan el
    # job completo (/jobs) siguen usando get_all().
    _LITE_JOB_KEYS = ("status", "stage", "progress", "filename", "started_at", "_avg_proc_ratio")

    @_locked
    def get_all_lite(self) -> dict:
        return {
            job_id: {
                **{k: job.get(k) for k in self._LITE_JOB_KEYS},
                "params": {"_input_duration_sec": (job.get("params") or {}).get("_input_duration_sec")},
            }
            for job_id, job in self._store.items()
        }

    @_locked
    def update_job(self, job_id: str, **updates: Any) -> dict:
        job = self._store.setdefault(job_id, {})
        job.update(updates)
        if "status" in updates and updates["status"] == "done":
            job.setdefault("finished_at", time.time())
        if "status" in updates and updates["status"] == "archived":
            self._queue = [jid for jid in self._queue if jid != job_id]
        return self.get_job(job_id)

    @_locked
    def set_stage(self, job_id: str, stage: str, *, progress: Optional[int] = None, status: Optional[str] = None, eta_seconds: Optional[float] = None) -> dict:
        if stage not in self.VALID_STAGES:
            raise ValueError(f"Estado de job inválido: {stage}")
        job = self._store.setdefault(job_id, {})
        job["stage"] = stage
        if status is not None:
            job["status"] = status
        if progress is not None:
            job["progress"] = int(progress)
        if eta_seconds is not None:
            job["eta_seconds"] = float(eta_seconds)
        if job.get("status") in {"queued", "processing", "done"} and stage in {"analyzing", "preparing_assets", "rendering", "generating_preview"}:
            job["status"] = "processing"
        return self.get_job(job_id)

    @_locked
    def append_log(self, job_id: str, message: str, *, stage: Optional[str] = None, level: str = "info", **extra: Any) -> dict:
        job = self._store.setdefault(job_id, {})
        job.setdefault("logs", [])
        entry = {
            "timestamp": time.time(),
            "message": str(message),
            "level": level,
            "stage": stage or job.get("stage", "queued"),
        }
        entry.update(extra)
        job["logs"].append(entry)
        job["last_log"] = entry
        # FIX F3: tope de entries por job (conservamos las más recientes).
        if len(job["logs"]) > _LOGS_CAP:
            del job["logs"][: len(job["logs"]) - _LOGS_CAP]
        return self.get_job(job_id)

    @_locked
    def snapshot_params(self, job_id: str, params: Optional[dict]) -> dict:
        job = self._store.setdefault(job_id, {})
        if params is None:
            params = {}
        job["preset_snapshot"] = dict(params)
        job["params_snapshot_at"] = time.time()
        job.setdefault("params", {})
        return self.get_job(job_id)

    @_locked
    def mark_preview_ready(self, job_id: str, preview_path: Optional[str] = None, *, preview_seconds: Optional[float] = None) -> dict:
        job = self._store.setdefault(job_id, {})
        job["status"] = "preview_ready"
        job["stage"] = "preview_ready"
        job["progress"] = 90
        if preview_path:
            job["preview_path"] = preview_path
        if preview_seconds is not None:
            job["preview_seconds"] = float(preview_seconds)
        return self.get_job(job_id)

    @_locked
    def mark_failed(self, job_id: str, error: str, *, stage: str = "failed", progress: int = 0) -> dict:
        job = self._store.setdefault(job_id, {})
        job["status"] = "failed"
        job["stage"] = stage
        job["progress"] = int(progress)
        job["error"] = str(error)
        job["failed_at"] = time.time()
        return self.get_job(job_id)

    @_locked
    def archive(self, job_id: str, *, reason: Optional[str] = None) -> dict:
        job = self._store.setdefault(job_id, {})
        job["status"] = "archived"
        job["stage"] = "archived"
        job["progress"] = 100
        job["archived_at"] = time.time()
        if reason:
            job["archive_reason"] = reason
        return self.get_job(job_id)

    @_locked
    def cancel_job(self, job_id: str) -> dict:
        """FIX F2: cancelación idempotente (no-op si el job ya está en
        estado terminal).

        Semántica: marca el job `canceled` YA (el FE deja de pollear
        "processing") y lo saca de la cola. NO detiene un thread DSP ya en
        curso — el motor no tiene cancelación cooperativa — pero los
        runners (job_runners.py) descartan el resultado de un job
        cancelado en vez de re-marcarlo `done`."""
        job = self._store.get(job_id)
        if not isinstance(job, dict):
            raise KeyError(f"Job no encontrado: {job_id}")
        if job.get("status") in self.TERMINAL_JOB_STATUSES:
            return self.get_job(job_id)  # idempotente
        job["status"] = "canceled"
        job["stage"] = "canceled"
        job["progress"] = 0
        job["canceled_at"] = time.time()
        self._queue = [jid for jid in self._queue if jid != job_id]
        self.append_log(job_id, "Job cancelado por el usuario.", stage="canceled", level="warning")
        return self.get_job(job_id)

    @_locked
    def is_canceled(self, job_id: str) -> bool:
        job = self._store.get(job_id)
        return bool(isinstance(job, dict) and job.get("status") == "canceled")

    @_locked
    def prune_jobs(self, *, max_total: Optional[int] = None, terminal_ttl_sec: Optional[float] = None) -> int:
        """FIX F3: podado de jobs.json (rompe el crecimiento sin bound).

        1) Borra jobs en estado terminal más viejos que `terminal_ttl_sec`
           (default 7 días, JOBS_TERMINAL_TTL_DAYS).
        2) Si el total sigue superando `max_total` (default 200,
           JOBS_KEEP_MAX), borra los terminales más viejos por created_at
           hasta llegar al tope (los no-terminales NUNCA se borran).
        Devuelve la cantidad de jobs borrados. Idempotente."""
        max_total = max_total if max_total is not None else _JOBS_KEEP_MAX
        ttl = terminal_ttl_sec if terminal_ttl_sec is not None else _JOBS_TERMINAL_TTL_SEC
        now = time.time()
        to_remove: set = set()
        for job_id, job in self._store.items():
            if not isinstance(job, dict) or job.get("status") not in self.TERMINAL_JOB_STATUSES:
                continue
            finished = (
                job.get("finished_at") or job.get("failed_at")
                or job.get("archived_at") or job.get("created_at") or 0
            )
            try:
                age = now - float(finished)
            except (TypeError, ValueError):
                age = 0.0
            if age > float(ttl):
                to_remove.add(job_id)
        remaining = [jid for jid in list(self._store.keys()) if jid not in to_remove]
        overflow = len(remaining) - int(max_total)
        if overflow > 0:
            terminal_remaining = [
                jid for jid in remaining
                if isinstance(self._store.get(jid), dict)
                and self._store[jid].get("status") in self.TERMINAL_JOB_STATUSES
            ]
            terminal_remaining.sort(key=lambda jid: float(self._store[jid].get("created_at") or 0))
            to_remove.update(terminal_remaining[:overflow])
        if to_remove:
            self._queue = [jid for jid in self._queue if jid not in to_remove]
            self._store.pop_many(list(to_remove))
        return len(to_remove)

    @_locked
    def add_version(self, entity_id: str, version_name: str, *, export_path: Optional[str] = None, format: Optional[str] = None, **extra: Any) -> dict:
        if entity_id in self._projects:
            project = self._projects.setdefault(str(entity_id), {"project_id": str(entity_id), "versions": []})
            version = self._ensure_project_version(str(entity_id), str(version_name))
            version.setdefault("exports", [])
            version["created_at"] = version.get("created_at", time.time())
            version["export_path"] = export_path
            version["format"] = format
            version.update(extra)
            project["updated_at"] = time.time()
            self._persist_projects()
            return copy.deepcopy(version)

        job = self._store.setdefault(entity_id, {})
        job.setdefault("versions", [])
        version = {
            "version_name": str(version_name),
            "created_at": time.time(),
            "export_path": export_path,
            "format": format,
        }
        version.update(extra)
        job["versions"].append(version)
        return self.get_job(entity_id)

    @_locked
    def add_export(self, entity_id: str, *args: Any, **kwargs: Any) -> dict:
        if entity_id in self._projects:
            if len(args) == 3:
                version_name, export_id, export_path = args
            elif len(args) == 2:
                version_name = kwargs.pop("version_name", None)
                export_id, export_path = args
            else:
                raise TypeError("add_export(project_id, version_name, export_id, export_path, ...) requiere 3 argumentos posicionales")

            project = self._projects.setdefault(str(entity_id), {"project_id": str(entity_id), "versions": []})
            version = self._ensure_project_version(str(entity_id), str(version_name or "default"))
            version.setdefault("exports", [])
            export = {
                "export_id": str(export_id),
                "path": str(export_path),
                "format": kwargs.get("format"),
                "created_at": time.time(),
                "version_name": version_name,
            }
            export.update(kwargs)
            version["exports"].append(export)
            version["updated_at"] = time.time()
            project["updated_at"] = time.time()
            self._persist_projects()
            return copy.deepcopy(version)

        version_name = kwargs.pop("version_name", None)
        if len(args) == 2:
            export_id, export_path = args
        elif len(args) == 1:
            export_id = args[0]
            export_path = kwargs.pop("export_path")
        else:
            raise TypeError("add_export(job_id, export_id, export_path, ...) requiere 2 argumentos posicionales")

        job = self._store.setdefault(entity_id, {})
        job.setdefault("exports", [])
        export = {
            "export_id": str(export_id),
            "path": str(export_path),
            "format": kwargs.get("format"),
            "created_at": time.time(),
            "version_name": version_name,
        }
        export.update(kwargs)
        job["exports"].append(export)
        if version_name:
            version_extra = dict(kwargs)
            version_extra.pop("format", None)
            self.add_version(entity_id, version_name, export_path=export_path, format=kwargs.get("format"), **version_extra)
        return self.get_job(entity_id)

    @_locked
    def set_preview(self, job_id: str, preview_path: str, *, duration_seconds: Optional[float] = None, format: str = "wav") -> dict:
        job = self._store.setdefault(job_id, {})
        job["preview_path"] = preview_path
        job["preview_format"] = format
        if duration_seconds is not None:
            job["preview_seconds"] = float(duration_seconds)
        return self.mark_preview_ready(job_id, preview_path, preview_seconds=duration_seconds)

    @_locked
    def exists(self, job_id: str) -> bool:
        return job_id in self._store

    @_locked
    def delete(self, job_id: str) -> None:
        # FIX M4: además de borrar del store, quitar el id de la cola (antes
        # quedaba stale y enqueue_job/get_queue explotaban con KeyError).
        self._store.pop(job_id, None)
        self._queue = [jid for jid in self._queue if jid != job_id]
