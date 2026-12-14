import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 产物放在 dist/，由 python -m socgen gui 用标准库提供；base 用相对路径，挂在哪个路径下都能用
export default defineConfig({
  base: './',
  plugins: [react()],
  build: { outDir: 'dist', emptyOutDir: true, sourcemap: false, chunkSizeWarningLimit: 1200 },
  server: { port: 5173, strictPort: false, proxy: { '/api': 'http://127.0.0.1:8765' } },
});
