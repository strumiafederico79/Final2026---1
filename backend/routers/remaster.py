"""Router del remaster probe (roadmap #15): análisis de masters viejos.

POST /remaster/probe: multipart file → {probe, proposal}.
Patrón de upload idéntico a routers/analysis.py (validate_audio_file +
read_and_validate + tmp en UPLOAD_DIR + run_in_threadpool para el análisis
DSP bloqueante, FIX A3) y auth por current_user_dependency como los demás.
La interpretación es la propuesta heurística de remaster_probe.py (sin
Gemini); la IA puede sumarse después leyendo el mismo probe.
"""
from __future__ import annotations

import os
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

try:
    from ..remaster_probe import analyze_mastered_file, build_remaster_proposal
except ImportError:  # pragma: no cover - ejecucion directa uvicorn app:app
    from remaster_probe import analyze_mastered_file, build_remaster_proposal


def create_remaster_router(*, upload_dir: str, read_and_validate, validate_audio_file,
                           logger=None, current_user_dependency) -> APIRouter:
    router = APIRouter(tags=["Remaster"])

    @router.post("/remaster/probe")
    async def probe_mastered_file(
        file: UploadFile = File(...),
        current_user: dict = Depends(current_user_dependency),
    ):
        if logger:
            logger.info("🔎 %s remaster probe: %s", current_user.get("email"), file.filename)
        validate_audio_file(file.filename)
        data = await read_and_validate(file)
        os.makedirs(upload_dir, exist_ok=True)
        tmp = os.path.join(upload_dir, f"remaster_{uuid.uuid4().hex}")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)

            def _process() -> dict:
                import soundfile as sf

                audio, sr = sf.read(tmp, always_2d=True)
                # sf devuelve (n_muestras, canales); analyze_mastered_file
                # normaliza a channels-first internamente, pero se transpone
                # acá para dejar el convenio explícito (igual que
                # /normalize-streaming-target).
                if audio.ndim == 2:
                    audio = audio.T
                probe = analyze_mastered_file(audio, sr)
                proposal = build_remaster_proposal(probe)
                return {"probe": probe, "proposal": proposal}

            return await run_in_threadpool(_process)
        except HTTPException:
            raise
        except Exception as exc:
            if logger:
                logger.error("❌ Error en remaster probe %s: %s", file.filename, exc, exc_info=True)
            raise HTTPException(500, "Error en remaster probe: operacion no completada") from exc
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    return router
