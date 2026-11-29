import {mountDacWeb} from 'proyeccion/dac-web';

const view = mountDacWeb({
  viewport: document.querySelector('main'),
  base: new URL('/dac/', location.origin),
  ref: 'pair-home',
  surface: 'publications',
  onError: error => {
    document.body.dataset.error = error.message;
  },
});
await view.ready;
window.addEventListener('pagehide', () => view.dispose(), {once: true});
