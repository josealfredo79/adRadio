import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SupplierBar, { SupplierToggle, type ContactRole } from '@/components/SupplierBar'
import api from '@/lib/api'

// docs/specs/2026-12-08-contacto-proveedor.md, casos 2, 3 y 5.
vi.mock('@/lib/api', () => ({ default: { patch: vi.fn(() => Promise.resolve({ data: {} })) } }))
const patch = vi.mocked(api.patch)

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

beforeEach(() => patch.mockClear())

describe('SupplierBar (Inbox)', () => {
  it('caso 2: un cliente se marca como proveedor con un toque', async () => {
    wrap(<SupplierBar contactId="c1" role={null} />)
    fireEvent.click(screen.getByRole('button', { name: /Es mi proveedor/ }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/contacts/c1', { contact_role: 'supplier' }))
  })

  it('caso 2: un proveedor vuelve a ser cliente', async () => {
    wrap(<SupplierBar contactId="c1" role="supplier" />)
    expect(screen.getByText(/el bot no le contesta/)).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'Es cliente' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/contacts/c1', { contact_role: 'customer' }))
  })

  it.each([
    ['Sí, no es cliente', 'supplier'],
    ['Es cliente', 'customer'],
  ])('caso 5: "por confirmar" pregunta y "%s" guarda %s', async (label, value) => {
    wrap(<SupplierBar contactId="c1" role="ask" />)
    expect(screen.getByText(/¿Es tu proveedor o alguien personal\?/)).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: label }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/contacts/c1', { contact_role: value }))
  })
})

describe('SupplierToggle (Contactos)', () => {
  it.each<[ContactRole, string]>([
    [null, 'supplier'],
    ['supplier', 'customer'],
    ['ask', 'customer'],
  ])('caso 3: con %s el botón guarda %s', async (role, value) => {
    wrap(<SupplierToggle contactId="c9" role={role} />)
    fireEvent.click(screen.getByRole('button'))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/contacts/c9', { contact_role: value }))
  })
})
