import re

from pydantic import BaseModel, field_validator

from app.services.landing_sections import LANDING_SECTION_IDS

SITE_THEME_KEYS = {"medianoche", "pizarra", "esmeralda", "claro", "crema"}
_VALID_WEEKDAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
_HOUR_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_WIDGET_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3}$|^#[0-9a-fA-F]{6}$")


class ProfileUpdate(BaseModel):
    # Interruptor "Novedades de IaRadio por WhatsApp" en Configuración.
    promos: bool | None = None
    business_name: str | None = None
    business_category: str | None = None
    city: str | None = None
    country: str | None = None
    phone: str | None = None
    whatsapp_number: str | None = None
    language: str | None = None
    bot_name: str | None = None
    bot_personality: str | None = None
    bot_instructions: str | None = None
    widget_color: str | None = None
    widget_greeting: str | None = None
    widget_position: str | None = None
    slug: str | None = None
    landing_tagline: str | None = None
    # "Sobre nosotros" de la página pública; "" lo borra.
    site_about: str | None = None
    site_theme: str | None = None
    landing_sections: list[str] | None = None
    business_hours: dict[str, list[str] | None] | None = None
    closer_config: dict | None = None
    loyalty_config: dict | None = None
    directory_listed: bool | None = None
    customer_agent_enabled: bool | None = None
    delivers_home: bool | None = None
    followup_enabled: bool | None = None
    # [] borra la lista (todo vuelve a 30 min); None no la toca.
    appointment_services: list[dict] | None = None
    # [] borra el personal; None no lo toca.
    staff: list[dict] | None = None
    # "" borra; None no lo toca.
    payment_link: str | None = None
    payment_transfer: str | None = None

    @field_validator("site_about")
    @classmethod
    def validate_site_about(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if len(v) > 600:
            raise ValueError("El texto de Sobre nosotros puede tener hasta 600 caracteres")
        return v

    @field_validator("loyalty_config")
    @classmethod
    def validate_loyalty_config(cls, v: dict | None) -> dict | None:
        if v is None:
            return None
        enabled = bool(v.get("enabled", False))
        try:
            required = int(v.get("stamps_required", 8) or 8)
        except (TypeError, ValueError):
            raise ValueError("stamps_required debe ser un número")
        if not (3 <= required <= 20):
            raise ValueError("La tarjeta debe tener entre 3 y 20 sellos")
        reward = (v.get("reward") or "").strip()[:120] if isinstance(v.get("reward"), str) else ""
        if enabled and not reward:
            raise ValueError("Escribe el premio que gana el cliente al llenar su tarjeta")
        return {"enabled": enabled, "stamps_required": required, "reward": reward}

    @field_validator("closer_config")
    @classmethod
    def validate_closer_config(cls, v: dict | None) -> dict | None:
        if v is None:
            return None
        out: dict = {"enabled": bool(v.get("enabled", False))}
        hold = int(v.get("hold_hours", 2) or 2)
        if not (1 <= hold <= 168):
            raise ValueError("hold_hours debe estar entre 1 y 168")
        out["hold_hours"] = hold
        dtype = v.get("discount_type", "percentage")
        if dtype not in ("percentage", "fixed"):
            raise ValueError("discount_type debe ser 'percentage' o 'fixed'")
        out["discount_type"] = dtype
        dval = float(v.get("discount_value", 0) or 0)
        if dval < 0:
            raise ValueError("discount_value no puede ser negativo")
        out["discount_value"] = dval
        label = (v.get("label") or "Apartado especial").strip()[:60]
        out["label"] = label or "Apartado especial"
        msg = v.get("message")
        out["message"] = (msg.strip()[:600] or None) if isinstance(msg, str) else None
        return out

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not re.match(r"^\+\d{7,15}$", v):
            raise ValueError("El teléfono debe estar en formato E.164 (ej: +521234567890)")
        return v

    @field_validator("whatsapp_number")
    @classmethod
    def validate_whatsapp(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        # Accept with or without +
        clean = v.replace("+", "")
        if not clean.isdigit() or len(clean) < 7 or len(clean) > 15:
            raise ValueError("El WhatsApp debe tener entre 7 y 15 dígitos")
        # Add + if not present
        return f"+{clean}" if not v.startswith("+") else v

    @field_validator("bot_instructions")
    @classmethod
    def validate_bot_instructions(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if len(v) > 2000:
            raise ValueError("Las instrucciones no pueden exceder 2000 caracteres")
        return v

    @field_validator("language")
    @classmethod
    def validate_language(cls, v: str | None) -> str | None:
        if v and v not in ("es", "en", "pt"):
            raise ValueError("Idioma no soportado")
        return v

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        v = v.strip().lower()
        if not re.match(r"^[a-z0-9](?:[a-z0-9-]{1,48}[a-z0-9])?$", v):
            raise ValueError(
                "El link solo puede tener letras minúsculas, números y guiones "
                "(sin empezar/terminar en guión), entre 2 y 50 caracteres"
            )
        return v

    @field_validator("site_theme")
    @classmethod
    def validate_site_theme(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if v not in SITE_THEME_KEYS:
            raise ValueError(f"Tema no soportado. Opciones: {', '.join(sorted(SITE_THEME_KEYS))}")
        return v

    @field_validator("landing_tagline")
    @classmethod
    def validate_landing_tagline(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if len(v) > 140:
            raise ValueError("La frase no puede tener más de 140 caracteres")
        return v

    @field_validator("widget_color")
    @classmethod
    def validate_widget_color(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not _WIDGET_COLOR_RE.match(v):
            raise ValueError("El color debe ser hex válido (ej. #25D366)")
        return v

    @field_validator("landing_sections")
    @classmethod
    def validate_landing_sections(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        unknown = set(v) - set(LANDING_SECTION_IDS)
        if unknown:
            raise ValueError(f"Sección(es) desconocida(s): {', '.join(sorted(unknown))}")
        if len(v) != len(set(v)):
            raise ValueError("No puede repetir una sección")
        return v

    @field_validator("appointment_services")
    @classmethod
    def validate_appointment_services(cls, v: list[dict] | None) -> list[dict] | None:
        if v is None:
            return None
        if len(v) > 40:
            raise ValueError("Máximo 40 servicios")
        clean, seen = [], set()
        for item in v:
            name = " ".join(str((item or {}).get("name") or "").split())[:80]
            try:
                minutes = int((item or {}).get("minutes"))
            except (TypeError, ValueError):
                raise ValueError(f"{name or 'Servicio'}: la duración debe ser un número de minutos") from None
            if not name:
                raise ValueError("Cada servicio necesita nombre")
            if not 15 <= minutes <= 480 or minutes % 15:
                raise ValueError(f"{name}: la duración va de 15 a 480 minutos, en pasos de 15")
            if name.lower() in seen:
                raise ValueError(f"{name}: está repetido")
            seen.add(name.lower())
            clean.append({"name": name, "minutes": minutes})
        return clean

    @field_validator("staff")
    @classmethod
    def validate_staff(cls, v: list[dict] | None) -> list[dict] | None:
        if v is None:
            return None
        if len(v) > 30:
            raise ValueError("Máximo 30 personas")
        clean, seen = [], set()
        for item in v:
            name = " ".join(str((item or {}).get("name") or "").split())[:80]
            if not name:
                raise ValueError("Cada persona necesita nombre")
            if name.lower() in seen:
                raise ValueError(f"{name}: está repetido")
            seen.add(name.lower())
            services = (item or {}).get("services") or []
            if not isinstance(services, list):
                raise ValueError(f"{name}: los servicios deben ser una lista")  # noqa: TRY004 — pydantic solo convierte ValueError
            clean.append({"name": name, "services": [" ".join(str(s).split())[:80] for s in services if str(s).strip()][:40]})
        return clean

    @field_validator("payment_link")
    @classmethod
    def validate_payment_link(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if v and (not v.startswith("https://") or " " in v or len(v) > 500):
            raise ValueError("El link de pago debe empezar con https://")
        return v

    @field_validator("payment_transfer")
    @classmethod
    def validate_payment_transfer(cls, v: str | None) -> str | None:
        return None if v is None else " ".join(v.split())[:500]

    @field_validator("business_hours")
    @classmethod
    def validate_business_hours(cls, v: dict[str, list[str] | None] | None) -> dict[str, list[str] | None] | None:
        if v is None:
            return None
        unknown = set(v) - _VALID_WEEKDAYS
        if unknown:
            raise ValueError(f"Día(s) desconocido(s): {', '.join(sorted(unknown))}")
        for day, rng in v.items():
            if rng is None:
                continue
            if not (isinstance(rng, list) and len(rng) == 2):
                raise ValueError(f"{day}: debe ser null o [apertura, cierre]")
            open_s, close_s = rng
            if not (_HOUR_RE.match(open_s) and _HOUR_RE.match(close_s)):
                raise ValueError(f"{day}: las horas deben tener formato HH:MM")
            if open_s >= close_s:
                raise ValueError(f"{day}: la apertura debe ser antes del cierre")
        return v


class DashboardResponse(BaseModel):
    contacts_total: int
    campaigns_active: int
    messages_sent_this_month: int
    messages_remaining: int
    plan: str | None
    subscription_status: str
