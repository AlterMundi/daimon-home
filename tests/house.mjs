/** Disposable integration with Holodeck's actual house DAC mount route. */
import assert from 'node:assert/strict';
import {once} from 'node:events';
import {join, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

export const fixtureBeing = 'dm:being:v1:' + 'A'.repeat(43);

export async function openHouse(checkout, directory, requestHome) {
  const moduleAt = path => import(pathToFileURL(join(resolve(checkout), 'src', path)));
  const [{createHolodeck}, {houseId}, {RoomStore}] = await Promise.all([
    moduleAt('server.mjs'), moduleAt('houses.mjs'), moduleAt('room-store.mjs'),
  ]);
  const owner = fixtureBeing;
  const homeRef = 'home:' + 'a'.repeat(32);
  const house = houseId(owner);
  const room = 'home-fixture';
  const origin = 'https://world.test';
  // The stranger is on the house guest list but has no Home identity: a guest
  // list is a Holodeck filter and must not widen what Home authorizes.
  const actors = new Map([['reader', 'human:dac-reader'], ['other', 'human:dac-other'],
    ['stranger', 'human:dac-stranger']]);
  new RoomStore(join(directory, 'houses')).save({schema: 'holodeck.houses/v1', receipts: [], houses: [
    {id: house, owner, revision: 1, parcel: 'parcel-east-1',
      facade: {title: 'Home fixture', color: '#369963', width: 3, depth: 1, height: 2}},
  ]});
  const runtime = await createHolodeck({
    production: true, basePath: '/holodeck/', stateDir: directory, publicOrigin: origin,
    identityResolver: async request => {
      const match = /\btest-actor=(reader|other|stranger)\b/.exec(request.headers.cookie ?? '');
      if (match) return {id: actors.get(match[1]), kind: 'human', name: match[1], rights: ['observe']};
    },
    interiorSpaces: [{id: room, house, title: 'Home fixture', level: 0, entry: true, links: [],
      guests: [...actors.values()]}],
    resolveHouseHome: async selection => {
      assert.equal(selection.owner, owner);
      const who = [...actors].find(([, id]) => id === selection.actor.id)?.[0];
      assert(who);
      return {owner, homeRef, resource: 'pair-home', surface: 'house-publications',
        request: (path, options) => requestHome(who, path, options)};
    },
  });
  const listener = runtime.app.listen(0, '127.0.0.1');
  await once(listener, 'listening');
  const base = 'http://127.0.0.1:' + listener.address().port + '/holodeck/';
  function close() {
    runtime.close();
    listener.closeAllConnections();
    return new Promise(done => listener.close(done));
  }
  try {
    const headers = {}, entered = {};
    for (const who of actors.keys()) {
      const cookie = 'test-actor=' + who;
      const root = await fetch(base, {headers: {Cookie: cookie}, signal: AbortSignal.timeout(5000)});
      assert.equal(root.status, 200);
      await root.text();
      headers[who] = {Cookie: cookie + '; ' + root.headers.get('set-cookie').split(';')[0],
        Origin: origin, 'Content-Type': 'application/json'};
      const entry = await fetch(base + 'api/space', {headers: headers[who], method: 'POST',
        body: JSON.stringify({from: 'outside', to: room, live: 1}), signal: AbortSignal.timeout(5000)});
      entered[who] = entry.status === 200;
      // Holodeck derives entry from Home's check; earlier releases admitted any listed guest.
      if (who === 'stranger') {
        assert([200, 409].includes(entry.status), String(entry.status));
        await entry.text();
        continue;
      }
      assert.equal(entry.status, 200);
      assert.equal((await entry.json()).homeSurface, true);
    }
    return {base, headers, entered, async surface(who) {
      const response = await fetch(base + 'api/space/home/surface', {
        headers: headers[who], signal: AbortSignal.timeout(5000),
      });
      assert.equal(response.status, 200);
      return response.json();
    }, async attempt(who) {
      const response = await fetch(base + 'api/space/home/surface', {
        headers: headers[who], signal: AbortSignal.timeout(5000),
      });
      return {status: response.status, text: await response.text()};
    }, close};
  } catch (error) {
    await close();
    throw error;
  }
}
