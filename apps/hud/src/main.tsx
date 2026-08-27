import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './styles/globals.css';

// Surface renderer failures in the Electron main-process log
window.addEventListener('error', (e) => {
  console.error(`[renderer] error: ${e.message} @ ${e.filename}:${e.lineno}`);
});
window.addEventListener('unhandledrejection', (e) => {
  console.error(`[renderer] unhandledrejection: ${String(e.reason)}`);
});

const rootEl = document.getElementById('root');
if (!rootEl) {
  console.error('[renderer] #root element not found');
} else {
  console.log('[renderer] mounting JARVIS app');
  createRoot(rootEl).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
  console.log('[renderer] render called');
}
