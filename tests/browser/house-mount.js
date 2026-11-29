import {HouseDacPanel} from 'holodeck-house-dac';

const base = '/holodeck/api/';
async function api(path, body, {signal} = {}) {
  const response = await fetch(base + path, {signal, cache: 'no-store',
    ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})});
  if (!response.ok) throw Object.assign(new Error('House request denied'), {httpStatus: response.status});
  return response.json();
}
const panel = new HouseDacPanel(document, api, base + 'space/home/events');
panel.open();
window.addEventListener('pagehide', () => panel.close(), {once: true});
