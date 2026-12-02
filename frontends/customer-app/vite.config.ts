/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  optimizeDeps: { exclude: ['@python-ee/frontend-kit'] },
  server: {
    port: 5173,
    proxy: {
      '/customer': { target: 'http://localhost:8001', changeOrigin: true },
    },
  },
  test: { environment: 'jsdom', globals: true, passWithNoTests: true },
});
