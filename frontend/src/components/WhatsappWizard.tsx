import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import api, { getApiError } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import { launchEmbeddedSignup, type EmbeddedSignupResult } from '@/lib/fbSdk'
import WhatsappTemplates from '@/components/WhatsappTemplates'
import { useMetaTemplates } from '@/lib/metaTemplates'
import { Check, ChevronDown, ExternalLink, Loader2, MessageCircle, Sparkles, X } from 'lucide-react'
import type { GuideStep } from '@/lib/whatsappGuideScript'

// La guía con la mascota 3D (spec 2026-12-08-conectar-whatsapp-guiado): solo se baja al abrirla.
const WhatsappGuide = lazy(() => import('@/components/WhatsappGuide'))

// El botón "Conectar con Meta" (Embedded Signup) se muestra solo si el
// servidor reporta `enabled: true` — requiere META_APP_ID +
// META_EMBEDDED_SIGNUP_CONFIG_ID y además el interruptor explícito
// META_EMBEDDED_SIGNUP_ENABLED=true. Así se prueba en staging sin exponerlo
// en producción hasta que Meta apruebe la verificación de negocio y el App
// Review para acceso avanzado / TP-BSP (ver memoria de sesión 2026-08-04).
//
// Conectar es una mejora, no un requisito (docs/specs/2026-10-17-meta-sin-friccion.md):
// el bot ya atiende en la página y el QR. La guía manual (Meta for Developers,
// token, IDs) solo la ven admins; un dueño sin botón pide ayuda y la petición
// cae en el Inbox de IaRadio.

interface Connection {
  waba_id: string | null
  phone_number_id: string | null
  display_phone_number: string | null
  verified_name: string | null
  status: string
  token_last4: string | null
  utility_template_status: string
  utility_template_name: string | null
  appointment_template_name: string | null
  app_id_last4?: string | null
  app_secret_set?: boolean
  webhook_configured?: boolean
  webhook_message?: string | null
  verification_status?: string
  coexistence?: boolean
  /** Tarjeta de la guía: 'ready' | 'app_inactive' | 'reconnecting' | 'disconnected'. */
  guide_notice?: string | null
  wa_app_since?: string | null
}

interface TestResult {
  ok: boolean
  display_phone_number?: string | null
  verified_name?: string | null
  message?: string | null
}

export default function WhatsappWizard() {
  const qc = useQueryClient()
  const { data: connection } = useQuery<Connection>({
    queryKey: ['whatsapp-connection'],
    queryFn: () => api.get('/me/whatsapp-connection').then((r) => r.data),
  })
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const sectionRef = useRef<HTMLDivElement>(null)
  const { hash, search } = useLocation()
  useEffect(() => {
    if (hash === '#whatsapp') sectionRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [hash])
  // La guía con la mascota. Los avisos ("ya puedes conectar", "se desconectó")
  // traen ?guia=whatsapp y la abren directo en el paso de Meta.
  const [guideStep, setGuideStep] = useState<GuideStep | null>(null)
  const askedGuide = new URLSearchParams(search).get('guia') === 'whatsapp'
  const { data: embeddedConfig } = useQuery<{
    app_id: string
    config_id: string
    enabled: boolean
    free_service_messages?: number
    service_price_mxn?: number
    prefill?: Record<string, unknown> | null
  }>({
    queryKey: ['whatsapp-embedded-config'],
    queryFn: () => api.get('/me/whatsapp-embedded-config').then((r) => r.data),
    staleTime: 60_000,
  })
  const [connectError, setConnectError] = useState<string | null>(null)

  const helpMutation = useMutation({
    mutationFn: () => api.post('/me/whatsapp-connection/help').then((r) => r.data),
  })

  const embeddedMutation = useMutation({
    mutationFn: ({ code, wabaId, phoneNumberId, coexistence }: EmbeddedSignupResult) =>
      api
        .post('/me/whatsapp-connection/embedded', {
          code,
          waba_id: wabaId,
          phone_number_id: phoneNumberId,
          coexistence,
        })
        .then((r) => r.data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['whatsapp-connection'] })
    },
    onError: (err: unknown) => setConnectError(getApiError(err, 'No se pudo completar la conexión con Meta')),
  })

  /** Para la guía: abre Meta y guarda; lanza Error con el motivo si no quedó. */
  const connectForGuide = async () => {
    if (!embeddedConfig?.app_id || !embeddedConfig?.config_id) throw new Error('Conectar con Meta aún no está listo')
    const result = await launchEmbeddedSignup(embeddedConfig.app_id, embeddedConfig.config_id, embeddedConfig.prefill)
    try {
      await embeddedMutation.mutateAsync(result)
    } catch (err) {
      throw new Error(getApiError(err, 'No se pudo completar la conexión con Meta'))
    }
  }

  const handleConnectWithMeta = async () => {
    setConnectError(null)
    if (!embeddedConfig?.app_id || !embeddedConfig?.config_id) {
      setConnectError('El servidor aún no tiene configurado "Conectar con Meta". Usa el formulario manual o revisa META_APP_ID/META_EMBEDDED_SIGNUP_CONFIG_ID.')
      return
    }
    try {
      const result = await launchEmbeddedSignup(embeddedConfig.app_id, embeddedConfig.config_id, embeddedConfig.prefill)
      await embeddedMutation.mutateAsync(result)
    } catch (err) {
      setConnectError(err instanceof Error ? err.message : 'No se pudo completar la conexión con Meta')
    }
  }

  const [wabaId, setWabaId] = useState('')
  const [phoneNumberId, setPhoneNumberId] = useState('')
  const [token, setToken] = useState('')
  const [appId, setAppId] = useState('')
  const [appSecret, setAppSecret] = useState('')
  const [testResult, setTestResult] = useState<TestResult | null>(null)
  const [showGuide, setShowGuide] = useState(false)
  const [showManual, setShowManual] = useState(false)

  const canTest = wabaId.trim() && phoneNumberId.trim() && token.trim()

  const credsBody = () => ({
    waba_id: wabaId,
    phone_number_id: phoneNumberId,
    token,
    // Opcionales: si el anunciante trae su propia Meta App, el servidor
    // configura el webhook de esa app y guarda el App Secret cifrado.
    ...(appId.trim() && appSecret.trim() ? { app_id: appId.trim(), app_secret: appSecret.trim() } : {}),
  })

  const testMutation = useMutation({
    mutationFn: () =>
      api
        .post('/me/whatsapp-connection/test', credsBody())
        .then((r) => r.data as TestResult),
    onSuccess: (data) => setTestResult(data),
    onError: (err: unknown) => setTestResult({ ok: false, message: getApiError(err, 'No se pudo probar la conexión') }),
  })

  const saveMutation = useMutation({
    mutationFn: () =>
      api.put('/me/whatsapp-connection', credsBody()).then((r) => r.data as Connection),
    onSuccess: () => {
      setToken('')
      setAppSecret('')
      setTestResult(null)
      qc.invalidateQueries({ queryKey: ['whatsapp-connection'] })
    },
  })

  const templatesMutation = useMutation({
    mutationFn: (body: { utility_template_name?: string; appointment_template_name?: string }) =>
      api.patch('/me/whatsapp-templates', body).then((r) => r.data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['whatsapp-connection'] }),
  })

  const [utilityTemplate, setUtilityTemplate] = useState(connection?.utility_template_name ?? '')
  const [apptTemplate, setApptTemplate] = useState(connection?.appointment_template_name ?? '')

  const isConnected = connection?.status === 'connected'
  const { data: metaTemplates } = useMetaTemplates(isConnected && isAdmin)
  const approvedTemplates = (metaTemplates ?? []).filter((t) => t.status === 'APPROVED')
  const freeReplies = (embeddedConfig?.free_service_messages ?? 1000).toLocaleString('es-MX')
  const replyPrice = (embeddedConfig?.service_price_mxn ?? 0.16).toLocaleString('es-MX', { style: 'currency', currency: 'MXN' })
  // Sin botón y sin poder conectar a mano: le toca pedir ayuda.
  const needsHelp = !isConnected && !embeddedConfig?.enabled && !isAdmin
  const guideEnabled = !!embeddedConfig?.enabled
  const openedFromLink = useRef(false)
  useEffect(() => {
    if (!askedGuide || openedFromLink.current || !guideEnabled || !connection || connection.status === 'connected') return
    openedFromLink.current = true
    // Ya usa su app (le avisamos el día 7) o lo desconectaron: directo a Meta.
    setGuideStep(connection.wa_app_since || connection.guide_notice === 'disconnected' ? 'metaIntro' : 'start')
  }, [askedGuide, guideEnabled, connection])

  const connectBox = (
      <div className="rounded-lg border border-border bg-muted/30 p-4 space-y-3">
        <p className="text-sm font-medium text-foreground">
          Conecta tu WhatsApp para que el bot conteste también ahí.
        </p>
        <div className="rounded-md border border-border bg-card px-3 py-2.5 text-xs text-foreground">
          <p className="font-semibold">Antes de empezar ten a la mano (son unos 10 minutos):</p>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-muted-foreground">
            <li>Tu cuenta de Facebook (correo y contraseña).</li>
            <li>Tu celular con el número que vas a conectar.</li>
            <li>No necesitas tarjeta para empezar.</li>
          </ul>
          <p className="mt-2.5 font-semibold">Lo que vas a ver en la ventana de Meta:</p>
          <ol className="mt-1.5 list-decimal space-y-0.5 pl-4 text-muted-foreground">
            <li>Entra con tu Facebook.</li>
            <li>Crea tu empresa: ya va llenada con tus datos de IaRadio, solo revísalos.</li>
            <li>Pon tu número y el código que te llega por SMS o llamada.</li>
            <li>Si te pide método de pago, toca <strong>"Omitir y finalizar"</strong>: contestar a tus clientes no lo necesita.</li>
          </ol>
        </div>
        <button
          type="button"
          onClick={handleConnectWithMeta}
          disabled={embeddedMutation.isPending}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#1877F2] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#0f68d9] disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {embeddedMutation.isPending ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <svg className="h-4 w-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M24 12.073c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.99 4.388 10.954 10.125 11.854v-8.385H7.078v-3.47h3.047V9.43c0-3.007 1.792-4.669 4.533-4.669 1.312 0 2.686.235 2.686.235v2.953H15.83c-1.491 0-1.956.925-1.956 1.874v2.25h3.328l-.532 3.47h-2.796v8.385C19.612 23.027 24 18.062 24 12.073z" />
            </svg>
          )}
          {embeddedMutation.isPending ? 'Conectando con Meta…' : 'Conectar con Meta'}
        </button>
        <p className="text-xs text-muted-foreground">
          Se abrirá una ventana de Meta: inicia sesión, elige tu negocio y tu número. El token y la
          configuración se hacen solos — no necesitas pegar nada.
        </p>
        <ul className="list-disc space-y-1 pl-4 text-xs text-muted-foreground">
          <li>
            <strong>Puedes usar tu número de siempre</strong> si está en la app <strong>WhatsApp Business</strong>{' '}
            (versión 2.24.17 o más nueva): en la ventana de Meta elige conectar tu app existente y lo sigues
            usando en tu celular. Lo que contestes desde ahí aparece en tu Inbox y el bot no se te encima.
          </li>
          <li>
            Con tu app conectada dejan de funcionar en el celular: grupos, mensajes temporales, listas de
            difusión, catálogo y respuestas rápidas de la app, y llamadas. WhatsApp Web se desvincula (lo vuelves
            a vincular; WhatsApp para Windows ya no).
          </li>
          <li>
            O usa un número nuevo que <strong>no</strong> esté en ninguna app de WhatsApp: te llega un código por
            SMS o llamada para confirmarlo.
          </li>
          <li>
            Meta puede pedirte una tarjeta en tu cuenta de Meta, y la puedes agregar después. Las primeras
            {' '}{freeReplies} respuestas a tus clientes de cada mes son gratis; después Meta cobra unos {replyPrice} por
            respuesta, y los mensajes de promoción aparte (esos sí necesitan tarjeta). Lo cobra Meta directamente, no
            entra en tu plan de IaRadio.
          </li>
        </ul>
        {connectError && (
          <p className="text-sm text-red-600">{connectError}</p>
        )}
      </div>
  )

  return (
    <div id="whatsapp" ref={sectionRef} className="scroll-mt-20 rounded-xl bg-card p-6 shadow-sm border border-border space-y-5">
      <div className="flex items-center gap-2">
        <MessageCircle className="h-5 w-5 text-brand-500" />
        <h2 className="text-base font-semibold text-foreground">Tu WhatsApp</h2>
      </div>

      {isConnected && (
        <div className="flex items-center gap-2 rounded-lg border border-green-200 bg-green-50 px-3.5 py-2.5">
          <Check className="h-4 w-4 text-green-600 shrink-0" />
          <div className="text-sm text-green-800">
            <span className="font-medium">{connection?.display_phone_number}</span>
            {connection?.verified_name ? ` — ${connection.verified_name}` : ''}
            {connection?.coexistence && <span className="text-green-700"> · también en tu app WhatsApp Business</span>}
            {isAdmin && connection?.token_last4 && (
              <span className="text-green-600"> · token termina en {connection.token_last4}</span>
            )}
            <span className="block text-green-700">Conectado: tu bot ya contesta en este WhatsApp.</span>
          </div>
        </div>
      )}
      {connection?.status === 'reconnecting' && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">
          Tu WhatsApp se está reconectando solo (cambiaste de celular o reinstalaste la app). Tarda unos minutos;
          mientras, tu bot atiende en tu página y tu QR. No tienes que hacer nada.
        </div>
      )}
      {connection?.status === 'disconnected' && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">
          Meta desconectó tu WhatsApp (por ejemplo, si pasan 14 días sin abrir WhatsApp Business). Vuelve a
          conectarlo abajo con tu asistente.
        </div>
      )}
      {isConnected && connection?.guide_notice === 'app_inactive' && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">
          Abre hoy tu WhatsApp Business (con abrirlo basta): si pasan 14 días sin abrirlo, Meta desconecta a tu bot.
        </div>
      )}
      {connection?.status === 'reconnect_required' && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">
          El token expiró o ya no es válido — reconecta abajo.
        </div>
      )}
      {isConnected && connection?.verification_status === 'register_failed' && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">
          Tu número quedó conectado, pero Meta no lo dejó registrar para enviar mensajes. Vuelve a dar
          clic en “Conectar con Meta”; si sigue igual, revisa en WhatsApp Manager que el número esté
          verificado.
        </div>
      )}

      {connection?.app_secret_set && (
        <div className="rounded-lg border border-border bg-muted/30 p-4 space-y-2.5">
          <p className="text-sm font-semibold text-foreground">Estado de la configuración</p>
          <div className="flex items-start gap-2 text-sm">
            {connection.webhook_configured ? (
              <Check className="h-4 w-4 shrink-0 mt-0.5 text-green-600" />
            ) : (
              <X className="h-4 w-4 shrink-0 mt-0.5 text-red-600" />
            )}
            <span className={connection.webhook_configured ? 'text-foreground' : 'text-red-700'}>
              {connection.webhook_configured
                ? 'Webhook conectado — tu app recibe los mensajes entrantes automáticamente.'
                : (connection.webhook_message ||
                    'El webhook de tu Meta App aún no está configurado — no vas a recibir respuestas hasta arreglarlo.')}
            </span>
          </div>
          {connection.verification_status && connection.verification_status !== 'registered' && (
            <p className="text-xs text-muted-foreground">
              Verificación del número: pendiente. (El asistente de verificación por SMS llega en una
              actualización próxima; por ahora verifica y registra el número en WhatsApp Manager.)
            </p>
          )}
        </div>
      )}

      {!isConnected && connection?.status !== 'reconnect_required' && (
        <div className="flex items-start gap-2.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800">
          <Sparkles className="h-4 w-4 shrink-0 mt-0.5 text-emerald-600" />
          <span>
            Tu bot ya atiende a tus clientes en{' '}
            <Link to="/app/widget" className="font-medium underline hover:no-underline">tu página</Link> y tu cartel QR.
            No necesitas conectar nada para empezar; conectar tu WhatsApp es una mejora para cuando quieras.
          </span>
        </div>
      )}

      {needsHelp && (
        <div className="rounded-lg border border-border bg-muted/30 p-4 space-y-3">
          <p className="text-sm text-foreground">
            ¿Quieres que el bot conteste también en tu WhatsApp? Te ayudamos a conectarlo.
          </p>
          {helpMutation.isSuccess ? (
            <p className="flex items-center gap-2 text-sm font-medium text-green-700">
              <Check className="h-4 w-4 shrink-0" /> Listo, te escribimos pronto.
            </p>
          ) : (
            <button
              type="button"
              onClick={() => helpMutation.mutate()}
              disabled={helpMutation.isPending}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-brand-500 px-4 py-2.5 text-sm font-semibold text-white hover:bg-brand-600 disabled:opacity-50 transition-colors"
            >
              {helpMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Quiero conectar mi WhatsApp
            </button>
          )}
          {helpMutation.isError && (
            <p className="text-sm text-red-600">{getApiError(helpMutation.error, 'No pudimos registrar tu solicitud')}</p>
          )}
        </div>
      )}

      {embeddedConfig?.enabled &&
        (isConnected ? (
          // Ya conectado: el cuadro de conectar confundía ("¿lo vuelvo a conectar?");
          // queda escondido para quien de verdad quiera cambiar de número.
          <details className="rounded-lg border border-border px-4 py-3 text-sm">
            <summary className="cursor-pointer text-muted-foreground">¿Quieres cambiar a otro número?</summary>
            <div className="mt-3">{connectBox}</div>
          </details>
        ) : (
          <div className="space-y-3">
            <button
              type="button"
              onClick={() => setGuideStep('start')}
              className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#25D366] px-4 py-3.5 text-base font-semibold text-[#0b0d16] hover:brightness-95"
            >
              <span aria-hidden="true">🤖</span> Conectar mi WhatsApp
            </button>
            <p className="text-center text-xs text-muted-foreground">
              Tu asistente te guía paso a paso, en voz alta.
            </p>
            <details className="rounded-lg border border-border px-4 py-3 text-sm">
              <summary className="cursor-pointer text-muted-foreground">Prefiero hacerlo sin el asistente</summary>
              <div className="mt-3">{connectBox}</div>
            </details>
          </div>
        ))}

      {guideStep && (
        <Suspense fallback={null}>
          <WhatsappGuide initialStep={guideStep} connect={connectForGuide} onClose={() => setGuideStep(null)} />
        </Suspense>
      )}

      {isAdmin && (
        <div className="space-y-5">
          <button
            type="button"
            onClick={() => setShowManual((v) => !v)}
            className="flex w-full items-center justify-between text-left text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            <span>Conectar a mano (avanzado, solo admins)</span>
            <ChevronDown className={`h-4 w-4 transition-transform ${showManual ? 'rotate-180' : ''}`} />
          </button>
          {showManual && (
            <>
              <button
                type="button"
                onClick={() => setShowGuide((v) => !v)}
                className="flex w-full items-center justify-between rounded-lg border border-border bg-muted/50 px-3.5 py-2.5 text-sm font-medium text-foreground hover:bg-muted transition-colors"
              >
                <span>Guía paso a paso (cómo conseguir estos datos)</span>
                <ChevronDown className={`h-4 w-4 text-muted-foreground transition-transform ${showGuide ? 'rotate-180' : ''}`} />
              </button>

              {showGuide && (
                <ol className="space-y-4 rounded-lg border border-border p-4 text-sm text-foreground">
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-500 text-xs font-semibold text-white">1</span>
                    <div className="space-y-1">
                      <p className="font-medium">
                        Crea tu cuenta de negocio (si no la tienes) y agrega WhatsApp
                      </p>
                      <p className="text-xs text-muted-foreground">
                        Entra a{' '}
                        <a href="https://business.facebook.com" target="_blank" rel="noreferrer" className="underline">
                          business.facebook.com
                        </a>{' '}
                        con tu cuenta personal. Crea un Business Manager (o entra al tuyo) → en la barra lateral busca{' '}
                        <span className="font-medium">WhatsApp</span> →{' '}
                        <span className="font-medium">Empezar a usar</span>. Esto crea tu WhatsApp Business Account (WABA) gratis.
                      </p>
                      <a
                        href="https://business.facebook.com/settings/whatsapp-business-accounts"
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 underline hover:no-underline"
                      >
                        <ExternalLink className="h-3 w-3" />
                        Ver mis cuentas de WhatsApp (ahí se ve tu WABA ID directamente)
                      </a>
                    </div>
                  </li>
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-500 text-xs font-semibold text-white">2</span>
                    <div className="space-y-1">
                      <p className="font-medium">Agrega tu número de teléfono</p>
                      <p className="text-xs text-muted-foreground">
                        Dentro de la WABA → <span className="font-medium">Configuración de números de teléfono</span> →{' '}
                        <span className="font-medium">Agregar número</span>. Usa un número <span className="font-medium">libre de WhatsApp</span> (otro chip).
                        Verifícalo con el código por SMS o llamada que te llega a ese número.
                      </p>
                      <a
                        href="https://business.facebook.com/wa/manage/phone-numbers"
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 underline hover:no-underline"
                      >
                        <ExternalLink className="h-3 w-3" />
                        Administrador de WhatsApp — números de teléfono
                      </a>
                    </div>
                  </li>
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-500 text-xs font-semibold text-white">3</span>
                    <div className="space-y-1">
                      <p className="font-medium">Crea tu app en Meta for Developers</p>
                      <p className="text-xs text-muted-foreground">
                        En{' '}
                        <a href="https://developers.facebook.com" target="_blank" rel="noreferrer" className="underline">
                          developers.facebook.com
                        </a>{' '}
                        → <span className="font-medium">Mis apps</span> → <span className="font-medium">Crear app</span> (tipo 'Negocio', luego
                        agrega el producto <span className="font-medium">WhatsApp</span>). Ahí verás{' '}
                        <span className="font-medium">WABA ID</span> y <span className="font-medium">Phone Number ID</span> en la sección{' '}
                        <span className="font-medium">API Setup</span>. El <span className="font-medium">App ID</span> y el{' '}
                        <span className="font-medium">App Secret</span> están en{' '}
                        <span className="font-medium">Configuración de la app → Básico</span> — cópialos también.
                      </p>
                      <a
                        href="https://developers.facebook.com/apps"
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 underline hover:no-underline"
                      >
                        <ExternalLink className="h-3 w-3" />
                        Ir a Mis apps (Meta for Developers)
                      </a>
                    </div>
                  </li>
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-500 text-xs font-semibold text-white">4</span>
                    <div className="space-y-1">
                      <p className="font-medium">Genera el token permanente</p>
                      <p className="text-xs text-muted-foreground">
                        En{' '}
                        <a href="https://business.facebook.com/settings/system-users" target="_blank" rel="noreferrer" className="underline">
                          business.facebook.com → Configuración → Usuarios del sistema
                        </a>{' '}
                        crea un usuario del sistema con tu app y permiso{' '}
                        <span className="font-medium">whatsapp_business_messaging</span> y{' '}
                        <span className="font-medium">whatsapp_business_management</span>, luego{' '}
                        <span className="font-medium">Generar token</span> (elige tu app, sin expiración). Ese token de larga duración es el que pegas aquí.
                      </p>
                    </div>
                  </li>
                  <li className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-500 text-xs font-semibold text-white">5</span>
                    <div className="space-y-1">
                      <p className="font-medium">Pega los 3 datos abajo y dale 'Probar conexión'</p>
                      <p className="text-xs text-muted-foreground">
                        El botón de prueba valida el token contra Meta sin guardar nada. Si todo sale bien, guarda. Listo.
                      </p>
                    </div>
                  </li>
                  <li className="flex items-center gap-2 text-xs text-muted-foreground">
                    <ExternalLink className="h-3.5 w-3.5 shrink-0" />
                    <span>
                      Guía oficial:{' '}
                      <a
                        href="https://developers.facebook.com/docs/whatsapp/cloud-api/get-started"
                        target="_blank"
                        rel="noreferrer"
                        className="underline"
                      >
                        developers.facebook.com/docs/whatsapp/cloud-api/get-started
                      </a>
                    </span>
                  </li>
                </ol>
              )}

              <p className="text-xs text-muted-foreground">
                Pega abajo los datos que viste en los pasos 3 y 4. El token debe ser de un usuario del sistema (no expira).
                Si además pegas el <span className="font-medium">App ID</span> y el <span className="font-medium">App Secret</span>
                de tu Meta App, configuramos el webhook por ti — sin eso tu app no recibe las respuestas de tus clientes.
              </p>

              <div className="space-y-3">
                <div>
                  <label className="block text-sm font-medium text-foreground mb-1">WABA ID</label>
                  <input
                    type="text"
                    value={wabaId}
                    onChange={(e) => { setWabaId(e.target.value); setTestResult(null) }}
                    placeholder="Ej: 123456789012345"
                    className="w-full rounded-lg border border-border bg-background text-foreground px-3.5 py-2.5 text-sm focus:border-brand-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-foreground mb-1">Phone Number ID</label>
                  <input
                    type="text"
                    value={phoneNumberId}
                    onChange={(e) => { setPhoneNumberId(e.target.value); setTestResult(null) }}
                    placeholder="Ej: 109876543210987"
                    className="w-full rounded-lg border border-border bg-background text-foreground px-3.5 py-2.5 text-sm focus:border-brand-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-foreground mb-1">Token de acceso</label>
                  <input
                    type="password"
                    value={token}
                    onChange={(e) => { setToken(e.target.value); setTestResult(null) }}
                    placeholder="EAAG..."
                    className="w-full rounded-lg border border-border bg-background text-foreground px-3.5 py-2.5 text-sm focus:border-brand-500 focus:outline-none"
                  />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">
                      App ID <span className="font-normal text-muted-foreground">(recomendado)</span>
                    </label>
                    <input
                      type="text"
                      value={appId}
                      onChange={(e) => { setAppId(e.target.value); setTestResult(null) }}
                      placeholder="Ej: 123456789012345"
                      className="w-full rounded-lg border border-border bg-background text-foreground px-3.5 py-2.5 text-sm focus:border-brand-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">
                      App Secret <span className="font-normal text-muted-foreground">(recomendado)</span>
                    </label>
                    <input
                      type="password"
                      value={appSecret}
                      onChange={(e) => { setAppSecret(e.target.value); setTestResult(null) }}
                      placeholder={connection?.app_secret_set ? '•••• (ya guardado — pega de nuevo para cambiarlo)' : 'App Secret'}
                      className="w-full rounded-lg border border-border bg-background text-foreground px-3.5 py-2.5 text-sm focus:border-brand-500 focus:outline-none"
                    />
                  </div>
                </div>
                <p className="text-xs text-muted-foreground">
                  App ID y App Secret salen de <span className="font-medium">Configuración de la app → Básico</span> en
                  developers.facebook.com. No necesitas configurar webhooks a mano: al guardar los dejamos listos.
                </p>
              </div>

              {testResult && (
                <div
                  className={`flex items-center gap-2 rounded-lg px-3.5 py-2.5 text-sm ${
                    testResult.ok ? 'border border-green-200 bg-green-50 text-green-800' : 'border border-red-200 bg-red-50 text-red-800'
                  }`}
                >
                  {testResult.ok ? <Check className="h-4 w-4 shrink-0" /> : <X className="h-4 w-4 shrink-0" />}
                  {testResult.ok
                    ? `✓ Token válido para ${testResult.display_phone_number}${testResult.verified_name ? ` (${testResult.verified_name})` : ''}`
                    : testResult.message}
                </div>
              )}

              <div className="flex gap-3">
                <button
                  onClick={() => testMutation.mutate()}
                  disabled={!canTest || testMutation.isPending}
                  className="flex items-center gap-1.5 rounded-lg border border-border px-4 py-2 text-sm font-medium text-foreground hover:bg-muted disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  {testMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Probar conexión
                </button>
                <button
                  onClick={() => saveMutation.mutate()}
                  disabled={!testResult?.ok || saveMutation.isPending}
                  className="flex items-center gap-1.5 rounded-lg bg-brand-500 px-4 py-2 text-sm font-medium text-white hover:bg-brand-600 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  {saveMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Guardar conexión
                </button>
              </div>
              {saveMutation.isError && (
                <p className="text-sm text-red-600">{getApiError(saveMutation.error, 'No se pudo guardar la conexión')}</p>
              )}
            </>
          )}
        </div>
      )}

      {/* Plantillas: cosa técnica de Meta, solo para admins (prueba CityCell
          2026-11-04: el dueño no sabe qué es "reapertura" ni "UTILITY"). */}
      {isConnected && isAdmin && <WhatsappTemplates />}

      {isConnected && isAdmin && (
        <div className="border-t border-border pt-4 space-y-3">
          <h3 className="text-sm font-semibold text-foreground">¿Qué plantilla usar para cada aviso? (opcional)</h3>
          <p className="text-xs text-muted-foreground">
            Elige una de tus plantillas aprobadas (cualquier tipo sirve). Sin esto, los mensajes fuera de la
            ventana de 24h (recordatorios, reapertura de conversación) se degradan a texto plano.
          </p>
          <datalist id="approved-meta-templates">
            {approvedTemplates.map((t) => (
              <option key={t.id || t.name} value={t.name} />
            ))}
          </datalist>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-foreground mb-1">Plantilla de reapertura</label>
              <input
                type="text"
                value={utilityTemplate}
                onChange={(e) => setUtilityTemplate(e.target.value)}
                onBlur={() => templatesMutation.mutate({ utility_template_name: utilityTemplate })}
                list="approved-meta-templates"
                placeholder="Ej: notificacion_informativa"
                className="w-full rounded-lg border border-border bg-background text-foreground px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-foreground mb-1">Plantilla de citas</label>
              <input
                type="text"
                value={apptTemplate}
                onChange={(e) => setApptTemplate(e.target.value)}
                onBlur={() => templatesMutation.mutate({ appointment_template_name: apptTemplate })}
                list="approved-meta-templates"
                placeholder="Ej: recordatorio_cita"
                className="w-full rounded-lg border border-border bg-background text-foreground px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
