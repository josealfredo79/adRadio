"""Señal de vida del worker y de beat (spec docs/specs/2026-12-02-vigilancia-y-autoarreglo.md).

Beat programa `worker_heartbeat` cada 5 min y el worker lo ejecuta: si la
señal tiene más de STALE_AFTER, uno de los dos se paró y campañas,
recordatorios y seguimientos dejan de salir sin que nadie lo note.
/health/ready lo reporta como "worker" y el monitoreo (uptime.yml) avisa.

El worker también la deja al arrancar (celery_app, worker_ready): tras un
despliegue no se reporta caído mientras espera su primer turno.
"""
import time

KEY = "health:worker_heartbeat"
STALE_AFTER = 15 * 60


def record_sync(redis_url: str) -> None:
    """Desde el worker (síncrono): una conexión propia, sin el pool async
    compartido, que quedaría atado al event loop de otra tarea."""
    import redis

    client = redis.Redis.from_url(redis_url)
    try:
        client.set(KEY, str(int(time.time())))
    finally:
        client.close()


async def is_stale(redis, now: float | None = None) -> bool:
    """True si no hay señal o es vieja. Sin señal = el worker nunca arrancó."""
    raw = await redis.get(KEY)
    if raw is None:
        return True
    try:
        last = float(raw.decode() if isinstance(raw, bytes) else raw)
    except ValueError:
        return True
    return (now or time.time()) - last > STALE_AFTER
