import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

/**
 * The build lands in ../frontend/dist, which is exactly where the
 * Python server looks for it. That keeps one origin for the API and
 * the dashboard, so there is no CORS boundary and no second dev
 * server in production.
 *
 * In development the proxy forwards /api to the Python process, so
 * the same relative URLs work in both modes.
 */
export default defineConfig({
  plugins: [react()],
  base: './',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    assetsDir: 'assets',
    sourcemap: false,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});
