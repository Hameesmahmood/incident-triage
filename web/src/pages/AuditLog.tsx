import { useInfiniteQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { api } from '../api'
import { Empty, ErrorNote, Icon, Loading } from '../components/ui'
import { useHere } from '../queries'
import type { AuditEntry } from '../types'
import { dayAndTime, deed } from '../words'

export default function AuditLog() {
  const { ws } = useHere()
  const log = useInfiniteQuery({
    queryKey: ['audit-log', ws.id],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api<{ entries: AuditEntry[]; next_cursor: number | null }>(`/workspaces/${ws.id}/audit-log${pageParam ? `?cursor=${pageParam}` : ''}`),
    getNextPageParam: (last) => last.next_cursor,
  })
  const rows = log.data?.pages.flatMap((p) => p.entries)
  return (
    <div className="audit">
      <title>Audit log</title>
      <Link className="back" to="../settings">
        <Icon name="back" /> Settings
      </Link>
      <header>
        <h1>Audit log</h1>
        <p className="quiet">Who changed people, access and settings in this workspace.</p>
      </header>
      <ErrorNote error={log.error} retry={() => void log.refetch()} />
      {log.isPending ? (
        <Loading label="Loading the audit log" rows={6} />
      ) : rows?.length ? (
        <table>
          <thead>
            <tr>
              <th>Change</th>
              <th className="number">When (UTC)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.id}>
                <td>
                  <strong>{e.actor ?? 'Someone who has left'}</strong> {deed(e)}
                </td>
                <td className="number">
                  <time dateTime={e.at}>{dayAndTime(e.at)}</time>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : rows ? (
        <Empty title="No changes yet">
          <p>Invites, role changes, connected systems and new settings show up here.</p>
        </Empty>
      ) : null}
      {log.hasNextPage && (
        <div>
          <button type="button" onClick={() => void log.fetchNextPage()} disabled={log.isFetchingNextPage}>
            Show older changes
          </button>
        </div>
      )}
    </div>
  )
}
