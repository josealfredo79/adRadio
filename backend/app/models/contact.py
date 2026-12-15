import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    advertiser_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(100))
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    language: Mapped[str] = mapped_column(String(5), default="es")
    status: Mapped[str] = mapped_column(String(20), default="active")
    # 'confirmed': replied at least once, or advertiser vouched for consent at import time.
    # 'unconfirmed': bulk-imported, never interacted — blocked from cold-window template sends.
    consent_status: Mapped[str] = mapped_column(String(20), default="confirmed", server_default="confirmed")
    # Kanban de ventas: nuevo -> conversacion -> interesado -> cliente | perdido
    pipeline_stage: Mapped[str] = mapped_column(String(20), default="nuevo", server_default="nuevo")
    engagement_score: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    last_interaction: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Último seguimiento automático (followup_service.py): uno por semana como máximo.
    last_followup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_campaign_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_send_count: Mapped[int] = mapped_column(Integer, default=0)
    suppressed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    # Spec 2026-12-08-contacto-proveedor: NULL = cliente; 'supplier' = proveedor o
    # alguien personal; 'ask' = por confirmar. Con cualquier valor, el bot no le
    # contesta ni le manda promos o seguimientos (ver CUSTOMERS_ONLY).
    contact_role: Mapped[str | None] = mapped_column(String(12))
    # Permiso para promociones de IaRadio (spec 2026-12-14-permiso-promociones):
    # 'yes' | 'no' | None = nunca respondió. Solo 'yes' recibe promociones.
    promo_consent: Mapped[str | None] = mapped_column(String(3))
    promo_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    promo_consent_source: Mapped[str | None] = mapped_column(String(20))
    # Se pregunta con botones una sola vez; máximo una promoción por semana.
    promo_asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_promo_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    advertiser: Mapped["User"] = relationship(back_populates="contacts")  # noqa: F821
    messages: Mapped[list["Message"]] = relationship(back_populates="contact", cascade="all, delete-orphan")  # noqa: F821
    conversations: Mapped[list["Conversation"]] = relationship(back_populates="contact", cascade="all, delete-orphan")  # noqa: F821

    __table_args__ = (
        CheckConstraint("status IN ('active','unsubscribed','blocked')", name="ck_contacts_status"),
        CheckConstraint("consent_status IN ('confirmed','unconfirmed')", name="ck_contacts_consent_status"),
        CheckConstraint("source IN ('manual','csv','landing','referral','widget','qr','directory','whatsapp_app')", name="ck_contacts_source"),
        CheckConstraint("engagement_score BETWEEN 0 AND 100", name="ck_contacts_engagement"),
        CheckConstraint(
            "pipeline_stage IN ('nuevo','conversacion','interesado','cliente','perdido')",
            name="ck_contacts_pipeline_stage",
        ),
    )


CONTACT_ROLES = ("supplier", "ask")
# Filtro para todo lo que el bot le manda por su cuenta (promos, seguimientos, parrilla).
CUSTOMERS_ONLY = Contact.contact_role.is_(None)

