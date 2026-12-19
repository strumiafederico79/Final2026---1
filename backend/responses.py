"""Fix F8 (auditoría lifecycle): FileResponse con teardown garantizado.

El patrón anterior era `FileResponse(path, background=BackgroundTask(remove))`
(servir el archivo y borrarlo "al final"). Problema: Starlette solo ejecuta
la BackgroundTask si `stream_response` termina; cuando el cliente se
desconecta a media descarga, uvicorn CANCELA la task de la respuesta y la
BackgroundTask NUNCA corre → el archivo queda huérfano (hasta el TTL
horario, si es que existe).

`SelfCleaningFileResponse` resuelve el teardown con try/finally alrededor
del `__call__` completo: el `finally` corre en TODOS los caminos
(exito, error, y disconnect/cancel — la CancelledError inyectada por
uvicorn propaga a través del finally). El borrado es `missing_ok` vía
OSError: idempotente.
"""
from __future__ import annotations

import os

from starlette.responses import FileResponse


class SelfCleaningFileResponse(FileResponse):
    """FileResponse que SIEMPRE borra su archivo al terminar de streamear.

    Uso: `SelfCleaningFileResponse(tmp_path, media_type=..., filename=...)`
    en cualquier endpoint que sirva un archivo temporal generado por la
    request (/preview, /dsp/*, pitch-correct download)."""

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                os.remove(self.path)
            except (OSError, TypeError):
                pass
