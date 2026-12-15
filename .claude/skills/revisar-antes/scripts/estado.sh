#!/usr/bin/env bash
# Foto rápida del estado REAL de IaRadio desde el repo (solo lectura).
# No lee backend/.env (es producción) ni toca la base: los valores de
# Railway pueden ser otros que los defaults de config.py.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1

echo "== Últimos cambios (git log)"
git log --oneline -20
echo
echo "== Cambios sin subir"
git status --short | head -20
echo
echo "== Especificaciones más recientes (docs/specs)"
ls -t docs/specs | head -10
echo
echo "== Documentos y su última fecha de cambio (el código manda si no coinciden)"
for f in LAUNCH-PLAN.md PLANTILLAS_WHATSAPP.md docs/NUMERO_CENTRAL_IARADIO.md docs/PLANES.md docs/PLAN_WHATSAPP_A_WEB.md; do
  [ -f "$f" ] && echo "$(git log -1 --format=%cd --date=short -- "$f")  $f"
done
echo
echo "== Plantillas de WhatsApp que usa el código (nombres por defecto en config.py)"
grep -n "TEMPLATE_NAME" backend/app/config.py | sed 's/^/  /'
echo
echo "== Interruptores por defecto en config.py (en Railway pueden ser otros)"
grep -nE "^\s+[A-Z_]*(ENABLED|ADMINS_ONLY|_ON|DISABLED)\s*:\s*bool" backend/app/config.py | sed 's/^/  /'
echo
echo "== Precios (backend/app/core/plans.py)"
grep -nE "price_mxn|\"name\"|founder" backend/app/core/plans.py | head -20 | sed 's/^/  /'
