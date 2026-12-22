import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// O build vai direto para app/static, que o FastAPI serve em /static. O Databricks App
// não precisa de Node: o bundle já sobe pronto.
export default defineConfig({
  plugins: [react()],
  base: '/static/',
  build: { outDir: '../app/static', emptyOutDir: true, chunkSizeWarningLimit: 1200 },
  server: { proxy: { '/api': 'http://localhost:8765' } },
})
