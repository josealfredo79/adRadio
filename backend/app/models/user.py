import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        String(20), nullable=False, default="advertiser"
    )
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    email_verification_token: Mapped[str | None] = mapped_column(String(64))

    # Business info
    business_name: Mapped[str | None] = mapped_column(String(255))
    business_category: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(100))
    # URL slug for the AdRadio-hosted public landing page (/sitio/{slug}) —
    # optional, null until the advertiser claims one.
    slug: Mapped[str | None] = mapped_column(String(60), unique=True)
    # Short welcome line shown on that landing page, written via the
    # landing-page setup wizard — separate from widget_greeting (chat opener).
    landing_tagline: Mapped[str | None] = mapped_column(String(140))
    # Weekly schedule for self-service appointment booking, e.g.
    # {"mon": ["09:00","18:00"], ..., "sun": null}. Null/missing day = closed.
    # Falls back to availability_service.DEFAULT_BUSINESS_HOURS when unset.
    business_hours: Mapped[dict | None] = mapped_column(JSONB)
    country: Mapped[str] = mapped_column(String(10), default="MX", server_default="MX")
    logo_url: Mapped[str | None] = mapped_column(Text)
    # Foto de portada opcional del header de la landing pública — distinta del
    # logo (logo_url), que sigue siendo el ícono redondo.
    hero_image_url: Mapped[str | None] = mapped_column(Text)
    # Fotos del carrusel de la portada (URLs en orden, máx. 8) y el texto de
    # "Sobre nosotros". Sin fotos, la página usa fotos de stock de su giro.
    site_photos: Mapped[list | None] = mapped_column(JSONB)
    site_about: Mapped[str | None] = mapped_column(String(600))
    phone: Mapped[str | None] = mapped_column(String(20))
    # Número personal del dueño del negocio para notificaciones (pedido nuevo,
    # cita agendada, etc.) — independiente del número de WhatsApp Business
    # conectado vía Meta (ver meta_display_phone_number más abajo).
    whatsapp_number: Mapped[str | None] = mapped_column(String(20))

    # WhatsApp Cloud API de Meta — conexión directa
    meta_waba_id: Mapped[str | None] = mapped_column(String(50))
    meta_phone_number_id: Mapped[str | None] = mapped_column(String(50))
    meta_display_phone_number: Mapped[str | None] = mapped_column(String(20))
    meta_verified_name: Mapped[str | None] = mapped_column(String(255))
    meta_token_cipher: Mapped[str | None] = mapped_column(Text)
    meta_token_iv: Mapped[str | None] = mapped_column(String(64))
    meta_token_tag: Mapped[str | None] = mapped_column(String(64))
    # 'not_connected' | 'pending_setup' | 'connected' | 'reconnect_required'
    # 'pending_setup': credenciales guardadas pero el número aún no está
    # verificado/registrado en Cloud API (flujo manual self-service).
    meta_connection_status: Mapped[str] = mapped_column(String(20), default="not_connected", server_default="not_connected")

    # Onboarding manual self-service: la Meta App PROPIA del anunciante. El
    # servidor la usa para configurar el webhook de esa app vía Graph API
    # (POST /{app_id}/subscriptions con app access token {app_id}|{app_secret})
    # y para validar la firma X-Hub-Signature-256 de los eventos que llegan
    # de ESA app — distinta de la app central de IaRadio (META_APP_SECRET).
    meta_app_id: Mapped[str | None] = mapped_column(String(50))
    meta_app_secret_cipher: Mapped[str | None] = mapped_column(Text)
    meta_app_secret_iv: Mapped[str | None] = mapped_column(String(64))
    meta_app_secret_tag: Mapped[str | None] = mapped_column(String(64))
    meta_webhook_configured: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Sub-flujo de verificación del número por OTP (Fase B):
    # 'not_started' | 'code_sent' | 'verified' | 'registered' | 'failed'
    meta_verification_status: Mapped[str] = mapped_column(String(20), default="not_started", server_default="not_started")
    # PIN de 2FA de Cloud API generado por IaRadio (cifrado, para re-registrar).
    meta_pin_cipher: Mapped[str | None] = mapped_column(Text)
    meta_pin_iv: Mapped[str | None] = mapped_column(String(64))
    meta_pin_tag: Mapped[str | None] = mapped_column(String(64))
    # Cuándo se conectó el número de WhatsApp actual (meta_phone_number_id).
    # Solo se reinicia si cambia el número — reconectar el mismo número (ej.
    # refrescar el token) no reinicia la rampa de warm-up (ver Capa 11 en
    # meta_quality_service.py).
    meta_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Número de la app WhatsApp Business del negocio, compartido con la Cloud
    # API (coexistencia): el dueño lo sigue usando en su celular.
    meta_coexistence: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Conectar WhatsApp guiado (spec 2026-12-08): cuándo empezó a usar WhatsApp
    # Business (aviso a los 7 días) y la última vez que el dueño mandó algo desde
    # su app (aviso a los 10 días sin nada; Meta desconecta a los ~14).
    wa_app_since: Mapped[date | None] = mapped_column(Date)
    wa_app_owner_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Nombre de cualquier plantilla ya aprobada por Meta, usada para reabrir
    # una ventana de 24h cerrada — pese al nombre del campo, NO necesita ser
    # categoría Utility específicamente (Marketing/Utility ambas sirven para
    # esto; Meta reclasifica el contenido a su criterio de todos modos).
    # 'not_configured' | 'pending_review' | 'approved' | 'rejected'
    meta_utility_template_status: Mapped[str] = mapped_column(String(20), default="not_configured", server_default="not_configured")
    meta_utility_template_name: Mapped[str | None] = mapped_column(String(255))
    meta_appointment_template_name: Mapped[str | None] = mapped_column(String(255))
    # Plantilla de invitación con botones (Si/No) para ofrecer una cuña de
    # radio a un contacto con ventana cerrada — ver Capa 16 en campaign_ops.py.
    # A diferencia de meta_utility_template_name, esta SÍ requiere botones
    # QUICK_REPLY porque el envío del audio depende de una respuesta real del
    # cliente (una plantilla enviada por el negocio no reabre la ventana por
    # sí sola, solo una respuesta del cliente lo hace).
    meta_radio_invite_template_name: Mapped[str | None] = mapped_column(String(255))
    # meta_quality_rating/meta_messaging_tier: se actualizan tanto por el
    # webhook (phone_number_quality_update, solo FLAGGED/UNFLAGGED) como por
    # el polling periódico al Graph API (trae el rating real GREEN/YELLOW/RED).
    meta_quality_rating: Mapped[str | None] = mapped_column(String(10))
    meta_messaging_tier: Mapped[str | None] = mapped_column(String(20))
    # Cap de envíos/hora efectivo — 60 normalmente, se reduce a la mitad
    # automáticamente si el rating cae a YELLOW (ver meta_quality_service.py).
    meta_send_throttle_per_hour: Mapped[int] = mapped_column(Integer, default=60, server_default="60")

    # Subscription
    stripe_customer_id: Mapped[str | None] = mapped_column(String(50))
    subscription_status: Mapped[str] = mapped_column(
        String(20), default="trial", nullable=False
    )
    current_plan: Mapped[str] = mapped_column(String(20), default="trial")
    messages_remaining: Mapped[int] = mapped_column(Integer, default=50)
    plan_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Nunca se pausa al vencer la prueba (cuenta de IaRadio, demos, admins).
    # Ver services/trial_lifecycle.py.
    billing_exempt: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Cuándo se le dieron los 5 días extra por estar usando la prueba (una vez).
    trial_extended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Última vez que el dueño abrió su panel (indicio de uso de la prueba).
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Permiso para promociones de IaRadio (spec 2026-12-14-permiso-promociones):
    # 'yes' | 'no' | None = nunca respondió. Solo 'yes' recibe promociones.
    promo_consent: Mapped[str | None] = mapped_column(String(3))
    promo_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    promo_consent_source: Mapped[str | None] = mapped_column(String(20))
    # Se pregunta con botones una sola vez; máximo una promoción por semana.
    promo_asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_promo_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_founder: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # "monthly" (default) | "annual" — Stripe solo factura una vez al año en el
    # segundo caso, así que la recarga mensual de mensajes no puede depender
    # de invoice.payment_succeeded (ver replenish_annual_message_quota en tasks.py).
    billing_cycle: Mapped[str] = mapped_column(String(10), default="monthly", server_default="monthly")
    messages_refill_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Conversaciones del bot con IA (ver app/services/plan_usage.py): cuota
    # mensual por mes calendario. `bot_conv_extra` son paquetes comprados, no
    # vencen; `bot_conv_alert` = último aviso enviado este mes (0/80/100 %).
    bot_conv_month: Mapped[str | None] = mapped_column(String(7))
    bot_conv_used: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    bot_conv_extra: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    bot_conv_alert: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # Referidos — código propio + quién lo trajo (si vino por referido)
    referral_code: Mapped[str | None] = mapped_column(String(8), unique=True)
    referred_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    referral_rewarded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    # Preferences
    language: Mapped[str] = mapped_column(String(5), default="es")
    bot_personality: Mapped[str] = mapped_column(String(50), default="professional", server_default="professional")
    bot_name: Mapped[str] = mapped_column(String(100), default="Asistente", server_default="Asistente")
    bot_instructions: Mapped[str | None] = mapped_column(Text)
    # Bot Closer — oferta con caducidad real cuando el lead está "hot":
    # {"enabled": bool, "hold_hours": int, "discount_type": str,
    #  "discount_value": number, "label": str, "message": str|None}
    closer_config: Mapped[dict | None] = mapped_column(JSONB)
    # Tarjeta de lealtad del portal (ver loyalty_service.py):
    # {"enabled": bool, "stamps_required": int, "reward": str}
    loyalty_config: Mapped[dict | None] = mapped_column(JSONB)
    # Aparece en "Descubre negocios" de /mi (los clientes de IaRadio lo
    # encuentran y le escriben). Se puede apagar en Configuración.
    directory_listed: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Agente con herramientas en el chat web del cliente (customer_agent.py).
    # Encendido para todos desde 0074; se puede apagar en Configuración.
    customer_agent_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # ¿Entrega a domicilio? None = no lo ha dicho: el bot ofrece solo "para
    # recoger" y si el cliente pide domicilio lo consulta con el dueño.
    delivers_home: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Seguimiento automático de interesados (followup_service.py); se apaga en Configuración.
    followup_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Servicios que se agendan y cuánto duran: [{"name": "Tinte", "minutes": 120}].
    # El agente aparta ese tiempo; sin lista, cada cita dura 30 min.
    appointment_services: Mapped[list | None] = mapped_column(JSONB)
    # Personal que atiende citas: [{"name": "Lupita", "services": [...]}]
    # (services vacío = hace todo). Ver availability_service.
    staff: Mapped[list | None] = mapped_column(JSONB)
    # Cómo le pagan los clientes sus pedidos: link de cobro propio y datos de
    # transferencia (texto libre: banco, CLABE, a nombre de…).
    payment_link: Mapped[str | None] = mapped_column(String(500))
    payment_transfer: Mapped[str | None] = mapped_column(String(500))

    # Google Calendar OAuth
    google_refresh_token: Mapped[str | None] = mapped_column(Text)
    google_calendar_connected: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    # Widget customization
    widget_color: Mapped[str] = mapped_column(String(7), default="#25D366", server_default="#25D366")
    widget_greeting: Mapped[str] = mapped_column(String(200), default="¡Hola! ¿En qué puedo ayudarte?", server_default="¡Hola! ¿En qué puedo ayudarte?")
    widget_position: Mapped[str] = mapped_column(String(10), default="right", server_default="right")

    # Public landing page (/sitio/{slug}) background theme preset key
    site_theme: Mapped[str] = mapped_column(String(30), default="medianoche", server_default="medianoche")
    # Ordered, filtered list of visible landing-page section ids (e.g.
    # ["beneficios", "opiniones", "catalogo", "nosotros_horario"]) — null means
    # "use the default order, all sections visible" (see
    # app/services/landing_sections.py::DEFAULT_LANDING_SECTIONS).
    landing_sections: Mapped[list[str] | None] = mapped_column(JSONB)

    # White-label settings
    white_label: Mapped[dict] = mapped_column(JSONB, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    contacts: Mapped[list["Contact"]] = relationship(back_populates="advertiser", cascade="all, delete-orphan")  # noqa: F821
    campaigns: Mapped[list["Campaign"]] = relationship(back_populates="advertiser", cascade="all, delete-orphan")  # noqa: F821
    knowledge_base: Mapped[list["KnowledgeBase"]] = relationship(back_populates="advertiser", cascade="all, delete-orphan")  # noqa: F821
    conversations: Mapped[list["Conversation"]] = relationship(back_populates="advertiser", cascade="all, delete-orphan")  # noqa: F821
    transactions: Mapped[list["Transaction"]] = relationship(back_populates="advertiser", cascade="all, delete-orphan")  # noqa: F821

    __table_args__ = (
        CheckConstraint("role IN ('admin', 'advertiser')", name="ck_users_role"),
        CheckConstraint(
            "subscription_status IN ('trial','active','suspended','churned')",
            name="ck_users_subscription_status",
        ),
    )

    def __repr__(self) -> str:
        return f"<User {self.email}>"
