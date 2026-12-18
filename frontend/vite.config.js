
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

function forwardOriginalProtocol(proxy) {
  const forwardHeaders = (proxyReq, req) => {
    const forwardedProto = req.headers['x-forwarded-proto']
    const cfVisitor = req.headers['cf-visitor']

    if (forwardedProto) {
      proxyReq.setHeader('x-forwarded-proto', forwardedProto)
    } else if (cfVisitor) {
      proxyReq.setHeader('cf-visitor', cfVisitor)
    } else {
      proxyReq.setHeader('x-forwarded-proto', 'http')
    }
  }

  proxy.on('proxyReq', forwardHeaders)
  proxy.on('proxyReqWs', forwardHeaders)
}

export default defineConfig({
  plugins: [react()],

  server: {
    allowedHosts: [
      'synopsis-referenced-hotel-familiar.trycloudflare.com'
    ],

    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        configure: forwardOriginalProtocol
      },

      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
        configure: forwardOriginalProtocol
      }
    }
  }
})
