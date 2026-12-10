"""Cuenta los errores del sistema por día (spec docs/specs/2026-12-02-vigilancia-y-autoarreglo.md, caso 9).

Un handler de logging que, por cada registro ERROR o peor, suma 1 en Redis a
su "firma": logger + archivo:línea + tipo de excepción. El chequeo diario
(health_check.py) lee las firmas del día anterior y manda las 3 más
frecuentes. **Nunca guarda el texto del mensaje**: puede traer teléfonos,
nombres o lo que escribió un cliente.

Si Redis no responde, el error se pierde del conteo y nada más: el handler
nunca puede tumbar a quien está registrando el error.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

KEY = "health:errors:{}"  # por fecha UTC (YYYY-MM-DD), hash firma → veces
KEEP_DAYS = 8
PAUSE_AFTER_FAILURE_S = 60  # Redis caído: no frenar cada log esperándolo


def day_key(day: datetime | None = None) -> str:
    return KEY.format((day or datetime.now(timezone.utc)).strftime("%Y-%m-%d"))


def signature(record: logging.LogRecord) -> str:
    exc = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else ""
    where = f"{os.path.basename(record.pathname or '?')}:{record.lineno}"
    return " ".join(p for p in (record.name, where, exc) if p)


class ErrorCounter(logging.Handler):
    def __init__(self, redis_url: str):
        super().__init__(level=logging.ERROR)
        self._redis_url = redis_url
        self._client = None
        self._busy = False
        self._paused_until = 0.0

    def _redis(self):
        if self._client is None:
            import redis

            # Tope corto: un log no puede quedarse esperando a Redis.
            self._client = redis.Redis.from_url(self._redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
        return self._client

    def emit(self, record: logging.LogRecord) -> None:
        if self._busy or time.monotonic() < self._paused_until:
            return  # un error de Redis registrado mientras contamos, o Redis caído
        self._busy = True
        try:
            key = day_key()
            pipe = self._redis().pipeline()
            pipe.hincrby(key, signature(record), 1)
            pipe.expire(key, KEEP_DAYS * 24 * 3600)
            pipe.execute()
        except Exception:
            self._paused_until = time.monotonic() + PAUSE_AFTER_FAILURE_S
            # debug: por debajo de ERROR, no vuelve a entrar aquí.
            logging.getLogger(__name__).debug("[ERROR-COUNTER] Redis no respondió", exc_info=True)
        finally:
            self._busy = False


def install(redis_url: str) -> None:
    """Pone el contador en el logger raíz una sola vez por proceso (web y worker)."""
    if not redis_url:
        return
    # "uvicorn" no pasa sus registros al raíz (propagate=False) y ahí sale el
    # "Exception in ASGI application" de un 500: se cuenta en los dos.
    handler = None
    for name in ("", "uvicorn"):
        lg = logging.getLogger(name)
        if not any(isinstance(h, ErrorCounter) for h in lg.handlers):
            handler = handler or ErrorCounter(redis_url)
            lg.addHandler(handler)


async def counts(redis, days: int = 1, now: datetime | None = None) -> dict[str, int]:
    """Firmas → veces de los últimos `days` días completos (sin contar hoy)."""
    now = now or datetime.now(timezone.utc)
    total: dict[str, int] = {}
    for back in range(1, days + 1):
        raw = await redis.hgetall(day_key(now - timedelta(days=back)))
        for sig, n in (raw or {}).items():
            sig = sig.decode() if isinstance(sig, bytes) else sig
            total[sig] = total.get(sig, 0) + int(n)
    return total
