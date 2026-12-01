import axios from 'axios'
import { getApiError } from '@/lib/api'

/** Error al verificar el código: si no es el correcto (400), qué hacer. */
export function verifyError(err: unknown): string {
  if (axios.isAxiosError(err) && err.response?.status === 400) {
    return 'Ese código no es. Usa el último que te llegó por WhatsApp.'
  }
  return getApiError(err, 'No se pudo verificar el código')
}

/** Los 6 dígitos del código, aunque peguen el mensaje completo de WhatsApp
 * ("Tu código es 123456…"). Tecleado a mano: solo dígitos, máximo 6. */
export function cleanCode(raw: string): string {
  const digits = raw.replace(/\D/g, '')
  if (digits.length > 6) {
    const six = raw.match(/(?<!\d)\d{6}(?!\d)/)
    if (six) return six[0]
  }
  return digits.slice(0, 6)
}
