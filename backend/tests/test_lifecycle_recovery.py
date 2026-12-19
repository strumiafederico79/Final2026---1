"""Tests de la auditoría de lifecycle (F1-F12): cancel/delete/podado de
jobs, cap de logs, sweep de órfanos en uploads/ y recovery de arranque.

Los tests de JobService corren con stdlib puro (igual que
test_job_service.py); los de app/sweep requieren la fixture `client`
(session) que importa+recarga app con el env de tests ya fijado.
"""
import os
import time

import pytest

from job_service import JobService, TERMINAL_JOB_STATUSES, _LOGS_CAP
from job_store import JobStore


@pytest.fixture
def svc(tmp_path):
    return JobService(storage_dir=str(tmp_path))


# ── F2: cancel ──────────────────────────────────────────────────────────────

def test_cancel_job_marks_canceled(svc):
    svc.create_job("j1")
    job = svc.cancel_job("j1")
    assert job["status"] == "canceled"
    assert svc.is_canceled("j1")
    assert "j1" not in svc._queue


def test_cancel_job_idempotent(svc):
    svc.create_job("j1")
    svc.cancel_job("j1")
    # segundo cancel: no-op, sigue canceled, sin duplicar logs
    logs_after_first = svc.get_job("j1")["logs"]
    job = svc.cancel_job("j1")
    assert job["status"] == "canceled"
    assert len(job["logs"]) == len(logs_after_first)


def test_cancel_terminal_is_noop(svc):
    svc.create_job("j1")
    svc.update_job("j1", status="done", finished_at=time.time())
    job = svc.cancel_job("j1")
    assert job["status"] == "done"  # terminal no se toca


def _create_terminal(svc, job_id, *, status="done", age_sec=8 * 86400):
    """create_job + update_job: create_job→enqueue_job fuerza status='queued'
    al crear, así el estado terminal se setea después."""
    ts = time.time() - age_sec
    svc.create_job(job_id)
    svc.update_job(job_id, status=status, finished_at=ts)
    return ts


def test_cancel_missing_raises_keyerror(svc):
    with pytest.raises(KeyError):
        svc.cancel_job("no-existe")


# ── F3: podado + cap de logs ────────────────────────────────────────────────

def test_prune_removes_terminal_older_than_ttl(svc):
    _create_terminal(svc, "viejo", age_sec=8 * 86400)
    _create_terminal(svc, "fresco", age_sec=0)
    removed = svc.prune_jobs(terminal_ttl_sec=7 * 86400)
    assert removed == 1
    assert not svc.exists("viejo")
    assert svc.exists("fresco")


def test_prune_respects_max_total_and_keeps_active(svc):
    for i in range(10):
        # j0 más viejo (finished_at 10 s atrás), j9 más reciente
        _create_terminal(svc, f"j{i}", age_sec=(10 - i) * 1.0)
    svc.create_job("activo")  # queda "queued" (no terminal): nunca se poda
    removed = svc.prune_jobs(max_total=5, terminal_ttl_sec=365 * 86400)
    # 11 jobs, tope 5 → se borran los 6 terminales más viejos (j0..j5)
    assert removed == 6
    assert svc.exists("activo")            # el activo NUNCA se poda
    assert svc.exists("j9") and svc.exists("j6")
    assert not svc.exists("j0") and not svc.exists("j5")
    assert len(svc.get_all()) == 5


def test_prune_persists_to_disk(tmp_path):
    svc = JobService(storage_dir=str(tmp_path))
    _create_terminal(svc, "viejo", age_sec=8 * 86400)
    svc.prune_jobs(terminal_ttl_sec=7 * 86400)
    on_disk = JobStore(storage_dir=str(tmp_path))
    assert "viejo" not in on_disk


def test_append_log_is_capped(svc):
    svc.create_job("j1")
    for i in range(600):
        svc.append_log("j1", f"linea {i}")
    job = svc.get_job("j1")
    assert len(job["logs"]) == _LOGS_CAP
    # se conservan las más recientes
    assert job["logs"][-1]["message"] == "linea 599"
    assert job["logs"][0]["message"] == f"linea {600 - _LOGS_CAP}"


def test_terminal_statuses_covers_runner_values():
    # los runners usan "done", "failed", "error" (stems), "canceled"
    for status in ("done", "failed", "error", "canceled", "archived"):
        assert status in TERMINAL_JOB_STATUSES


# ── F12: enqueue sin deepcopy sigue ordenando ───────────────────────────────

def test_enqueue_orders_by_priority_and_created(svc):
    svc.create_job("a", {"priority": 5, "created_at": time.time()})
    svc.create_job("b", {"priority": 9, "created_at": time.time()})
    # prioridad alta primero
    assert svc._queue[0] == "b"
    svc.create_job("c", {"priority": 5, "created_at": time.time() - 100})
    # mismo priority → el más viejo primero
    assert svc._queue[1] == "c"


# ── F5: sweep de órfanos en uploads/ ────────────────────────────────────────

def test_sweep_upload_orphans_by_prefix_and_ttl(client, tmp_path):
    import app as app_module

    upload_dir = app_module.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    orphan = os.path.join(upload_dir, "pitch_out_" + "a" * 32 + ".wav")
    job_input = os.path.join(upload_dir, "b" * 32 + "_cancion.wav")
    keep = os.path.join(upload_dir, "cancion_sin_prefijo.wav")
    fresh = os.path.join(upload_dir, "mix_" + "c" * 32 + "_drums.wav")
    for p in (orphan, job_input, keep, fresh):
        with open(p, "wb") as fh:
            fh.write(b"RIFFxxxxWAVE" + b"\0" * 16)
    # envejecer solo los "orphan"/"job_input" (fresh queda con mtime reciente)
    old = time.time() - (app_module.UPLOAD_ORPHAN_TTL + 10)
    os.utime(orphan, (old, old))
    os.utime(job_input, (old, old))

    removed = app_module.sweep_upload_orphans()
    assert removed == 2
    assert not os.path.exists(orphan)
    assert not os.path.exists(job_input)
    assert os.path.exists(keep)     # sin prefijo: nunca se toca
    assert os.path.exists(fresh)    # con prefijo pero dentro del TTL
    for p in (keep, fresh):
        os.remove(p)


def test_sweep_upload_orphans_explicit_ttl(client, tmp_path):
    import app as app_module

    upload_dir = app_module.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    p = os.path.join(upload_dir, "stream_" + "d" * 32)
    with open(p, "wb") as fh:
        fh.write(b"data")
    # ttl=0 barra TODO lo matching (incluye resto de tests previos): >= 1.
    removed = app_module.sweep_upload_orphans(ttl_sec=0)
    assert removed >= 1
    assert not os.path.exists(p)


# ── F1+F4: recovery de arranque ─────────────────────────────────────────────

def test_startup_recovery_marks_stale_jobs_and_cleans_inputs(client):
    import app as app_module

    job_id = "f" * 31 + "1"
    app_module.jobs.create_job(job_id, {"status": "processing", "filename": "x.wav"})
    os.makedirs(app_module.UPLOAD_DIR, exist_ok=True)
    input_path = os.path.join(app_module.UPLOAD_DIR, f"{job_id}_x.wav")
    with open(input_path, "wb") as fh:
        fh.write(b"RIFF")

    app_module._run_startup_recovery()

    job = app_module.jobs.get_job(job_id)
    assert job["status"] == "failed"
    assert "reinició" in job["error"]
    assert not os.path.exists(input_path)
    # idempotente: seguda pasada no hace nada (el job ya está failed)
    app_module._run_startup_recovery()
    assert app_module.jobs.get_job(job_id)["status"] == "failed"


def test_startup_recovery_sweeps_pitch_orphans(client, tmp_path):
    """Los pitch_out_*.wav órfanos (los 26 reales de la auditoría) quedan
    barridos por la recovery al arrancar: prefijo + TTL."""
    import app as app_module

    upload_dir = app_module.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    orphan = os.path.join(upload_dir, "pitch_out_" + "e" * 32 + ".wav")
    with open(orphan, "wb") as fh:
        fh.write(b"RIFF")
    old = time.time() - (app_module.UPLOAD_ORPHAN_TTL + 10)
    os.utime(orphan, (old, old))

    app_module._run_startup_recovery()
    assert not os.path.exists(orphan)


# ── F2: tope de concurrencia de jobs ────────────────────────────────────────

def test_job_concurrency_limit_is_respected(client):
    """Con LGMDM_MAX_CONCURRENT_JOBS=limit, N submits solo arrancan `limit`
    jobs en paralelo; los excedentes esperan su slot (y al final todos
    terminan)."""
    import threading as _threading

    import app as app_module

    limit = app_module.JOB_CONCURRENCY_LIMIT
    assert limit >= 1
    barrier = _threading.Event()
    started = []
    start_lock = _threading.Lock()

    def _job_with_count():
        with start_lock:
            started.append(1)
        barrier.wait(timeout=3)

    wrapped = app_module._wrap_job_runner(_job_with_count)
    threads = [_threading.Thread(target=wrapped) for _ in range(limit + 2)]
    for t in threads:
        t.start()
    time.sleep(0.5)
    # solo `limit` jobs pudieron arrancar; los demás esperan el slot
    assert len(started) == limit
    barrier.set()
    for t in threads:
        t.join(timeout=5)
    # los threads "waiting-slot" (daemon) consumen su slot al liberarse
    time.sleep(0.5)
    assert len(started) == limit + 2
