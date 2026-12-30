import { Navigate, type RouteObject } from 'react-router'
import { Invite, NewWorkspace, Reset, SignIn, SignUp } from './pages/Account'
import Accuracy from './pages/Accuracy'
import Admin, { History, Overview } from './pages/Admin'
import { AdminUser, AdminUsers } from './pages/AdminUsers'
import { AdminWorkspace, AdminWorkspaces } from './pages/AdminWorkspaces'
import AuditLog from './pages/AuditLog'
import Incident, { Findings } from './pages/Incident'
import Incidents from './pages/Incidents'
import Lab from './pages/Lab'
import Logs from './pages/Logs'
import Settings from './pages/Settings'
import Shell, { Home, Missing, SignedIn } from './pages/Shell'
import Trace from './pages/Trace'

const broken = (
  <main className="alone">
    <h1>Something went wrong on this page</h1>
    <p>Reloading usually helps. Nothing you saved is lost.</p>
    <a href="/">Go to your incidents</a>
  </main>
)

export const routes: RouteObject[] = [
  {
    errorElement: broken,
    children: [
      { path: '/signin', element: <SignIn /> },
      { path: '/signup', element: <SignUp /> },
      { path: '/reset', element: <Reset /> },
      {
        element: <SignedIn />,
        children: [
          { path: '/', element: <Home /> },
          { path: '/new', element: <NewWorkspace /> },
          { path: '/invite', element: <Invite /> },
          {
            path: '/admin',
            element: <Admin />,
            children: [
              { index: true, element: <Overview /> },
              { path: 'users', element: <AdminUsers /> },
              { path: 'users/:id', element: <AdminUser /> },
              { path: 'workspaces', element: <AdminWorkspaces /> },
              { path: 'workspaces/:id', element: <AdminWorkspace /> },
              { path: 'history', element: <History /> },
              { path: '*', element: <Missing /> },
            ],
          },
          {
            path: '/w/:ws',
            element: <Shell />,
            children: [
              { index: true, element: <Navigate to="incidents" replace /> },
              { path: 'incidents', element: <Incidents /> },
              {
                path: 'incidents/:id',
                element: <Incident />,
                children: [
                  { index: true, element: <Findings /> },
                  { path: 'logs', element: <Logs /> },
                  { path: 'traces/:trace', element: <Trace /> },
                ],
              },
              { path: 'lab', element: <Lab /> },
              { path: 'accuracy', element: <Accuracy /> },
              { path: 'settings', element: <Settings /> },
              { path: 'settings/audit-log', element: <AuditLog /> },
            ],
          },
        ],
      },
      { path: '*', element: <Missing /> },
    ],
  },
]
