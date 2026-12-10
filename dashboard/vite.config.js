
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const currentDir = dirname(fileURLToPath(import.meta.url))

export default defineConfig({
  plugins: [react()],

  resolve: {
    alias: [
      {
        find: /^assert$/,
        replacement: resolve(
          currentDir,
          'node_modules/assert/build/assert.js'
        ),
      },
    ],
  },

  define: {
    'process.env': JSON.stringify({}),
    process: JSON.stringify({ env: {} }),
  },

  optimizeDeps: {
    include: ['assert', 'process'],
  },
})
