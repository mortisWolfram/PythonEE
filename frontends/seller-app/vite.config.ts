/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  optimizeDeps: { exclude: ['@python-ee/frontend-kit'] },
  server: {
    port: 5174,
    strictPort: true,
    proxy: {
      '/seller': { target: 'http://localhost:8002', changeOrigin: true },
    },
  },
  test: { environment: 'jsdom', globals: true, passWithNoTests: true },
});
