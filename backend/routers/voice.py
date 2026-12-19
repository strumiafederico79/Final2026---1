"""Router del modo "voz hablada" (roadmap #14).

Endpoint GET /voice/preset: expone el preset del modo voz (VOICE_OVER_PARAMS)
para que el front muestre los valores del modo y los use como base editable.
Es lectura pura de un dict en memoria: no toca disco ni DSP, así que no
necesita threadpool (a diferencia de /analysis, que sí procesa audio).

El preset vive en voice_profile.py (única fuente de verdad); el merge con
los overrides del usuario ocurre en routers/mastering.py (_apply_voice_mode),
no acá — este router solo lo publica.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

try:
    from ..voice_profile import VOICE_OVER_META, VOICE_OVER_PARAMS
except ImportError:  # pragma: no cover - ejecucion directa uvicorn app:app
    from voice_profile import VOICE_OVER_META, VOICE_OVER_PARAMS


def create_voice_router(*, logger=None, current_user_dependency) -> APIRouter:
    router = APIRouter(tags=["Voz"])

    @router.get("/voice/preset")
    async def get_voice_preset(current_user: dict = Depends(current_user_dependency)):
        if logger:
            logger.info("🎤 %s consulta preset de voz hablada", current_user.get("email"))
        return {
            "preset": dict(VOICE_OVER_PARAMS),
            "meta": dict(VOICE_OVER_META),
        }

    return router
