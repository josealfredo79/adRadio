import { useState, useRef } from 'react'
import { ChevronDown } from 'lucide-react'

const FAQ_ITEMS = [
  { q: '¿Necesito saber programar?', a: 'No. Si sabes mandar un WhatsApp, sabes usar IaRadio. Todo está diseñado para dueños de negocio, no para ingenieros.' },
  { q: '¿Cómo aprende el bot sobre mi negocio?', a: 'Le cuentas de tu negocio por voz o por escrito y cargas tu catálogo con precios (desde el plan Negocio también puedes subir documentos). El bot contesta solo con esa información; si no sabe algo, te pregunta a ti por WhatsApp y aprende tu respuesta.' },
  { q: '¿El número de WhatsApp es el mío?', a: 'Arrancas sin conectar nada: tu bot atiende desde el primer día en tu página y tu cartel QR. Cuando quieras, te ayudamos a conectar tu propio número de WhatsApp; tus llaves de acceso se guardan cifradas.' },
  { q: '¿Qué pasa si me quedo sin mensajes?', a: 'Tu bot no se apaga: sigue contestando en modo económico. Puedes comprar 500 conversaciones más por $149 o escribirnos para cambiar de plan. Tus contactos y tu información se quedan igual.' },
  { q: '¿Puedo cancelar en cualquier momento?', a: 'Sí, sin penalizaciones ni contratos. Cancelas desde la pantalla de Planes y tu plan sigue activo hasta el final del mes pagado.' },
  { q: '¿Funciona para cualquier tipo de negocio?', a: 'Sí. Restaurantes, farmacias, estéticas, tiendas de ropa, clínicas, servicios profesionales... cualquier negocio que use WhatsApp para comunicarse con clientes.' },
  { q: '¿En qué países funciona?', a: 'Por ahora atendemos negocios en México y cobramos en pesos.' },
  { q: '¿Están seguros mis datos?', a: 'Sí. Todos los datos se almacenan cifrados en servidores en EE.UU. (Neon PostgreSQL). Nunca vendemos ni compartimos tus contactos. Cumplimos con buenas prácticas de seguridad (HTTPS, JWT, bcrypt).' },
]

function FaqItem({ q, a, isOpen, onToggle }: { q: string; a: string; isOpen: boolean; onToggle: () => void }) {
  const contentRef = useRef<HTMLDivElement>(null)

  return (
    <div className="border-b border-white/10 py-5">
      <button
        className="flex w-full items-center justify-between gap-4 text-left group"
        onClick={onToggle}
        aria-expanded={isOpen}
      >
        <span className="font-semibold text-white group-hover:text-indigo-300 transition-colors">{q}</span>
        <ChevronDown
          className={`h-4 w-4 text-indigo-400 shrink-0 transition-transform duration-300 ${isOpen ? 'rotate-180' : ''}`}
        />
      </button>
      <div
        ref={contentRef}
        className="overflow-hidden transition-all duration-300 ease-in-out"
        style={{
          maxHeight: isOpen ? `${contentRef.current?.scrollHeight ?? 200}px` : '0px',
          opacity: isOpen ? 1 : 0,
        }}
      >
        <p className="mt-3 text-sm text-gray-400 leading-relaxed">{a}</p>
      </div>
    </div>
  )
}

export default function FaqSection() {
  const [openItems, setOpenItems] = useState<Set<number>>(new Set([0]))

  const toggle = (i: number) => {
    setOpenItems(prev => {
      const next = new Set(prev)
      if (next.has(i)) next.delete(i)
      else next.add(i)
      return next
    })
  }

  return (
    <section id="faq" className="px-5 py-24 relative overflow-hidden">
      <div className="pointer-events-none absolute inset-0 mesh-bg opacity-15" />
      <div className="mx-auto max-w-2xl">
        <div className="mb-12 text-center">
          <p className="text-indigo-400 font-semibold text-sm uppercase tracking-widest mb-3">FAQ</p>
          <h2 className="text-4xl font-black text-white">Preguntas frecuentes</h2>
          <p className="mt-3 text-sm text-gray-500">¿No encuentras tu respuesta? Escríbenos por WhatsApp.</p>
        </div>
        <div className="glass rounded-3xl px-8 py-2">
          {FAQ_ITEMS.map((item, i) => (
            <FaqItem
              key={item.q}
              q={item.q}
              a={item.a}
              isOpen={openItems.has(i)}
              onToggle={() => toggle(i)}
            />
          ))}
        </div>
      </div>
    </section>
  )
}
