import { useState, useRef, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import api, { getAccessToken } from '@/lib/api'
import { MessageSquare, User, Clock, Flame, Thermometer, Snowflake, CheckCircle, X, FileText, Search, Send, Bot, BotOff, Globe, Check, CheckCheck, AlertCircle } from 'lucide-react'
import { formatDate } from '@/lib/utils'
import { cn } from '@/lib/utils'
import SEO from '@/components/SEO'
import LearnCard from '@/components/LearnCard'
import SupplierBar, { type ContactRole } from '@/components/SupplierBar'
import { plainChatText, renderChatText } from '@/lib/chatText'

// Detect and render WhatsApp media stored as [media:type]url
function isSafeUrl(url: string): boolean {
  try {
    const parsed = new URL(url)
    return ['https:', 'http:'].includes(parsed.protocol)
  } catch {
    return false
  }
}

function MediaMessage({ content }: { content: string }) {
  const match = content.match(/^\[media:([^\]]+)\](.+)$/)
  if (!match) return <span className="whitespace-pre-wrap">{renderChatText(content)}</span>

  const [, mimeType, url] = match
  if (!isSafeUrl(url)) {
    return <span className="text-xs text-red-500">[Enlace no seguro oculto]</span>
  }
  if (mimeType.startsWith('image/')) {
    return (
      <a href={url} target="_blank" rel="noopener noreferrer">
        <img src={url} alt="Imagen adjunta" className="max-w-[220px] rounded-lg border border-gray-200" />
      </a>
    )
  }
  if (mimeType.startsWith('audio/') || url.endsWith('.ogg') || url.endsWith('.mp3')) {
    return <audio controls src={url} className="max-w-[260px]" />
  }
  if (mimeType.startsWith('video/')) {
    return <video controls src={url} className="max-w-[260px] rounded-lg" />
  }
  // Fallback: document link
  return (
    <a href={url} target="_blank" rel="noopener noreferrer"
      className="flex items-center gap-1.5 text-brand-600 underline text-xs">
      <FileText className="h-4 w-4" />
      Archivo adjunto ({mimeType})
    </a>
  )
}

interface ConvContact {
  id: string | null
  name: string
  phone: string | null
  engagement_score: number
  contact_role?: ContactRole
}

interface ConvSummary {
  id: string
  status: 'active' | 'escalated' | 'closed'
  lead_score: 'hot' | 'warm' | 'cold' | null
  tags: string[]
  last_activity: string
  message_count: number
  last_message: { role: string; content: string } | null
  contact: ConvContact
}

interface ConvDetail extends ConvSummary {
  // channel "web" = chat del portal del cliente; sender "owner" = tú desde aquí.
  // unanswered: "??" que el bot dejó pasar a propósito (ya venía contestando).
  // delivery: lo que Meta reportó de una respuesta por WhatsApp (las palomitas).
  messages: {
    role: string
    content: string
    channel?: string
    sender?: string
    unanswered?: boolean
    delivery?: 'queued' | 'sent' | 'delivered' | 'read' | 'failed'
  }[]
  active_closer_offer: { code: string; expires_at: string } | null
}

// Las palomitas de WhatsApp, con palabra para que no haya que adivinar.
const DELIVERY = {
  queued: { icon: Clock, label: 'Enviando…', color: 'text-gray-400' },
  sent: { icon: Check, label: 'Enviado', color: 'text-gray-400' },
  delivered: { icon: CheckCheck, label: 'Entregado', color: 'text-gray-400' },
  read: { icon: CheckCheck, label: 'Leído', color: 'text-sky-500' },
  failed: { icon: AlertCircle, label: 'No le llegó', color: 'text-red-500' },
}

function DeliveryTicks({ status }: { status: keyof typeof DELIVERY }) {
  const d = DELIVERY[status]
  if (!d) return null
  const Icon = d.icon
  return (
    <p className={cn('mt-0.5 flex items-center gap-1 text-[11px]', d.color)} title={`WhatsApp: ${d.label}`}>
      <Icon className="h-3.5 w-3.5" />
      {d.label}
    </p>
  )
}

const LEAD_ICON = {
  hot: { icon: Flame, color: 'text-red-500', label: 'Caliente' },
  warm: { icon: Thermometer, color: 'text-orange-400', label: 'Tibio' },
  cold: { icon: Snowflake, color: 'text-blue-400', label: 'Frío' },
}

const STATUS_STYLE = {
  active: 'bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-400',
  escalated: 'bg-orange-100 text-orange-700 dark:bg-orange-900/40 dark:text-orange-400',
  closed: 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-500',
}

const STATUS_LABEL = {
  active: 'Activa',
  escalated: 'Escalada',
  closed: 'Cerrada',
}

export default function InboxPage() {
  const qc = useQueryClient()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  // ?buscar=<teléfono>: la liga que manda el chat de IaRadio ("¿quién es?")
  // abre directo la plática de ese cliente, esté activa, escalada o cerrada.
  const [params] = useSearchParams()
  const deepSearch = params.get('buscar')
  const deepOpened = useRef(false)
  const [statusFilter, setStatusFilter] = useState<string>(deepSearch ? '' : 'active')
  const [leadScoreFilter, setLeadScoreFilter] = useState<string>('')
  const [planRequestFilter, setPlanRequestFilter] = useState(false)
  const [search, setSearch] = useState(deepSearch ?? '')
  const [replyText, setReplyText] = useState('')
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const selectedIdRef = useRef<string | null>(null)
  selectedIdRef.current = selectedId

  const { data: conversations, isLoading } = useQuery<ConvSummary[]>({
    queryKey: ['conversations', statusFilter, planRequestFilter],
    queryFn: () =>
      api.get('/conversations', {
        params: {
          status: statusFilter || undefined,
          page_size: 50,
          has_plan_request: planRequestFilter || undefined,
        },
      }).then((r) => r.data),
    refetchInterval: 30_000,
  })

  const { data: detail } = useQuery<ConvDetail>({
    queryKey: ['conversation', selectedId],
    queryFn: () => api.get(`/conversations/${selectedId}`).then((r) => r.data),
    enabled: !!selectedId,
    // SSE below keeps this fresh in real time; polling is just the fallback
    // if the stream drops (native EventSource auto-reconnects on its own).
    refetchInterval: selectedId ? 10_000 : false,
  })

  // Real-time updates via SSE. EventSource can't set an Authorization header,
  // so the access token travels as a query param (see get_current_user_sse
  // on the backend — scoped to this one endpoint, never used for JSON APIs).
  useEffect(() => {
    const token = getAccessToken()
    if (!token) return

    const base = import.meta.env.VITE_API_URL ?? ''
    const url = `${base}/api/v1/conversations/events?token=${encodeURIComponent(token)}`
    const source = new EventSource(url)

    source.onmessage = (event) => {
      let payload: { type?: string; contact_id?: string } = {}
      try {
        payload = JSON.parse(event.data)
      } catch {
        return
      }
      if (payload.type !== 'message' && payload.type !== 'status') return

      qc.invalidateQueries({ queryKey: ['conversations'] })
      if (selectedIdRef.current) {
        qc.invalidateQueries({ queryKey: ['conversation', selectedIdRef.current] })
      }
    }

    return () => source.close()
    // Intentionally NOT depending on selectedId — selectedIdRef keeps the
    // handler current without tearing down/reopening the SSE connection
    // every time the agent switches conversations.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qc])

  const filtered = conversations?.filter((c) => {
    if (leadScoreFilter && c.lead_score !== leadScoreFilter) return false
    if (!search.trim()) return true
    const q = search.toLowerCase()
    return c.contact.name.toLowerCase().includes(q) || (c.contact.phone ?? '').toLowerCase().includes(q)
  })

  useEffect(() => {
    if (!deepSearch || deepOpened.current || !filtered) return
    deepOpened.current = true
    if (filtered.length === 1) setSelectedId(filtered[0].id)
  }, [deepSearch, filtered])

  const statusMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api.patch(`/conversations/${id}/status`, { status }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['conversations'] })
      qc.invalidateQueries({ queryKey: ['conversation', selectedId] })
    },
  })

  // Por dónde salió tu última respuesta: por la web es gratis; por WhatsApp la cobra Meta.
  const [sentVia, setSentVia] = useState<'web' | 'whatsapp' | null>(null)
  // Tu última respuesta: si le sirve al bot, sale la tarjeta para que la aprenda.
  const [learnFrom, setLearnFrom] = useState<{ conversationId: string; msgId: string } | null>(null)
  useEffect(() => {
    setSentVia(null)
    setLearnFrom(null)
  }, [selectedId])
  const replyMutation = useMutation({
    mutationFn: (text: string) =>
      api
        .post(`/conversations/${selectedId}/reply`, { text })
        .then((r) => r.data as { channel?: 'web' | 'whatsapp'; msg_id?: string }),
    onSuccess: (out) => {
      setSentVia(out.channel ?? 'whatsapp')
      if (out.msg_id && selectedId) setLearnFrom({ conversationId: selectedId, msgId: out.msg_id })
      setReplyText('')
      qc.invalidateQueries({ queryKey: ['conversation', selectedId] })
      qc.invalidateQueries({ queryKey: ['conversations', statusFilter] })
    },
  })

  const leadScoreMutation = useMutation({
    mutationFn: ({ id, lead_score }: { id: string; lead_score: string | null }) =>
      api.patch(`/conversations/${id}/lead-score`, { lead_score }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['conversations'] })
      qc.invalidateQueries({ queryKey: ['conversation', selectedId] })
    },
  })

  // Auto-scroll to bottom when messages update
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [detail?.messages])

  const handleSend = () => {
    const text = replyText.trim()
    if (!text || replyMutation.isPending) return
    replyMutation.mutate(text)
  }

  return (
    <>
      <SEO title="Bandeja de entrada" description="Panel de control de IaRadio." noIndex />
      <div className="flex h-full gap-0 -m-6 overflow-hidden">
      {/* Left panel — conversation list */}
      <div className="flex w-80 flex-shrink-0 flex-col border-r border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-950">
        <div className="border-b border-gray-100 px-4 py-4 dark:border-gray-800">
          <h1 className="text-lg font-bold text-gray-900 dark:text-gray-100">Inbox</h1>
          <div className="mt-3 relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
            <input
              type="text"
              placeholder="Buscar por nombre o teléfono…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full rounded-lg border border-gray-200 bg-gray-50 py-1.5 pl-8 pr-3 text-xs text-gray-700 placeholder-gray-400 focus:border-brand-400 focus:outline-none focus:ring-1 focus:ring-brand-400 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
            />
          </div>
          <div className="mt-2 flex gap-1.5">
            {(['active', 'escalated', 'closed', ''] as const).map((s) => (
              <button
                key={s}
                onClick={() => { setStatusFilter(s); setSelectedId(null) }}
                className={cn(
                  'rounded-full px-3 py-1 text-xs font-medium transition-colors',
                  statusFilter === s
                    ? 'bg-brand-500 text-white'
                    : 'bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-400 dark:hover:bg-gray-700'
                )}
              >
                {s === '' ? 'Todas' : STATUS_LABEL[s as keyof typeof STATUS_LABEL]}
              </button>
            ))}
          </div>
          <div className="mt-2 flex gap-1.5">
            {([{ v: '', l: 'Todos' }, { v: 'hot', l: '🔥 Caliente' }, { v: 'warm', l: '🌡️ Tibio' }, { v: 'cold', l: '❄️ Frío' }] as const).map((opt) => (
              <button
                key={opt.v}
                onClick={() => setLeadScoreFilter(opt.v)}
                className={cn(
                  'rounded-full px-2.5 py-1 text-xs font-medium transition-colors',
                  leadScoreFilter === opt.v
                    ? opt.v === 'hot' && 'bg-red-100 text-red-600 dark:bg-red-900/40 dark:text-red-400'
                    || opt.v === 'warm' && 'bg-orange-100 text-orange-600 dark:bg-orange-900/40 dark:text-orange-400'
                    || opt.v === 'cold' && 'bg-blue-100 text-blue-600 dark:bg-blue-900/40 dark:text-blue-400'
                    || 'bg-gray-200 text-gray-700 dark:bg-gray-700 dark:text-gray-300'
                    : 'bg-gray-50 text-gray-500 hover:bg-gray-100 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-gray-800'
                )}
              >
                {opt.l}
              </button>
            ))}
          </div>
          <div className="mt-2">
            <button
              onClick={() => { setPlanRequestFilter(!planRequestFilter); setSelectedId(null) }}
              className={cn(
                'w-full rounded-lg px-3 py-1.5 text-xs font-medium transition-colors',
                planRequestFilter
                  ? 'bg-rose-100 text-rose-700 ring-1 ring-rose-300 dark:bg-rose-900/40 dark:text-rose-300 dark:ring-rose-700'
                  : 'bg-gray-50 text-gray-500 hover:bg-gray-100 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-gray-800'
              )}
            >
              💳 {planRequestFilter ? 'Mostrando solicitudes de plan' : 'Mostrar solo solicitudes de plan'}
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto">
          {isLoading ? (
            <div className="space-y-2 p-4">
              {Array.from({ length: 5 }).map((_, i) => (
                <div key={i} className="h-16 rounded-lg bg-gray-100 animate-pulse dark:bg-gray-800" />
              ))}
            </div>
          ) : !filtered?.length ? (
            <div className="flex flex-col items-center justify-center py-16 text-gray-400">
              <MessageSquare className="mb-3 h-10 w-10" />
              <p className="text-sm">{search ? 'Sin resultados' : 'Sin conversaciones'}</p>
            </div>
          ) : (
            filtered.map((conv) => {
              const lead = conv.lead_score ? LEAD_ICON[conv.lead_score] : null
              const LeadIcon = lead?.icon
              return (
                <button
                  key={conv.id}
                  onClick={() => setSelectedId(conv.id)}
                  className={cn(
                    'w-full border-b border-gray-50 px-4 py-3 text-left transition-colors hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-900',
                    selectedId === conv.id && 'bg-brand-50 border-l-2 border-l-brand-500 dark:bg-brand-950/30'
                  )}
                >
                  <div className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5 truncate text-sm font-medium text-gray-900 dark:text-gray-100">
                      <User className="h-3.5 w-3.5 flex-shrink-0 text-gray-400" />
                      {conv.contact.name}
                    </span>
                    {LeadIcon && (
                      <LeadIcon className={cn('h-3.5 w-3.5 flex-shrink-0', lead?.color)} />
                    )}
                  </div>
                  {conv.last_message && (
                    <p className="mt-0.5 truncate text-xs text-gray-500 dark:text-gray-400">
                      {conv.last_message.role === 'assistant' ? '🤖 ' : '👤 '}
                      {conv.last_message.content.startsWith('[media:')
                        ? '📎 Archivo adjunto'
                        : plainChatText(conv.last_message.content)}
                    </p>
                  )}
                  <div className="mt-1 flex items-center gap-2">
                    <span className={cn('rounded-full px-2 py-0.5 text-[10px] font-medium', STATUS_STYLE[conv.status])}>
                      {STATUS_LABEL[conv.status]}
                    </span>
                    <span className="flex items-center gap-1 text-[10px] text-gray-400">
                      <Clock className="h-3 w-3" />
                      {formatDate(conv.last_activity)}
                    </span>
                  </div>
                </button>
              )
            })
          )}
        </div>
      </div>

      {/* Right panel — conversation detail */}
      <div className="flex flex-1 flex-col bg-gray-50 dark:bg-gray-950">
        {!selectedId ? (
          <div className="flex h-full flex-col items-center justify-center text-gray-400">
            <MessageSquare className="mb-3 h-12 w-12" />
            <p className="text-sm">Selecciona una conversación</p>
          </div>
        ) : !detail ? (
          <div className="flex h-full items-center justify-center">
            <div className="h-8 w-8 animate-spin rounded-full border-2 border-brand-500 border-t-transparent" />
          </div>
        ) : (
          <>
            {/* Header */}
            <div className="flex items-center justify-between border-b border-gray-200 bg-white px-6 py-4 dark:border-gray-800 dark:bg-gray-950">
              <div>
                <div className="flex items-center gap-2">
                  <p className="font-semibold text-gray-900 dark:text-gray-100">{detail.contact.name}</p>
                  {detail.status === 'escalated' && (
                    <span className="flex items-center gap-1 rounded-full bg-orange-100 px-2 py-0.5 text-[10px] font-medium text-orange-600 dark:bg-orange-900/40 dark:text-orange-400">
                      <BotOff className="h-3 w-3" /> Bot pausado
                    </span>
                  )}
                  {detail.active_closer_offer && (
                    <span className="flex items-center gap-1 rounded-full bg-orange-100 px-2 py-0.5 text-[10px] font-medium text-orange-600 dark:bg-orange-900/40 dark:text-orange-400">
                      🔥 Oferta activa · vence{' '}
                      {new Date(detail.active_closer_offer.expires_at).toLocaleTimeString('es-MX', {
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </span>
                  )}
                </div>
                <p className="text-xs text-gray-500 dark:text-gray-400">{detail.contact.phone}</p>
              </div>
              <div className="flex items-center gap-2">
                <select
                  value={detail.lead_score || ''}
                  onChange={(e) => leadScoreMutation.mutate({ id: detail.id, lead_score: e.target.value || null })}
                  className={cn(
                    'rounded-lg border px-2 py-1.5 text-xs font-medium transition-colors',
                    detail.lead_score === 'hot' && 'border-red-200 bg-red-50 text-red-600 dark:border-red-800 dark:bg-red-900/30 dark:text-red-400',
                    detail.lead_score === 'warm' && 'border-orange-200 bg-orange-50 text-orange-600 dark:border-orange-800 dark:bg-orange-900/30 dark:text-orange-400',
                    detail.lead_score === 'cold' && 'border-blue-200 bg-blue-50 text-blue-600 dark:border-blue-800 dark:bg-blue-900/30 dark:text-blue-400',
                    !detail.lead_score && 'border-gray-200 bg-white text-gray-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400'
                  )}
                >
                  <option value="">Sin calificar</option>
                  <option value="hot">🔥 Caliente</option>
                  <option value="warm">🌡️ Tibio</option>
                  <option value="cold">❄️ Frío</option>
                </select>
                {detail.status !== 'escalated' && (
                  <button
                    onClick={() => statusMutation.mutate({ id: detail.id, status: 'escalated' })}
                    className="flex items-center gap-1.5 rounded-lg border border-orange-200 bg-orange-50 px-3 py-1.5 text-xs font-medium text-orange-600 hover:bg-orange-100 transition-colors dark:border-orange-800 dark:bg-orange-900/30 dark:text-orange-400 dark:hover:bg-orange-900/50"
                    title="Pausar bot y tomar el control manual"
                  >
                    <BotOff className="h-3.5 w-3.5" />
                    Pausar bot
                  </button>
                )}
                {detail.status === 'escalated' && (
                  <button
                    onClick={() => statusMutation.mutate({ id: detail.id, status: 'active' })}
                    className="flex items-center gap-1.5 rounded-lg border border-green-200 bg-green-50 px-3 py-1.5 text-xs font-medium text-green-600 hover:bg-green-100 transition-colors dark:border-green-800 dark:bg-green-900/30 dark:text-green-400 dark:hover:bg-green-900/50"
                    title="Reactivar el bot para responder automáticamente"
                  >
                    <Bot className="h-3.5 w-3.5" />
                    Reactivar bot
                  </button>
                )}
                {detail.status !== 'closed' && (
                  <button
                    onClick={() => statusMutation.mutate({ id: detail.id, status: 'closed' })}
                    className="flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 transition-colors dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-gray-800"
                  >
                    <CheckCircle className="h-3.5 w-3.5" />
                    Cerrar
                  </button>
                )}
                <button
                  onClick={() => setSelectedId(null)}
                  className="rounded-lg p-1.5 text-gray-400 hover:bg-gray-100 transition-colors dark:hover:bg-gray-800"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <SupplierBar contactId={detail.contact.id} role={detail.contact.contact_role} />

            {/* Messages */}
            <div className="flex-1 space-y-3 overflow-y-auto px-6 py-5">
              {!detail.messages.length ? (
                <p className="text-center text-sm text-gray-400">Sin mensajes registrados</p>
              ) : (
                detail.messages.map((msg, i) => (
                  <div
                    key={i}
                    className={cn(
                      'flex',
                      msg.role === 'assistant' ? 'justify-start' : 'justify-end'
                    )}
                  >
                    <div className="max-w-[70%]">
                      {msg.unanswered && (
                        <p className="mb-0.5 text-right text-[11px] text-gray-400">Sin respuesta del bot</p>
                      )}
                      {(msg.channel === 'web' || msg.sender === 'owner') && (
                        <p
                          className={cn(
                            'mb-0.5 flex items-center gap-1 text-[11px] text-gray-400',
                            msg.role === 'assistant' ? 'justify-start' : 'justify-end'
                          )}
                        >
                          {msg.channel === 'web' && <Globe className="h-3 w-3" />}
                          {msg.sender === 'owner' ? 'Tú' : msg.role === 'assistant' ? 'Bot' : 'Cliente'}
                          {msg.channel === 'web' ? ' · por la web' : msg.channel === 'app' ? ' · desde tu celular' : ' · por WhatsApp'}
                        </p>
                      )}
                      <div
                        className={cn(
                          'rounded-2xl px-4 py-2.5 text-sm',
                          msg.role === 'assistant'
                            ? 'rounded-tl-sm bg-white text-gray-800 shadow-sm dark:bg-gray-800 dark:text-gray-200'
                            : msg.unanswered
                              ? 'rounded-tr-sm bg-brand-500/60 text-white'
                              : 'rounded-tr-sm bg-brand-500 text-white'
                        )}
                      >
                        <MediaMessage content={msg.content} />
                      </div>
                      {msg.delivery && <DeliveryTicks status={msg.delivery} />}
                    </div>
                  </div>
                ))
              )}
              <div ref={messagesEndRef} />
            </div>

            {learnFrom && learnFrom.conversationId === selectedId && (
              <LearnCard key={learnFrom.msgId} conversationId={learnFrom.conversationId} msgId={learnFrom.msgId} />
            )}

            {/* Reply input */}
            {detail.status !== 'closed' && (
              <div className="border-t border-gray-200 bg-white px-4 py-3 dark:border-gray-800 dark:bg-gray-950">
                <div className="flex items-end gap-2">
                  <textarea
                    value={replyText}
                    onChange={(e) => setReplyText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault()
                        handleSend()
                      }
                    }}
                    placeholder="Escribe un mensaje… (Enter para enviar, Shift+Enter para nueva línea)"
                    rows={2}
                    className="flex-1 resize-none rounded-xl border border-gray-200 bg-gray-50 px-3 py-2 text-sm text-gray-800 placeholder-gray-400 focus:border-brand-400 focus:outline-none focus:ring-1 focus:ring-brand-400 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
                  />
                  <button
                    onClick={handleSend}
                    disabled={!replyText.trim() || replyMutation.isPending}
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-white hover:bg-brand-600 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                  >
                    {replyMutation.isPending
                      ? <span className="h-4 w-4 animate-spin rounded-full border-2 border-white border-t-transparent" />
                      : <Send className="h-4 w-4" />}
                  </button>
                </div>
                {replyMutation.isError && (
                  <p className="mt-1 text-xs text-red-500">Error al enviar. Intenta de nuevo.</p>
                )}
                {sentVia && !replyMutation.isError && (
                  <p className="mt-1 text-xs text-gray-400">
                    {sentVia === 'web'
                      ? '✓ Le llegó por la web — gratis, sin WhatsApp.'
                      : '✓ Enviado por WhatsApp.'}
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
    </>
  )
}
