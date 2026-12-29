import { Link, Navigate, type RouteObject } from 'react-router'
import { Invite, NewWorkspace, SignIn, SignUp } from './pages/Account'
import Accuracy from './pages/Accuracy'
import AuditLog from './pages/AuditLog'
import Incident, { Findings } from './pages/Incident'
import Incidents from './pages/Incidents'
import Lab from './pages/Lab'
import Logs from './pages/Logs'
import Settings from './pages/Settings'
import Shell, { Home, SignedIn } from './pages/Shell'
import Trace from './pages/Trace'

const missing = (
  <main className="alone">
    <h1>There’s no page here</h1>
    <Link to="/">Go to your incidents</Link>
  </main>
)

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
      {
        element: <SignedIn />,
        children: [
          { path: '/', element: <Home /> },
          { path: '/new', element: <NewWorkspace /> },
          { path: '/invite', element: <Invite /> },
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
      { path: '*', element: missing },
    ],
  },
]
