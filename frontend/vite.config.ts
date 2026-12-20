import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    {
      name: 'mini-landing-texture-cors',
      configureServer(server) {
        server.middlewares.use((request, response, next) => {
          if (request.url?.split('?')[0] === '/vesper-mini/assets/jupiter.png') {
            response.setHeader('Access-Control-Allow-Origin', '*')
          }
          next()
        })
      },
      configurePreviewServer(server) {
        server.middlewares.use((request, response, next) => {
          if (request.url?.split('?')[0] === '/vesper-mini/assets/jupiter.png') {
            response.setHeader('Access-Control-Allow-Origin', '*')
          }
          next()
        })
      },
    },
  ],
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:8001', ws: true },
    },
  },
})
