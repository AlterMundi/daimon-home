/** Real Proyección web mount against the standalone DAC boundary. */
import assert from 'node:assert/strict';
import {createHash, randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {spawn} from 'node:child_process';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {fixtureBeing, openHouse} from './house.mjs';

const checkout = resolve(process.env.PROYECCION_CHECKOUT || '../proyeccion');
const require = createRequire(join(checkout, 'package.json'));
const {chromium} = require('playwright-core');
const {createServer: createVite} = await import(pathToFileURL(require.resolve('vite')));
const scratch = await mkdtemp(join(tmpdir(), 'home-web-test-'));
const tokens = Object.fromEntries(['human', 'daimon', 'reader', 'other'].map(role =>
  [role, randomBytes(32).toString('base64url')]));
const authorization = who => ({Authorization: 'Bearer ' + tokens[who]});
const config = {home: 'pair-home', actors: Object.fromEntries(Object.entries(tokens).map(([name, token]) =>
  [name === 'daimon' ? fixtureBeing : name, {role: name === 'other' ? 'reader' : name,
    sha256: createHash('sha256').update(token).digest('hex')}]))};
let home, web, browser, house;

try {
  const identity = join(scratch, 'identity.json');
  await writeFile(identity, JSON.stringify(config), {mode: 0o600});
  // Announce the kernel-selected address from the same process that owns it.
  home = spawn(process.env.PYTHON || 'python3', ['-u', '-c', [
    'import json,sys',
    'from daimon_home.registry import Registry',
    'from daimon_home.server import load_web, serve',
    'from pathlib import Path',
    'web = load_web(Path(sys.argv[3])) if len(sys.argv) > 3 else None',
    'with serve(Registry(sys.argv[1], json.load(open(sys.argv[2]))), web=web) as server:',
    ' print(server.server_port)',
    ' server.serve_forever()',
  ].join('\n'), join(scratch, 'state.sqlite3'), identity, ...(process.env.HOME_WEB ? [resolve(process.env.HOME_WEB)] : [])], {stdio: ['ignore', 'pipe', 'inherit']});
  const port = await new Promise((accept, reject) => {
    const timer = setTimeout(() => reject(Error('Home did not start')), 5000);
    home.once('exit', code => {clearTimeout(timer); reject(Error('Home exited ' + code))});
    home.stdout.once('data', bytes => {
      clearTimeout(timer);
      accept(Number(String(bytes).trim()));
    });
  });
  assert(port > 0);
  const dac = 'http://127.0.0.1:' + port;
  function getDac(who, path, {signal} = {}) {
    return fetch(dac + '/' + path, {headers: authorization(who), signal: signal || AbortSignal.timeout(5000)});
  }
  if (process.env.HOLODECK_CHECKOUT) {
    house = await openHouse(process.env.HOLODECK_CHECKOUT, join(scratch, 'world'), getDac);
  }
  async function compareHouse(who) {
    if (!house) return;
    const mounted = await house.surface(who);
    const query = new URLSearchParams({ref: 'pair-home',
      catalog: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json'});
    const direct = await (await getDac(who, 'surfaces/publications?' + query)).json();
    const {mount, ...surface} = mounted;
    assert(mount);
    assert.deepEqual(surface, direct);
    return surface;
  }
  const aliases = {'proyeccion/dac-web': join(checkout, 'src/dac-web.js')};
  const roots = [checkout, resolve('tests/browser')];
  const proxy = {'/dac': {target: dac, rewrite: path => path.slice('/dac'.length)}};
  if (house) {
    const source = resolve(process.env.HOLODECK_CHECKOUT);
    roots.push(source);
    aliases['holodeck-house-dac'] = join(source, 'src/house-dac-client.mjs');
    proxy['/holodeck'] = {target: new URL(house.base).origin};
  }
  web = await createVite({
    configFile: false,
    root: resolve('tests/browser'),
    cacheDir: join(scratch, 'vite'),
    resolve: {alias: aliases},
    server: {host: '127.0.0.1', port: 0, strictPort: true, fs: {allow: roots}, proxy},
  });
  await web.listen();
  const origin = 'http://127.0.0.1:' + web.httpServer.address().port;
  browser = await chromium.launch({executablePath: process.env.CHROMIUM || undefined,
    args: ['--no-sandbox'], timeout: 12000});
  async function open(who) {
    const page = await browser.newPage();
    if (process.env.HOME_TEST_VERBOSE) {
      page.on('response', r => {if (r.url().startsWith(origin + '/dac/')) console.error(who, new URL(r.url()).pathname, r.status());});
      page.on('pageerror', e => console.error(who, String(e)));
    }
    await page.route(origin + '/dac/**', route =>
      route.continue({headers: {...route.request().headers(), ...authorization(who)}}));
    await page.goto(process.env.HOME_WEB ? origin + '/dac/' : origin, {waitUntil: 'domcontentloaded'});
    try {
      await page.getByText('Home', {exact: true}).waitFor({timeout: 12000});
    } catch (error) {
      const detail = await page.locator('body').getAttribute('data-error');
      throw new Error('Opening Home failed: ' + (detail || error.message));
    }
    return page;
  }
  const reader = await open('reader');
  const writer = await open('human');
  const other = await open('other');
  async function openHousePanel(who) {
    const page = await browser.newPage();
    const fixtureHeaders = house.headers[who];
    await page.context().addCookies(fixtureHeaders.Cookie.split('; ').map(cookie => {
      const at = cookie.indexOf('=');
      return {name: cookie.slice(0, at), value: cookie.slice(at + 1), url: origin};
    }));
    await page.route(origin + '/holodeck/**', route =>
      route.continue({headers: {...route.request().headers(), origin: fixtureHeaders.Origin}}));
    if (process.env.HOME_TEST_VERBOSE) {
      page.on('pageerror', e => console.error('house', who, String(e)));
      page.on('response', r => {
        if(r.status()>=400 || r.url().includes('/holodeck/api/')) console.error('house', who, new URL(r.url()).pathname, r.status());
      });
    }
    await page.goto(origin + '/house.html', {waitUntil: 'domcontentloaded'});
    try {
      await page.getByText('Home', {exact: true}).waitFor({timeout: 12000});
    } catch (error) {
      throw new Error('Opening house failed: ' + (await page.getByRole('status').textContent() || error.message));
    }
    return page;
  }
  const houseReader = house && await openHousePanel('reader');
  const houseOther = house && await openHousePanel('other');
  async function action(name, key, args) {
    const base = await fetch(dac + '/resources/pair-home', {headers: authorization('daimon')});
    const {revision} = await base.json();
    const sent = await fetch(dac + '/actions/' + name, {method: 'POST',
      headers: {...authorization('daimon'), 'Content-Type': 'application/json'},
      body: JSON.stringify({target: 'pair-home', expectedRevision: revision, idempotencyKey: key, args})});
    assert.equal(sent.status, 200);
    return sent.json();
  }
  async function publishFromGateway() {
    const config = join(scratch, 'daimon-gateway-binding.json');
    const receipt = join(scratch, 'daimon-gateway-receipt.json');
    const dependencies = ['GATEWAY_CHECKOUT', 'GATEWAY_BINARY', 'CODEX_BINARY'];
    assert(dependencies.every(key => process.env[key]), 'Gateway fixture requires a checkout and both binaries');
    await writeFile(config, JSON.stringify({schema: 'dm.home-dac-publisher/v1', base: dac, home: 'pair-home',
      actor: fixtureBeing, token: tokens.daimon}), {mode: 0o600});
    const fixture = spawn(process.env.PYTHON || 'python3', ['-B', 'tests/gateway_publish.py',
      ...dependencies.map(key => resolve(process.env[key])), config, receipt],
    {stdio: ['ignore', 'inherit', 'inherit'], signal: AbortSignal.timeout(60_000)});
    assert.deepEqual(await once(fixture, 'exit'), [0, null]);
    return JSON.parse(await readFile(receipt, 'utf8'));
  }
  const receipt = process.env.GATEWAY_CHECKOUT
    ? await publishFromGateway()
    : await action('home.publish', 'from-daimon', {title: 'Synthetic publication',
      kind: 'note', content: 'The same publication', readers: ['reader']});
  const exactPublication = await getDac('human', 'resources/' + encodeURIComponent(receipt.result.ref));
  assert.equal(exactPublication.status, 200);
  assert.equal((await exactPublication.json()).data.author, fixtureBeing);
  for (const page of [reader, writer, houseReader].filter(Boolean)) {
    try {
      await page.getByText('Synthetic publication', {exact: true}).waitFor({timeout: 8000});
    } catch (error) {
      const detail = await page.locator('body').getAttribute('data-error');
      throw new Error('Publication refresh failed: ' + (detail || error.message));
    }
  }
  assert.equal(await other.getByText('Synthetic publication', {exact: true}).count(), 0);
  if (house) {
    assert.equal(await houseOther.getByText('Synthetic publication', {exact: true}).count(), 0);
    assert.match(JSON.stringify(await compareHouse('reader')), /Synthetic publication/);
    assert.doesNotMatch(JSON.stringify(await compareHouse('other')), /Synthetic publication/);
  }
  await writer.getByRole('textbox', {name: 'Title'}).fill('From the web');
  await writer.getByRole('textbox', {name: 'Note'}).fill('Written by the human');
  await writer.getByRole('button', {name: 'Publish to the pair'}).click();
  await writer.getByText('From the web', {exact: true}).waitFor({timeout: 8000});
  assert.equal(await reader.getByText('From the web', {exact: true}).count(), 0);
  await action('home.set-readers', 'remove-reader', {publication: receipt.result.ref, readers: []});
  await reader.getByText('Synthetic publication', {exact: true}).waitFor({state: 'hidden', timeout: 8000});
  assert.equal(await writer.getByText('Synthetic publication', {exact: true}).count(), 1);
  if (house) {
    await houseReader.getByText('Synthetic publication', {exact: true}).waitFor({state: 'hidden', timeout: 8000});
    assert.doesNotMatch(JSON.stringify(await compareHouse('reader')), /Synthetic publication/);
  }
  assert.equal(await writer.locator('body').getAttribute('data-error'), null);
  console.log('Real Proyección browser: own DAC write, reader visibility, and revocation passed.');
  if (house) console.log('Holodeck house mount and web use the same authorized A2UI snapshot.');
} finally {
  await browser?.close();
  await house?.close();
  await web?.close();
  if (home && home.exitCode === null && !home.signalCode) {
    const exited = once(home, 'exit');
    home.kill();
    await exited;
  }
  await rm(scratch, {recursive: true, force: true});
}
