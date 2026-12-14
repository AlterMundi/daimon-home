// Home web entrance: the Home's Basic Catalog surfaces rendered in document flow.
//
// The surface is the same A2UI projection Holodeck mounts; here it is laid out as
// an ordinary scrollable page (no 3D viewport), so it scrolls on phones and in the
// Telegram WebView. Renderer, catalog validation and the protocol session come
// from Proyección; this module only owns flow layout, navigation and transport.
import '@a2ui/lit';
import {renderMarkdown} from '@a2ui/markdown-it';
import {Context} from '@a2ui/web_core/catalogs/basic/v1';
import {ContextProvider} from '@lit/context';
import {basicCatalog, createProtocol} from 'proyeccion/protocol.js';
import {prepareBrowserCatalog} from 'proyeccion/browser-catalog.js';
import {installSurfaceValidation} from 'proyeccion/surface-validation.js';

const OPEN_TOPIC = 'home.open-topic';
const CLOSE_TOPIC = 'home.close-topic';
const base = new URL('./', location.href);
const main = document.querySelector('main');
const status = document.querySelector('[role=status]');
const abort = new AbortController();
let home;
let actions = new Set();
let current;    // {key, revision, messages, protocol, panel, surfaceId}
let updates = Promise.resolve();
const returnScroll = new Map();

function say(text) {
  status.textContent = text;
  status.hidden = !text;
}

function unavailable(error) {
  document.body.dataset.error = String(error?.message || error)
    + (error?.detail ? ' ' + JSON.stringify(error.detail).slice(0, 400) : '');
  say([401, 403].includes(error?.status)
    ? 'Tu sesión actual no tiene acceso a este Home.'
    : 'Home no está disponible en este momento.');
}

async function read(url, options = {}) {
  const response = await fetch(url, {
    credentials: 'same-origin', redirect: 'error', cache: 'no-store', signal: abort.signal, ...options,
  });
  if (!response.ok) throw Object.assign(new Error('Home request was rejected'), {status: response.status});
  return response.json();
}

function topicKey() {
  const match = /^#tema\/(-?\d{1,20}-\d{1,20})$/.exec(location.hash);
  return match ? match[1] : null;
}

// A local layout decision: how many card columns this screen holds.
const wide = matchMedia('(min-width: 1024px)');
const medium = matchMedia('(min-width: 680px)');
const columns = () => (wide.matches ? 3 : medium.matches ? 2 : 1);

function surfaceUrl(topic) {
  const query = new URLSearchParams({ref: home, catalog: basicCatalog.id});
  if (topic) query.set('topic', topic);
  if (columns() > 1) query.set('columns', String(columns()));
  return new URL((topic ? 'surfaces/topic?' : 'surfaces/publications?') + query, base);
}

const hasUserGesture = () => navigator.userActivation?.isActive ?? true;

function markdownProvider(view) {
  // Keep the upstream sanitizer; flatten links and images like Proyección does.
  new ContextProvider(view, {context: Context.markdown, initialValue: async (value, options) => {
    const template = document.createElement('template');
    template.innerHTML = await renderMarkdown(value, options);
    for (const link of template.content.querySelectorAll('a')) link.replaceWith(...link.childNodes);
    for (const image of template.content.querySelectorAll('img')) image.replaceWith(image.alt);
    return template.innerHTML;
  }});
}

async function mount(snapshot, key) {
  const create = snapshot.messages[0]?.createSurface;
  if (create?.catalogId !== basicCatalog.id || typeof create.surfaceId !== 'string') {
    throw new TypeError('Expected a Basic Catalog surface');
  }
  const panel = document.createElement('div');
  panel.className = 'home-surface';
  panel.hidden = true;
  let created;
  let fault;
  const protocol = createProtocol({
    send(envelope) {
      // Ingress validation failures are reported on the wire as error envelopes.
      if (envelope.error) {
        fault ??= Object.assign(new Error(envelope.error.message || 'Invalid Home surface'), {detail: envelope.error});
        return;
      }
      return send(envelope, protocol);
    },
    catalogs: [prepareBrowserCatalog(basicCatalog, hasUserGesture)],
    onTransportError(error) { fault = error; },
    onSurfaceCreated(surface) {
      const view = document.createElement('a2ui-surface');
      installSurfaceValidation(view);
      markdownProvider(view);
      panel.append(view);
      created = {view, surface};
    },
  });
  main.append(panel);
  await protocol.receiveBatch(snapshot.messages, {strictCatalog: true});
  if (fault) throw fault;
  if (!created || !protocol.hasSurface(create.surfaceId)) throw new TypeError('The surface could not be mounted');
  created.view.surface = created.surface;
  await created.view.updateComplete;
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  // Swap only after the new surface rendered, so a refresh never jumps the page.
  const previous = current;
  panel.hidden = false;
  if (previous) {
    previous.panel.remove();
    previous.protocol.dispose();
  }
  current = {key, revision: snapshot.revision, messages: JSON.stringify(snapshot.messages), protocol, panel,
    surfaceId: create.surfaceId};
}

function editing() {
  let active = document.activeElement;
  while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
  return active?.tagName === 'INPUT' || active?.tagName === 'TEXTAREA';
}

function refresh({navigated = false, background = false} = {}) {
  updates = updates.then(async () => {
    if (abort.signal.aborted) return;
    const key = topicKey();
    const snapshot = await read(surfaceUrl(key));
    if (snapshot.ref !== home || typeof snapshot.revision !== 'string' || !Array.isArray(snapshot.messages)) {
      throw new TypeError('Invalid Home surface snapshot');
    }
    // A background refresh never replaces the surface under a draft being typed:
    // it records the newer revision and remounts once the field loses focus.
    if (background && editing() && current?.key === key) {
      current.latestRevision = snapshot.revision;
      document.addEventListener('focusout', () => setTimeout(() => {
        if (!editing()) void refresh({background: true});
      }, 300), {once: true});
      return;
    }
    const messages = JSON.stringify(snapshot.messages);
    if (current && current.key === key && current.messages === messages) {
      // Same view at a newer revision: actions must name the revision just read.
      current.revision = snapshot.revision;
      delete current.latestRevision;
      return;
    }
    await mount(snapshot, key);
    say('');
    if (navigated) {
      window.scrollTo(0, key ? 0 : returnScroll.get('home') ?? 0);
      document.querySelector('h1, [role=heading]')?.focus?.();
      document.title = key ? 'Home · Tema' : 'Home';
    }
  }).catch(error => {
    if (!abort.signal.aborted) unavailable(error);
  });
  return updates;
}

async function send(envelope, protocol) {
  const event = envelope.action;
  if (!current || protocol !== current.protocol || !event || event.surfaceId !== current.surfaceId) return;
  const args = event.context?.args;
  if (event.name === OPEN_TOPIC && typeof args?.topic === 'string') {
    returnScroll.set('home', window.scrollY);
    location.hash = 'tema/' + args.topic;  // the browser (and Telegram) back button returns here
    return;
  }
  if (event.name === CLOSE_TOPIC) {
    if (history.length > 1 && returnScroll.has('home')) history.back();
    else location.hash = '';
    return;
  }
  if (!actions.has(event.name) || !args || typeof args !== 'object' || Array.isArray(args)) return;
  try {
    const result = await read(new URL('actions/' + encodeURIComponent(event.name), base), {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({target: home, expectedRevision: current.latestRevision ?? current.revision,
        idempotencyKey: crypto.randomUUID(), args}),
    });
    if (result.ok !== true || typeof result.revision !== 'string') throw new TypeError('Invalid receipt');
    await refresh();
  } catch (error) {
    if (abort.signal.aborted) return;
    if ([401, 403, 409].includes(error.status)) await refresh();
    unavailable(error);
  }
}

try {
  const self = await read(new URL('access/self', base));
  home = self.home;
  const manifest = await read(new URL('daimon-app.json', base));
  if (manifest.dac !== '0' || !manifest.projections?.surface?.some(item =>
    item.id === 'publications' && item.catalogs.includes(basicCatalog.id))) {
    throw new TypeError('The app does not advertise the Home surface');
  }
  actions = new Set(manifest.actions.map(item => item.name));
  window.addEventListener('hashchange', () => void refresh({navigated: true}));
  for (const query of [wide, medium]) query.addEventListener('change', () => void refresh({background: true}));
  const source = new EventSource(new URL('events?' + new URLSearchParams({ref: home}), base));
  source.addEventListener('revision', event => {
    try {
      if (JSON.parse(event.data).ref === home) void refresh({background: true});
    } catch (error) { unavailable(error); }
  });
  source.addEventListener('error', () => void refresh({background: true}));
  window.addEventListener('pagehide', () => { abort.abort(); source.close(); }, {once: true});
  await refresh({navigated: Boolean(topicKey())});
} catch (error) {
  unavailable(error);
}
