"""Conectar WhatsApp guiado (spec docs/specs/2026-12-08-conectar-whatsapp-guiado.md).

- wa_app_since: el día en que el dueño dijo que empezó a usar WhatsApp Business con
  su número; a los 7 días le avisamos que ya puede conectar (Meta lo pide).
- wa_app_owner_seen_at: última vez que el dueño mandó algo desde su app (coexistencia);
  a los 10 días sin nada le recordamos abrirla (Meta desconecta a los ~14).
Solo agrega dos columnas opcionales.

Revision ID: 0078
Revises: 0077
Create Date: 2026-12-08
"""
import sqlalchemy as sa

from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("wa_app_since", sa.Date(), nullable=True))
    op.add_column("users", sa.Column("wa_app_owner_seen_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "wa_app_owner_seen_at")
    op.drop_column("users", "wa_app_since")
