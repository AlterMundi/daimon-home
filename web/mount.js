import {mountDacWeb} from 'proyeccion/dac-web';

const base = new URL('./', location.href);
const status = document.querySelector('[role=status]');
function unavailable(error) {
  status.textContent = [401, 403].includes(error?.status)
    ? 'Tu sesión actual no tiene acceso a este Home.'
    : 'Home no está disponible en este momento.';
  status.hidden = false;
}
try {
  const response = await fetch(new URL('access/self', base), {
    credentials: 'same-origin', cache: 'no-store', redirect: 'error',
  });
  if (!response.ok) throw Object.assign(new Error('Home unavailable'), {status: response.status});
  const {home} = await response.json();
  const view = mountDacWeb({
    viewport: document.querySelector('main'), base, ref: home, surface: 'publications',
    onError: unavailable,
  });
  status.hidden = true;
  window.addEventListener('pagehide', () => view.dispose(), {once: true});
  await view.ready;
} catch (error) {
  unavailable(error);
}
