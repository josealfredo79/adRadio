"""Permiso para promociones (spec docs/specs/2026-12-14-permiso-promociones.md).

Meta pide que quien recibe promociones haya dicho explícitamente que las quiere
(escribir primero no cuenta). users (dueños) y contacts (interesados del bot de
ventas de IaRadio, y en la segunda entrega los clientes de cada negocio) ganan:

- promo_consent: 'yes' | 'no' | NULL (nunca respondió).
- promo_consent_at / promo_consent_source: cuándo y por dónde (alta_chat,
  registro, configuracion, copiloto, bot_ventas, boton_promo, baja).
- promo_asked_at: cuándo se le preguntó con botones (se pregunta una sola vez).
- last_promo_at: última promoción de IaRadio que se le mandó (máximo una por semana).

Solo agrega columnas opcionales; el código viejo las ignora.

Revision ID: 0080
Revises: 0079
Create Date: 2026-12-14
"""
import sqlalchemy as sa

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None

_TABLES = ("users", "contacts")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("promo_consent", sa.String(3), nullable=True))
        op.add_column(table, sa.Column("promo_consent_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("promo_consent_source", sa.String(20), nullable=True))
        op.add_column(table, sa.Column("promo_asked_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("last_promo_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table in _TABLES:
        for col in ("last_promo_at", "promo_asked_at", "promo_consent_source", "promo_consent_at", "promo_consent"):
            op.drop_column(table, col)
