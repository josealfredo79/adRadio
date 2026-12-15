import { Link } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import SEO from '@/components/SEO'
import BrandMark from '@/components/BrandMark'

export default function PrivacyPage() {
  return (
    <>
      <SEO title="Aviso de Privacidad" description="Aviso de privacidad de IaRadio." />
      <div className="min-h-screen bg-[#06060f] text-gray-300 font-sans p-5 sm:p-10">
      <div className="mx-auto max-w-4xl">
        <Link to="/" className="inline-flex items-center gap-2 text-sm text-indigo-400 hover:text-indigo-300 mb-8 transition-colors">
          <ArrowLeft className="h-4 w-4" /> Volver al inicio
        </Link>
        <div className="glass rounded-3xl p-8 sm:p-12 border border-white/10 bg-white/5 backdrop-blur-xl">
          <div className="flex items-center gap-3 mb-10 pb-10 border-b border-white/10">
            <BrandMark className="h-12 w-12 drop-shadow-md" />
            <h1 className="text-3xl font-black text-white">Política de Privacidad</h1>
          </div>
          
          <div className="space-y-8 text-sm leading-relaxed">
            <section>
              <h2 className="text-xl font-bold text-white mb-3">1. Información que recopilamos</h2>
              <p>Recopilamos información cuando te registras en IaRadio, creas una suscripción o usas nuestros servicios. Esto incluye:</p>
              <ul className="list-disc pl-5 mt-2 space-y-1 text-gray-400">
                <li>Información de la cuenta (nombre, correo electrónico, nombre de la empresa).</li>
                <li>Tu número de WhatsApp, para darte acceso con un código y avisarte de lo que pasa en tu negocio (pedidos, citas, preguntas de tus clientes y el estado de tu cuenta).</li>
                <li>Datos de facturación (procesados de forma segura por Stripe; IaRadio no almacena números de tarjetas de crédito).</li>
                <li>Información de uso de la plataforma.</li>
              </ul>
            </section>
            
            <section>
              <h2 className="text-xl font-bold text-white mb-3">2. Base de Datos de tus Clientes (Procesamiento de Datos)</h2>
              <p>Como usuario de IaRadio, subirás contactos (números de teléfono y nombres) de tus propios clientes. En este contexto, IaRadio actúa exclusivamente como "Procesador de Datos" y tú eres el "Controlador de Datos".</p>
              <ul className="list-disc pl-5 mt-2 space-y-1 text-gray-400">
                <li>Garantizamos que la base de datos que subes es privada y tuya.</li>
                <li>IaRadio no venderá, alquilará ni utilizará los contactos de tus clientes para fines ajenos a tu cuenta.</li>
                <li>Es tu responsabilidad legal asegurar que has obtenido dichos datos de manera lícita y con el consentimiento necesario.</li>
              </ul>
            </section>

            <section>
              <h2 className="text-xl font-bold text-white mb-3">3. Uso de la Información</h2>
              <p>Utilizamos la información recopilada para:</p>
              <ul className="list-disc pl-5 mt-2 space-y-1 text-gray-400">
                <li>Proveer y mantener nuestro servicio.</li>
                <li>Procesar tus pagos y gestionar tu suscripción.</li>
                <li>Enviar avisos técnicos, actualizaciones de seguridad y soporte.</li>
                <li>Mandarte novedades y promociones de IaRadio por WhatsApp, solo si nos dijiste que sí (casilla al registrarte, el interruptor de Configuración o el botón «Sí, avísame»). Máximo una por semana; puedes dejar de recibirlas cuando quieras con el botón «Ya no quiero», escribiendo BAJA o en Configuración.</li>
              </ul>
            </section>
            
            <section>
              <h2 className="text-xl font-bold text-white mb-3">4. Compartir con Terceros</h2>
              <p>No compartimos tu información personal con terceros, excepto con proveedores de servicios necesarios para el funcionamiento de la plataforma (como Stripe para pagos, Cloudflare para almacenamiento, Meta (WhatsApp Cloud API) para mensajería, y servicios de IA para contestar, buscar en tu información y generar audios: Groq, Cloudflare, Google Gemini, Mistral, OpenRouter, Anthropic, Voyage AI, Microsoft (voz) y Fish Audio). Estos proveedores están sujetos a estrictas obligaciones de confidencialidad.</p>
            </section>

            {/* Requisito de Google para verificar el permiso calendar.events (uso limitado). */}
            <section id="google-calendar">
              <h2 className="text-xl font-bold text-white mb-3">4.1 Google Calendar</h2>
              <p>Si conectas tu cuenta de Google, IaRadio pide solo el permiso para administrar eventos de tu calendario (calendar.events). Lo usamos únicamente para crear, actualizar y borrar en tu Google Calendar las citas que tus clientes agendan, cambian o cancelan en IaRadio. No leemos tus otros eventos, no vendemos ni compartimos esos datos, no los usamos para publicidad ni para entrenar modelos de IA, y nadie de nuestro equipo los revisa salvo que tú lo pidas para darte soporte o lo exija la ley.</p>
              <p className="mt-3">El uso y la transferencia de la información recibida de las API de Google se apegan a la <a href="https://developers.google.com/terms/api-services-user-data-policy" target="_blank" rel="noreferrer" className="underline">Política de datos de usuario de los servicios de API de Google</a>, incluidos los requisitos de Uso limitado. Puedes desconectar Google cuando quieras desde Citas en tu panel o desde <a href="https://myaccount.google.com/permissions" target="_blank" rel="noreferrer" className="underline">myaccount.google.com/permissions</a>; al hacerlo borramos el acceso guardado.</p>
            </section>

            <section>
              <h2 className="text-xl font-bold text-white mb-3">5. Seguridad de los Datos</h2>
              <p>Implementamos medidas de seguridad estándar de la industria (como encriptación de contraseñas usando bcrypt y conexiones seguras HTTPS) para proteger tu información y la de tus clientes contra acceso no autorizado, alteración o destrucción.</p>
            </section>

            <section>
              <h2 className="text-xl font-bold text-white mb-3">6. Eliminación de Datos</h2>
              <p>Puedes solicitar la eliminación de tu cuenta y de todos los datos asociados, incluida la conexión con WhatsApp Business. Consulta las instrucciones en <Link to="/data-deletion" className="text-indigo-400 underline">Eliminación de datos</Link>.</p>
            </section>

            <p className="pt-8 text-xs text-gray-500 border-t border-white/10">Responsable: Jose Alfredo Roman Cruz (IaRadio), Callejón del Bohemio No. 8A, Depto. 7 Altos, Col. Ricardo Flores Magón, Heroica Ciudad de Tlaxiaco, Oaxaca, C.P. 69800. Contacto: iaradio@iaradio.online.<br />
              Última actualización: 14 de diciembre de 2026</p>
          </div>
        </div>
      </div>
    </div>
    </>
  )
}
