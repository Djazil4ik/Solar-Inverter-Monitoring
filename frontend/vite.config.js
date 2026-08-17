// vite.config.js
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://backend:8001",
        changeOrigin: true,
      },
      "/ws": {
        target: "ws://backend:8001",
        ws: true,
        changeOrigin: true,
      },
    },
    allowedHosts: [
      ".ngrok-free.app",
      ".example.com", // Matches example.com and all subdomains
      "192.168.31.82", // Matches the specific IP address
    ],
  },
});
