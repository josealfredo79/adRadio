import { Users, Sparkles, MessageCircle } from 'lucide-react'
import RadioSphere3D from '@/components/RadioSphere3D'

const STEPS = [
  {
    n: '01', icon: <Users className="h-6 w-6 text-indigo-400" />,
    title: 'Cuéntale de tu negocio',
    desc: 'Por voz o por escrito: qué vendes, tus precios y tu horario. En unos minutos se arma tu página con su asistente.',
    color: 'from-indigo-500/20 to-indigo-500/5',
  },
  {
    n: '02', icon: <Sparkles className="h-6 w-6 text-purple-400" />,
    title: 'Comparte tu página y tu QR',
    desc: 'Ponla en tu mostrador, tus redes y tu WhatsApp. Tus clientes preguntan ahí y tocan botones en vez de escribir.',
    color: 'from-purple-500/20 to-purple-500/5',
  },
  {
    n: '03', icon: <MessageCircle className="h-6 w-6 text-green-400" />,
    title: 'El asistente atiende',
    desc: 'Contesta, toma pedidos y agenda citas. Si no sabe algo, te pregunta a ti por WhatsApp y, si la guardas, aprende tu respuesta.',
    color: 'from-green-500/20 to-green-500/5',
  },
]

export default function HowItWorksSection() {
  return (
    <section id="como-funciona" className="px-5 py-24 relative overflow-hidden">
      {/* 3D Radio sphere background */}
      <RadioSphere3D />

      <div className="pointer-events-none absolute inset-0 mesh-bg opacity-30 z-0" />
      <div className="relative z-10 mx-auto max-w-5xl">
        <div className="mb-16 text-center">
          <p className="text-indigo-400 font-semibold text-sm uppercase tracking-widest mb-3">Así de fácil</p>
          <h2 className="text-4xl font-black text-white sm:text-5xl">Así funciona</h2>
        </div>
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-3">
          {STEPS.map(s => (
            <div key={s.n} className={`relative glass rounded-3xl p-7 bg-gradient-to-br ${s.color}`}>
              <div className="absolute top-5 right-5 text-5xl font-black text-white/5">{s.n}</div>
              <div className="mb-4 inline-flex h-12 w-12 items-center justify-center rounded-2xl glass">
                {s.icon}
              </div>
              <h3 className="mb-2 text-lg font-bold text-white">{s.title}</h3>
              <p className="text-sm text-gray-400 leading-relaxed">{s.desc}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
