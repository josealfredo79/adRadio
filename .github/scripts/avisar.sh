#!/usr/bin/env bash
# Avisa al dueño de IaRadio por WhatsApp (número central, plantilla) y por correo.
# Sale desde GitHub, fuera de Railway: funciona aunque IaRadio esté caído.
# Spec: docs/specs/2026-12-02-vigilancia-y-autoarreglo.md (casos 1, 3 y 5).
#
# Uso: avisar.sh "<asunto>" "<texto en una línea>"
# Secretos (opcionales cada canal; si falta uno, ese canal se salta y se dice):
#   WhatsApp: META_WA_TOKEN, IARADIO_WA_PHONE_NUMBER_ID, ALERT_WHATSAPP
#   Correo:   RESEND_API_KEY, ALERT_FROM_EMAIL, ALERT_EMAIL
# Sale con error solo si NINGÚN canal funcionó.
set -uo pipefail

subject="$1"
text="$2"
# Meta rechaza variables de plantilla con saltos de línea, tabs o 4+ espacios.
param=$(printf '%s' "$text" | tr '\n\t' '  ' | sed -E 's/ {4,}/   /g' | cut -c1-900)
ok=0

if [ -n "${META_WA_TOKEN:-}" ] && [ -n "${IARADIO_WA_PHONE_NUMBER_ID:-}" ] && [ -n "${ALERT_WHATSAPP:-}" ]; then
  body=$(jq -n --arg to "${ALERT_WHATSAPP#+}" --arg p "$param" --arg name "${ALERT_TEMPLATE:-alerta_iaradio}" '{
    messaging_product: "whatsapp", to: $to, type: "template",
    template: {name: $name, language: {code: "es_MX"},
               components: [{type: "body", parameters: [{type: "text", text: $p}]}]}}')
  code=$(curl -s -o /tmp/wa.json -w '%{http_code}' -m 20 \
    -H "Authorization: Bearer $META_WA_TOKEN" -H "Content-Type: application/json" \
    -d "$body" "${GRAPH_BASE:-https://graph.facebook.com}/v21.0/$IARADIO_WA_PHONE_NUMBER_ID/messages" || echo 000)
  if [ "$code" = "200" ]; then
    echo "WhatsApp: enviado"; ok=1
  else
    echo "WhatsApp: falló ($code) $(jq -r '.error.message // empty' /tmp/wa.json 2>/dev/null | head -c 200)"
  fi
else
  echo "WhatsApp: faltan secretos (META_WA_TOKEN, IARADIO_WA_PHONE_NUMBER_ID o ALERT_WHATSAPP)"
fi

if [ -n "${RESEND_API_KEY:-}" ] && [ -n "${ALERT_EMAIL:-}" ] && [ -n "${ALERT_FROM_EMAIL:-}" ]; then
  body=$(jq -n --arg from "$ALERT_FROM_EMAIL" --arg to "$ALERT_EMAIL" --arg s "$subject" --arg t "$text" \
    '{from: $from, to: [$to], subject: $s, text: $t}')
  code=$(curl -s -o /tmp/mail.json -w '%{http_code}' -m 20 \
    -H "Authorization: Bearer $RESEND_API_KEY" -H "Content-Type: application/json" \
    -d "$body" "${RESEND_URL:-https://api.resend.com/emails}" || echo 000)
  if [ "$code" = "200" ]; then
    echo "Correo: enviado"; ok=1
  else
    echo "Correo: falló ($code) $(jq -r '.message // empty' /tmp/mail.json 2>/dev/null | head -c 200)"
  fi
else
  echo "Correo: faltan secretos (RESEND_API_KEY, ALERT_FROM_EMAIL o ALERT_EMAIL)"
fi

[ "$ok" = "1" ]
