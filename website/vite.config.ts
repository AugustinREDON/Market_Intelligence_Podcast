import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: './',
  plugins: [react()],
  server: {
    proxy: {
      '/content': {
        target: 'https://marketintelligencepodcast.com',
        changeOrigin: true,
      },
    },
  },
  build: { outDir: 'dist', sourcemap: false, target: 'es2020' },
});