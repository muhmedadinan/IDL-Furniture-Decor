import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

const LOCALHOST_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]'])

export function validateApiBaseUrl(rawValue, { mode = 'production' } = {}) {
  const isProduction = mode === 'production'
  const value = typeof rawValue === 'string' ? rawValue.trim() : ''

  if (!value) {
    if (isProduction) {
      throw new Error('VITE_API_BASE_URL must be configured for production builds.')
    }
    return ''
  }

  let parsed
  try {
    parsed = new URL(value)
  } catch {
    throw new Error('VITE_API_BASE_URL must be a valid absolute URL.')
  }

  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error(
      'VITE_API_BASE_URL must not contain credentials, query parameters, or fragments.',
    )
  }

  if (isProduction) {
    if (parsed.protocol !== 'https:') {
      throw new Error('VITE_API_BASE_URL must use HTTPS for production builds.')
    }
    return value
  }

  if (parsed.protocol === 'https:') return value
  if (parsed.protocol === 'http:' && LOCALHOST_HOSTS.has(parsed.hostname)) return value

  throw new Error(
    'VITE_API_BASE_URL must use HTTPS or a localhost HTTP URL in development.',
  )
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const envDir = fileURLToPath(new URL('.', import.meta.url))
  const env = loadEnv(mode, envDir, 'VITE_')
  validateApiBaseUrl(env.VITE_API_BASE_URL, { mode })

  return {
    plugins: [react()],
  }
})
