import re
import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, field_validator


def _validate_password_strength(v: str) -> str:
    if len(v) < 8:
        raise ValueError("La contraseña debe tener al menos 8 caracteres")
    if len(v.encode("utf-8")) > 72:
        raise ValueError("La contraseña no puede superar 72 bytes (límite del algoritmo bcrypt)")
    if not re.search(r"[A-Z]", v):
        raise ValueError("La contraseña debe tener al menos una mayúscula")
    if not re.search(r"\d", v):
        raise ValueError("La contraseña debe tener al menos un número")
    return v


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    business_name: str
    ref: str | None = None  # código de referido (opcional) — ver /me/referral
    # Casilla "Quiero recibir novedades y promociones de IaRadio por WhatsApp" (sin marcar).
    promos: bool = False

    _validate_password = field_validator("password")(_validate_password_strength)


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    code: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

    _validate_password = field_validator("new_password")(_validate_password_strength)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    email_verified: bool
    business_name: str | None
    business_category: str | None
    city: str | None
    country: str
    logo_url: str | None
    hero_image_url: str | None = None
    site_photos: list[str] | None = None
    site_about: str | None = None
    phone: str | None
    whatsapp_number: str | None
    meta_connection_status: str = "not_connected"
    # Permiso para novedades de IaRadio por WhatsApp: 'yes' | 'no' | None.
    promo_consent: str | None = None
    subscription_status: str
    current_plan: str
    messages_remaining: int
    # Planes: "cancelada, sigue activa hasta…" o "se renueva el…".
    cancel_at_period_end: bool | None = False
    plan_expires_at: datetime | None = None
    language: str
    bot_name: str | None = None
    bot_personality: str | None = None
    bot_instructions: str | None = None
    widget_color: str = "#25D366"
    widget_greeting: str = "¡Hola! ¿En qué puedo ayudarte?"
    widget_position: str = "right"
    slug: str | None = None
    landing_tagline: str | None = None
    site_theme: str = "medianoche"
    landing_sections: list[str] | None = None
    business_hours: dict | None = None
    closer_config: dict | None = None
    loyalty_config: dict | None = None
    directory_listed: bool = True
    customer_agent_enabled: bool = True
    delivers_home: bool | None = None
    followup_enabled: bool = True
    appointment_services: list[dict] | None = None
    staff: list[dict] | None = None
    payment_link: str | None = None
    payment_transfer: str | None = None
    # Prueba gratis (ver services/trial_lifecycle.py); los llena profile._user_out.
    paused: bool = False
    trial_days_left: int | None = None
    trial_extended_at: datetime | None = None

    model_config = {"from_attributes": True}
