/** Real Proyección web mount against the standalone DAC boundary. */
import assert from 'node:assert/strict';
import {createHash, randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {spawn} from 'node:child_process';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const checkout = resolve(process.env.PROYECCION_CHECKOUT || '../proyeccion');
const require = createRequire(join(checkout, 'package.json'));
const {chromium} = require('playwright-core');
const {createServer: createVite} = await import(pathToFileURL(require.resolve('vite')));
const scratch = await mkdtemp(join(tmpdir(), 'home-web-test-'));
const tokens = Object.fromEntries(['human', 'daimon', 'reader', 'other'].map(role =>
  [role, randomBytes(32).toString('base64url')]));
const authorization = who => ({Authorization: 'Bearer ' + tokens[who]});
const config = {home: 'pair-home', actors: Object.fromEntries(Object.entries(tokens).map(([name, token]) =>
  [name, {role: name === 'other' ? 'reader' : name,
    sha256: createHash('sha256').update(token).digest('hex')}]))};
let home, web, browser;

try {
  const identity = join(scratch, 'identity.json');
  await writeFile(identity, JSON.stringify(config), {mode: 0o600});
  // Announce the kernel-selected address from the same process that owns it.
  home = spawn(process.env.PYTHON || 'python3', ['-u', '-c', [
    'import json,sys',
    'from daimon_home.registry import Registry',
    'from daimon_home.server import serve',
    'with serve(Registry(sys.argv[1], json.load(open(sys.argv[2])))) as server:',
    ' print(server.server_port)',
    ' server.serve_forever()',
  ].join('\n'), join(scratch, 'state.sqlite3'), identity], {stdio: ['ignore', 'pipe', 'inherit']});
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
  web = await createVite({
    configFile: false,
    root: resolve('tests/browser'),
    cacheDir: join(scratch, 'vite'),
    resolve: {alias: {'proyeccion/dac-web': join(checkout, 'src/dac-web.js')}},
    server: {host: '127.0.0.1', port: 0, strictPort: true, fs: {allow: [checkout, resolve('tests/browser')]},
      proxy: {'/dac': {target: dac, rewrite: path => path.slice('/dac'.length)}}},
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
    await page.goto(origin, {waitUntil: 'domcontentloaded'});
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
  async function action(name, key, args) {
    const base = await fetch(dac + '/resources/pair-home', {headers: authorization('daimon')});
    const {revision} = await base.json();
    const sent = await fetch(dac + '/actions/' + name, {method: 'POST',
      headers: {...authorization('daimon'), 'Content-Type': 'application/json'},
      body: JSON.stringify({target: 'pair-home', expectedRevision: revision, idempotencyKey: key, args})});
    assert.equal(sent.status, 200);
    return sent.json();
  }
  const receipt = await action('home.publish', 'from-daimon', {title: 'Synthetic publication',
    kind: 'note', content: 'The same publication', readers: ['reader']});
  for (const page of [reader, writer]) {
    try {
      await page.getByText('Synthetic publication', {exact: true}).waitFor({timeout: 8000});
    } catch (error) {
      const detail = await page.locator('body').getAttribute('data-error');
      throw new Error('Publication refresh failed: ' + (detail || error.message));
    }
  }
  assert.equal(await other.getByText('Synthetic publication', {exact: true}).count(), 0);
  await writer.getByRole('textbox', {name: 'Title'}).fill('From the web');
  await writer.getByRole('textbox', {name: 'Note'}).fill('Written by the human');
  await writer.getByRole('button', {name: 'Publish to the pair'}).click();
  await writer.getByText('From the web', {exact: true}).waitFor({timeout: 8000});
  assert.equal(await reader.getByText('From the web', {exact: true}).count(), 0);
  await action('home.set-readers', 'remove-reader', {publication: receipt.result.ref, readers: []});
  await reader.getByText('Synthetic publication', {exact: true}).waitFor({state: 'hidden', timeout: 8000});
  assert.equal(await writer.getByText('Synthetic publication', {exact: true}).count(), 1);
  assert.equal(await writer.locator('body').getAttribute('data-error'), null);
  console.log('Real Proyección browser: own DAC write, reader visibility, and revocation passed.');
} finally {
  await browser?.close();
  await web?.close();
  if (home && home.exitCode === null && !home.signalCode) {
    const exited = once(home, 'exit');
    home.kill();
    await exited;
  }
  await rm(scratch, {recursive: true, force: true});
}
