import ReactDOM from 'react-dom/client'
import App from './App'
import './index.css'

// NOTE: <React.StrictMode> is intentionally not used. In development it mounts
// components twice, and @react-keycloak/web (class component calling
// keycloak.init() in componentDidMount) then throws "A 'Keycloak' instance can
// only be initialized once", which unmounts the whole app (blank page).
ReactDOM.createRoot(document.getElementById('root')).render(<App />)
