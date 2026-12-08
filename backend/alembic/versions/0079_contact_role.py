"""Contacto "proveedor" (spec docs/specs/2026-12-08-contacto-proveedor.md).

contacts.contact_role: NULL = cliente (como hoy), 'supplier' = proveedor o alguien
personal (el bot no le contesta ni le manda promos), 'ask' = el dueño le escribió
primero desde su app y falta que diga si es cliente. Solo agrega una columna opcional.

Revision ID: 0079
Revises: 0078
Create Date: 2026-12-08
"""
import sqlalchemy as sa

from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contacts", sa.Column("contact_role", sa.String(12), nullable=True))


def downgrade() -> None:
    op.drop_column("contacts", "contact_role")
