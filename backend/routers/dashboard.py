from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool


def create_dashboard_router(*, jobs, get_system_stats, logger, get_current_user, verify_ws_token, extract_ws_token, ws_subprotocol) -> APIRouter:
    router = APIRouter()

    # BUGFIX (seguridad): este endpoint devuelve stats internas del server
    # (jobs, memoria, cola) y antes no pedía login. Depends(get_current_user)
    # alcanza acá porque el GET normal sí puede mandar el header Authorization.
    @router.get("/dashboard", tags=["Dashboard"])
    def dashboard(current_user: dict = Depends(get_current_user)):
        # PERF (auditoría real-time 2026-12, hallazgo 8): proyección ligera —
        # get_all() deepcopy-eara el historial completo (curvas GR incluidas)
        # para contar status. Este handler ya corre en threadpool (def sync).
        return get_system_stats(jobs.get_all_lite())

    @router.websocket("/ws/dashboard")
    async def ws_dashboard(websocket: WebSocket):
        # Auth via Sec-WebSocket-Protocol subprotocol ("lgmdm-ws-ticket.<token>")
        # — el browser no puede mandar Authorization en el handshake de WS,
        # pero sí puede negociar subprotocols. extract_ws_token() también
        # acepta ?token= como fallback de compatibilidad. El server hace eco
        # del subprotocol "lgmdm-ws-ticket" para completar la negociación.
        # verify_ws_token la inyecta app.py (misma lógica que usa auth.py)
        # para no importar auth.py directo desde routers/ (ver patrón del
        # resto de los routers, que reciben todo por parámetro).
        token = extract_ws_token(websocket)
        if not verify_ws_token(token):
            await websocket.close(code=4001)
            return

        await websocket.accept(subprotocol=ws_subprotocol)
        try:
            while True:
                # WS8: poll de heartbeat entre emisiones — sin esto un ping
                # del cliente quedaba sin respuesta hasta el disconnect.
                try:
                    _msg = await asyncio.wait_for(websocket.receive(), timeout=0.05)
                except asyncio.TimeoutError:
                    _msg = None
                if _msg is not None:
                    if _msg.get("type") == "websocket.disconnect":
                        break
                    _text = _msg.get("text") or ""
                    try:
                        _ctrl = json.loads(_text)
                    except Exception:
                        _ctrl = {}
                    if isinstance(_ctrl, dict) and _ctrl.get("event") == "ping":
                        await websocket.send_json({"event": "pong"})
                # PERF (auditoría real-time 2026-12, hallazgo 8): el tick
                # corría en el event loop y jobs.get_all() deepcopy-eara TODOS
                # los jobs (result completo, curvas GR incluidas) cada segundo
                # — el costo crecía sin tope con el historial. Ahora:
                # get_all_lite() (solo lo que get_system_stats consume) en
                # threadpool, igual que el resto de los routers.
                await websocket.send_json(
                    await run_in_threadpool(get_system_stats, jobs.get_all_lite())
                )
                await asyncio.sleep(1.0)
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.warning(f"ws_dashboard error: {exc}")

    return router
