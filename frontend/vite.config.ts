import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

declare const process: any;

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  let backendTarget =
    env.VITE_BACKEND_URL || env.VITE_API_URL || env.VITE_API_BASE_URL || 'http://127.0.0.1:8001';
  backendTarget = backendTarget.trim().replace(/\/+$/, '');
  if (backendTarget.endsWith(':8000') || backendTarget.endsWith(':11434')) {
    backendTarget = 'http://127.0.0.1:8001';
  }

  const proxyErrorHandler = (proxy: any) => {
    proxy.on('error', (_err: any, _req: any, res: any) => {
      if (res && !res.headersSent && typeof res.writeHead === 'function') {
        res.writeHead(503, { 'Content-Type': 'application/json' });
        res.end(
          JSON.stringify({
            error:
              'SLOKern backend control-plane is unreachable. Ensure the backend server is running on port 8001.',
            code: 'BACKEND_UNREACHABLE',
            target: backendTarget,
          })
        );
      }
    });
  };

  const proxyConfig = {
    target: backendTarget,
    changeOrigin: true,
    secure: false,
    ws: true,
    configure: (proxy: any, _options: any) => {
      proxyErrorHandler(proxy);
    },
  };

  return {
    plugins: [react()],
    server: {
      host: '0.0.0.0',
      port: 5173,
      proxy: {
        '/api': proxyConfig,
      },
    },
    preview: {
      host: '0.0.0.0',
      port: 5173,
      proxy: {
        '/api': proxyConfig,
      },
    },
  };
});
