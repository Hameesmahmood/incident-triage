import { useQuery } from '@tanstack/react-query'
import { api } from './api'

type Me = { user: { name: string }; workspaces: { id: string; name: string; role: string }[] }

// Placeholder until the app's screens are designed; it proves the proxy, cookies and API work together.
export default function App() {
  const me = useQuery({ queryKey: ['me'], queryFn: () => api<Me>('/me'), retry: false })
  if (me.isPending) return null
  return <main>{me.data ? `Signed in as ${me.data.user.name}` : 'Not signed in'}</main>
}
