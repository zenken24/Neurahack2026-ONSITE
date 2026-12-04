import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// /api/* -> FastAPI. API_TARGET is set by docker compose; defaults to a local uvicorn.
const target = process.env.API_TARGET || 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: { '/api': { target, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') } },
  },
})
