import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// One domain in production (D26): the built files are served by the FastAPI app, so the
// app calls /api with relative URLs. In dev, Vite proxies /api to the local server.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://localhost:8000' } },
  build: { outDir: 'dist' },
})
