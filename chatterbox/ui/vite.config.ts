import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Dev server proxies API + WebSocket to the engine so `npm run dev` works beside `chatterbox --headless`.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8711',
      '/ws': { target: 'ws://127.0.0.1:8711', ws: true },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
    // Two pages: the app (index.html) and the OBS overlay (overlay.html, plain TS, no React).
    rollupOptions: { input: { main: 'index.html', overlay: 'overlay.html' } },
  },
})
