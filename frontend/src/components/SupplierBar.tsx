import { useMutation, useQueryClient } from '@tanstack/react-query'
import api from '@/lib/api'

// Spec docs/specs/2026-12-08-contacto-proveedor.md: el dueño marca a su proveedor
// (o alguien personal) y el bot no le contesta ni le manda promos.
export type ContactRole = 'supplier' | 'ask' | null

interface Props {
  contactId: string | null
  role: ContactRole | undefined
}

export default function SupplierBar({ contactId, role }: Props) {
  const qc = useQueryClient()
  const save = useMutation({
    mutationFn: (contact_role: 'supplier' | 'customer') => api.patch(`/contacts/${contactId}`, { contact_role }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['conversation'] })
      qc.invalidateQueries({ queryKey: ['conversations'] })
      qc.invalidateQueries({ queryKey: ['contacts'] })
    },
  })
  if (!contactId) return null
  const btn = 'rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50'

  if (role === 'ask') {
    return (
      <div data-testid="supplier-bar" className="flex flex-wrap items-center gap-2 border-b border-amber-200 bg-amber-50 px-6 py-2.5 text-sm text-amber-800 dark:border-amber-800 dark:bg-amber-900/30 dark:text-amber-200">
        <span className="flex-1">¿Es tu proveedor o alguien personal? El bot no le contestará.</span>
        <button type="button" disabled={save.isPending} onClick={() => save.mutate('supplier')} className={`${btn} bg-amber-600 text-white hover:bg-amber-700`}>
          Sí, no es cliente
        </button>
        <button type="button" disabled={save.isPending} onClick={() => save.mutate('customer')} className={`${btn} border border-amber-300 bg-white text-amber-800 hover:bg-amber-100 dark:bg-transparent dark:text-amber-200`}>
          Es cliente
        </button>
      </div>
    )
  }
  if (role === 'supplier') {
    return (
      <div data-testid="supplier-bar" className="flex flex-wrap items-center gap-2 border-b border-gray-200 bg-gray-50 px-6 py-2.5 text-sm text-gray-700 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-300">
        <span className="flex-1">🚚 Es tu proveedor: el bot no le contesta ni le manda promos.</span>
        <button type="button" disabled={save.isPending} onClick={() => save.mutate('customer')} className={`${btn} border border-gray-300 bg-white text-gray-700 hover:bg-gray-100 dark:bg-transparent dark:text-gray-300`}>
          Es cliente
        </button>
      </div>
    )
  }
  return (
    <div data-testid="supplier-bar" className="flex justify-end border-b border-gray-100 px-6 py-1.5 dark:border-gray-800">
      <button type="button" disabled={save.isPending} onClick={() => save.mutate('supplier')} className="text-xs text-gray-500 hover:text-gray-800 disabled:opacity-50 dark:text-gray-400 dark:hover:text-gray-200">
        🚚 Es mi proveedor
      </button>
    </div>
  )
}

// En Contactos: un toque marca o quita "proveedor" (caso 3).
export function SupplierToggle({ contactId, role, className = '' }: { contactId: string; role: ContactRole | undefined; className?: string }) {
  const qc = useQueryClient()
  const isSupplier = !!role
  const save = useMutation({
    mutationFn: () => api.patch(`/contacts/${contactId}`, { contact_role: isSupplier ? 'customer' : 'supplier' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['contacts'] }),
  })
  const label = isSupplier ? 'Es proveedor: tocar para que vuelva a ser cliente' : 'Marcar como proveedor (el bot no le contesta)'
  return (
    <button type="button" disabled={save.isPending} onClick={() => save.mutate()} title={label} aria-label={label}
      className={`${className} ${isSupplier ? 'opacity-100' : 'opacity-40 grayscale hover:opacity-80'} disabled:opacity-30`}>
      🚚
    </button>
  )
}
