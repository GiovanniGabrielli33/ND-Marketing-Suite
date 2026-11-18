/**
 * App.jsx — Root component.
 * Sets up React Query, Keycloak provider, router, and toast notifications.
 */
import { lazy } from 'react'
import { ReactKeycloakProvider } from '@react-keycloak/web'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { Toaster } from 'react-hot-toast'

import keycloak             from '@/keycloak'
import useAuthStore         from '@/store/authStore'
import Layout               from '@/components/layout/Layout'
import { FullPageSpinner }  from '@/components/ui/Spinner'
import ErrorBoundary        from '@/components/ErrorBoundary'

// Pages — loaded on demand (code splitting): the first load only downloads the
// shell, each page is fetched when it is opened.
const Dashboard            = lazy(() => import('@/pages/Dashboard'))
const BookList             = lazy(() => import('@/pages/books/BookList'))
const BookWorkflow         = lazy(() => import('@/pages/books/BookWorkflow'))
const BookEditor           = lazy(() => import('@/pages/books/BookEditor'))
const ProposalList         = lazy(() => import('@/pages/proposals/ProposalList'))
const CustomerList         = lazy(() => import('@/pages/customers/CustomerList'))
const Reports              = lazy(() => import('@/pages/reports/Reports'))
const Settings             = lazy(() => import('@/pages/settings/Settings'))
const Chat                 = lazy(() => import('@/pages/chat/Chat'))
const AssetList            = lazy(() => import('@/pages/assets/AssetList'))
const TemplateList         = lazy(() => import('@/pages/templates/TemplateList'))
const CampaignList         = lazy(() => import('@/pages/campaigns/CampaignList'))
const CampaignDetail       = lazy(() => import('@/pages/campaigns/CampaignDetail'))
const PublicationList      = lazy(() => import('@/pages/publications/PublicationList'))
const PublicationDetail    = lazy(() => import('@/pages/publications/PublicationDetail'))
const LibraryPage          = lazy(() => import('@/pages/library/LibraryPage'))
const Analytics            = lazy(() => import('@/pages/analytics/Analytics'))
const ReviewQueue          = lazy(() => import('@/pages/reviews/ReviewQueue'))
const Orchestration        = lazy(() => import('@/pages/orchestration/Orchestration'))
const RunDetail            = lazy(() => import('@/pages/orchestration/RunDetail'))

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 30_000,
      refetchOnWindowFocus: false,
    },
  },
})

function AuthGate({ children }) {
  const { isLoading } = useAuthStore()
  if (isLoading) return <FullPageSpinner />
  return children
}

export default function App() {
  const { setAuthenticated, setUnauthenticated } = useAuthStore()

  const onKeycloakEvent = (event) => {
    if (event === 'onAuthSuccess')  setAuthenticated(keycloak)
    if (event === 'onAuthLogout' || event === 'onAuthError') setUnauthenticated()
    if (event === 'onTokenExpired') keycloak.updateToken(30).catch(() => keycloak.login())
  }

  const onKeycloakTokens = ({ token }) => {
    if (token) setAuthenticated(keycloak)
  }

  return (
    <ErrorBoundary fullPage>
    <ReactKeycloakProvider
      authClient={keycloak}
      initOptions={{ onLoad: 'login-required', checkLoginIframe: false, pkceMethod: 'S256' }}
      onEvent={onKeycloakEvent}
      onTokens={onKeycloakTokens}
    >
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AuthGate>
            <Routes>
              {/* Protected app routes wrapped in persistent layout */}
              <Route element={<Layout />}>
                <Route index element={<Navigate to="/dashboard" replace />} />

                {/* Dashboard */}
                <Route path="/dashboard"            element={<Dashboard />} />

                {/* Books */}
                <Route path="/books"                element={<BookList />} />
                <Route path="/books/new"            element={<BookWorkflow />} />
                <Route path="/books/:id/edit"       element={<BookWorkflow />} />
                <Route path="/books/:id/editor"     element={<BookEditor />} />

                {/* Proposals */}
                <Route path="/proposals"            element={<ProposalList />} />

                {/* Customers */}
                <Route path="/customers"            element={<CustomerList />} />

                {/* Campaigns (RF-MKT-12) */}
                <Route path="/campaigns"            element={<CampaignList />} />
                <Route path="/campaigns/:id"        element={<CampaignDetail />} />

                {/* Publications (RF-MKT-08) */}
                <Route path="/publications"         element={<PublicationList />} />
                <Route path="/publications/:id"     element={<PublicationDetail />} />

                {/* Content analytics (RF-MKT-11) */}
                <Route path="/analytics"            element={<Analytics />} />
                <Route path="/reviews"              element={<ReviewQueue />} />
                <Route path="/orchestration"        element={<Orchestration />} />
                <Route path="/orchestration/:id"    element={<RunDetail />} />

                {/* Marketing Assets */}
                <Route path="/library"              element={<LibraryPage />} />
                <Route path="/assets"               element={<AssetList />} />

                {/* Templates */}
                <Route path="/templates"            element={<TemplateList />} />

                {/* Reports */}
                <Route path="/reports"              element={<Reports />} />

                {/* Settings */}
                <Route path="/settings"             element={<Settings />} />

                {/* AI Chat */}
                <Route path="/chat"                 element={<Chat />} />

                {/* 404 */}
                <Route path="*" element={
                  <div className="p-8 text-center text-slate-400">
                    <h2 className="text-xl font-semibold mb-2">404</h2>
                    <p>Página no encontrada</p>
                  </div>
                } />
              </Route>
            </Routes>
          </AuthGate>
        </BrowserRouter>

        {/* Global toast notifications */}
        <Toaster
          position="top-right"
          toastOptions={{
            duration: 4000,
            style: { fontSize: '14px' },
            success: { iconTheme: { primary: '#10B981', secondary: '#fff' } },
            error:   { iconTheme: { primary: '#EF4444', secondary: '#fff' } },
          }}
        />
      </QueryClientProvider>
    </ReactKeycloakProvider>
    </ErrorBoundary>
  )
}
