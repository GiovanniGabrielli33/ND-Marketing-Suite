import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  build: {
    rollupOptions: {
      output: {
        // Big libraries in their own files: they change less often than the app
        // code, so the browser keeps them cached between deploys.
        manualChunks: {
          react:    ['react', 'react-dom', 'react-router-dom'],
          query:    ['@tanstack/react-query', 'axios', 'zustand'],
          auth:     ['keycloak-js', '@react-keycloak/web'],
          editor:   ['@tiptap/react', '@tiptap/starter-kit', '@tiptap/extension-link', '@tiptap/extension-image',
                     '@tiptap/extension-placeholder', '@tiptap/extension-character-count'],
          charts:   ['recharts'],
          dnd:      ['@dnd-kit/core', '@dnd-kit/sortable', '@dnd-kit/utilities', '@dnd-kit/modifiers'],
        },
      },
    },
  },
  server: {
    port: 5173,
    // File-change events do not cross the Windows -> Docker bind mount, so poll.
    watch: { usePolling: true, interval: 300 },
    proxy: {
      '/api': {
        target: process.env.VITE_API_URL || 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
