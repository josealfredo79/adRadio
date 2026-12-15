"""
Celery application configuration.
"""
from celery import Celery
from celery.schedules import crontab
from celery.signals import after_setup_logger, worker_ready

# Force model loading so SQLAlchemy mappers resolve all relationships (e.g. User → KnowledgeBase)
import app.models  # noqa: F401
from app.config import settings
from app.core.log_redaction import redact_http_client_logs

redact_http_client_logs()

celery_app = Celery(
    "iaradio",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # prevent duplicate processing
    # Tareas con espera (promo de noche, mensajes espaciados por hora): por
    # defecto Redis las reentrega cada hora y cada copia volvía a salir. A
    # cambio, una tarea a medias tras una caída dura tarda hasta 2 días en volver.
    broker_transport_options={"visibility_timeout": 48 * 3600},
    task_soft_time_limit=300,    # 5 min soft limit
    task_time_limit=600,         # 10 min hard limit
    worker_max_tasks_per_child=1000,  # prevent memory leak
    task_routes={
        "app.workers.tasks.send_whatsapp_message": {"queue": "whatsapp"},
        "app.workers.tasks.process_knowledge_base_file": {"queue": "processing"},
        "app.workers.tasks.import_contacts_csv": {"queue": "processing"},
        "app.workers.tasks.schedule_campaign": {"queue": "campaigns"},
        "app.workers.tasks.generate_parrilla_task": {"queue": "campaigns"},
        "app.workers.tasks.run_lab_task": {"queue": "processing"},
        # Celery Beat periodic tasks. The worker only consumes
        # whatsapp/campaigns/processing (see Dockerfile.worker / railway.json /
        # start.sh) — it does NOT consume the default "celery" queue, so every
        # beat task MUST be routed to one of those three or it is published and
        # never executed. Route them all to "campaigns" (bulk/scheduled
        # outbound) to keep them off the latency-sensitive "whatsapp" queue
        # that serves real-time bot replies.
        "app.workers.tasks.check_scheduled_campaigns": {"queue": "campaigns"},
        "app.workers.tasks.cleanup_expired_data": {"queue": "campaigns"},
        "app.workers.tasks.extend_active_trials_task": {"queue": "campaigns"},
        "app.workers.tasks.replenish_annual_message_quota": {"queue": "campaigns"},
        "app.workers.tasks.send_appointment_reminders": {"queue": "campaigns"},
        "app.workers.tasks.send_closer_reminders_task": {"queue": "campaigns"},
        "app.workers.tasks.process_automation_enrollments": {"queue": "campaigns"},
        "app.workers.tasks.send_trial_expiry_reminders": {"queue": "campaigns"},
        "app.workers.tasks.poll_meta_quality_ratings": {"queue": "campaigns"},
        "app.workers.tasks.send_owner_morning_digests": {"queue": "campaigns"},
        "app.workers.tasks.send_followups": {"queue": "campaigns"},
        "app.workers.tasks.worker_heartbeat": {"queue": "campaigns"},
        "app.workers.tasks.send_whatsapp_guide_notices": {"queue": "campaigns"},
        "app.workers.tasks.daily_health_check": {"queue": "campaigns"},
        "app.workers.tasks.send_iaradio_promos": {"queue": "campaigns"},
    },
)

# Celery Beat schedule
celery_app.conf.beat_schedule = {
    "send-iaradio-promos": {
        "task": "app.workers.tasks.send_iaradio_promos",
        "schedule": 3600.0,  # cada hora: sigue la promoción activa (tope diario, 10 am a 7 pm)
    },
    "worker-heartbeat": {
        "task": "app.workers.tasks.worker_heartbeat",
        "schedule": 300.0,  # every 5 min — /health/ready avisa si pasa de 15 (heartbeat.py)
    },
    "check-scheduled-campaigns": {
        "task": "app.workers.tasks.check_scheduled_campaigns",
        "schedule": 300.0,  # every 5 minutes — sufficient for campaign scheduling
    },
    "cleanup-expired-tokens": {
        "task": "app.workers.tasks.cleanup_expired_data",
        "schedule": 3600.0,  # every hour
    },
    "extend-active-trials": {
        "task": "app.workers.tasks.extend_active_trials_task",
        "schedule": 3600.0,  # every hour — decide +5 días o pausa al vencer la prueba
    },
    "replenish-annual-message-quota": {
        "task": "app.workers.tasks.replenish_annual_message_quota",
        "schedule": 3600.0,  # every hour — messages_refill_at is date-precision, hourly is plenty
    },
    "send-appointment-reminders": {
        "task": "app.workers.tasks.send_appointment_reminders",
        "schedule": 300.0,  # every 5 minutes
    },
    "send-closer-reminders": {
        "task": "app.workers.tasks.send_closer_reminders_task",
        "schedule": 300.0,  # every 5 minutes — offers are short-lived (hours)
    },
    "process-automation-enrollments": {
        "task": "app.workers.tasks.process_automation_enrollments",
        "schedule": 60.0,  # every minute — drip messages precision
    },
    "send-trial-expiry-reminders": {
        "task": "app.workers.tasks.send_trial_expiry_reminders",
        "schedule": 43200.0,  # every 12 hours — enough for daily reminders
    },
    "send-followups": {
        "task": "app.workers.tasks.send_followups",
        "schedule": 900.0,  # every 15 min — un seguimiento ~20 h después (followup_service.py)
    },
    "send-owner-morning-digests": {
        "task": "app.workers.tasks.send_owner_morning_digests",
        # 8:00 am en México (UTC-6 todo el año desde 2022); beat corre en UTC.
        "schedule": crontab(minute=0, hour=14),
    },
    "daily-health-check": {
        "task": "app.workers.tasks.daily_health_check",
        # 8:00 am en México: IA, Voyage, Meta y errores (health_check.py).
        "schedule": crontab(minute=0, hour=14),
    },
    "send-whatsapp-guide-notices": {
        "task": "app.workers.tasks.send_whatsapp_guide_notices",
        # 9:00 am en México: "ya puedes conectar" y "abre tu WhatsApp Business".
        "schedule": crontab(minute=0, hour=15),
    },
    "poll-meta-quality-ratings": {
        "task": "app.workers.tasks.poll_meta_quality_ratings",
        "schedule": 1800.0,  # every 30 minutes — catches YELLOW before Meta fully flags the number
    },
}


@after_setup_logger.connect
def _count_errors(**_):
    """Celery reemplaza los handlers del logger raíz al arrancar: el contador
    de errores (chequeo diario, error_counter.py) se pone después."""
    from app.core.error_counter import install

    install(settings.REDIS_URL)


@worker_ready.connect
def _heartbeat_on_start(**_):
    """Al arrancar el worker (tras un despliegue) deja la señal de vida, para
    que /health/ready no lo dé por caído mientras espera su primer turno."""
    from app.services.heartbeat import record_sync

    try:
        record_sync(settings.REDIS_URL)
    except Exception:  # sin Redis el worker tampoco sirve; no tumbar el arranque
        import logging

        logging.getLogger(__name__).warning("[HEARTBEAT] could not record on start", exc_info=True)
