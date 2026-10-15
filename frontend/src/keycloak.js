/**
 * Keycloak instance — configured once, shared across the app.
 *
 * Environment variables (set in .env or docker-compose):
 *   VITE_KEYCLOAK_URL          e.g. http://localhost:8080, or "/" for same origin
 *   VITE_KEYCLOAK_REALM        e.g. nd-marketing
 *   VITE_KEYCLOAK_CLIENT_ID    e.g. nd-frontend
 */
import Keycloak from 'keycloak-js'

// A relative value ("/") means "same origin": the public build is served behind
// a gateway that also proxies Keycloak, so it works on whatever domain it runs.
const rawUrl = import.meta.env.VITE_KEYCLOAK_URL || 'http://localhost:8080'
const keycloakUrl = rawUrl.startsWith('/')
  ? `${window.location.origin}${rawUrl === '/' ? '' : rawUrl.replace(/\/$/, '')}`
  : rawUrl

const keycloak = new Keycloak({
  url:      keycloakUrl,
  realm:    import.meta.env.VITE_KEYCLOAK_REALM    || 'nd-marketing',
  clientId: import.meta.env.VITE_KEYCLOAK_CLIENT_ID || 'nd-frontend',
})

export default keycloak
