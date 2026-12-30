import assert from 'node:assert/strict';
import {handleRosterLineup} from '../backend/src/roster-lineup.mjs';

const base = 'https://api.sweater.win/api/roster/lineup?team=';
const request = (team, method = 'GET', origin = 'https://sweater.win') =>
  new Request(base + team, {method, headers: {Origin: origin}});
const day = (id, gameDate, gameState) => ({id, gameDate, gameState, season: 20262027,
  homeTeam: {abbrev: 'BOS'}, awayTeam: {abbrev: 'NJD'}});
const old = day(2026020527, '2026-12-13', 'OFF'), next = day(2026020616, '2026-12-27', 'LIVE');
const rows = start => {
  const row = i => ({playerId: start + i, toi: '14:00', position: 'C'});
  return {forwards: Array.from({length: 12}, (_, i) => row(i)), defense: Array.from({length: 6}, (_, i) => row(i + 12)),
    goalies: [row(18), {...row(19), starter: true}]};
};
const homeTeam = rows(101), awayTeam = rows(201);
const players = list => list.map(p => ({id: p.playerId, firstName: {default: 'Test'}, lastName: {default: String(p.playerId)}, positionCode: 'C'}));
const calls = [], saved = new Map();
const cache = {match: async key => saved.get(key.url)?.clone(), put: async (key, value) => saved.set(key.url, value)};
let now = Date.parse('2026-12-28T08:00:00Z'), delayed = false, failed = false;
async function fetcher(url) {
  calls.push(url);
  if (failed) throw Error('NHL unavailable');
  if (url.includes('/club-schedule-season/')) return Response.json({games: [next, old, day(2026020639, '2026-12-30', 'FUT')]});
  if (url.includes('/roster/')) return Response.json({forwards: players(homeTeam.forwards),
    defensemen: players(homeTeam.defense), goalies: players(homeTeam.goalies)});
  const game = url.includes(String(next.id)) ? next : old;
  if (url.endsWith('/boxscore')) return Response.json({...game, playerByGameStats: {homeTeam, awayTeam}});
  assert.match(url, /shiftcharts/);
  if (delayed) return new Response('', {status: 503});
  return Response.json({data: [101, 104, 107, 113, 115, 201, 204, 207, 213, 215].map(playerId =>
    ({gameId: game.id, period: 1, playerId, startTime: '00:00', endTime: '06:00'}))});
}
const handle = req => handleRosterLineup(req, {}, {fetcher, cache, now});
const read = async team => {
  const result = await handle(request(team));
  assert.equal(result.status, 200);
  assert.equal(result.headers.get('access-control-allow-origin'), 'https://sweater.win');
  return result.json();
};
assert.equal((await handle(request('BAD'))).status, 400);
assert.equal((await handle(request('BOS', 'POST'))).status, 405);
assert.equal((await handle(request('BOS', 'GET', 'https://example.org'))).status, 403);
assert.equal(calls.length, 0);
const [a, b] = await Promise.all([read('BOS'), read('BOS')]);
assert.deepEqual(a, b);
assert.equal(a.lineup.game, old.id);
assert.deepEqual(a.lineup.g, [120, 119]);
assert.equal(a.players.length, 20);
assert.equal(calls.length, 4, 'share an in-flight refresh');
next.gameState = 'FINAL';
delayed = true;
now += 5000;
assert.deepEqual(await read('BOS'), a);
assert.equal(calls.length, 4);
now += 10000;
const fallback = await read('BOS');
assert.equal(fallback.lineup.game, next.id);
assert.equal(fallback.lineup.method, 'dressed');
delayed = false;
now += 15000;
const upgraded = await read('BOS');
assert.equal(upgraded.lineup.method, 'shifts');
assert.deepEqual(upgraded.lineup.f[0], [101, 104, 107]);
assert.deepEqual(upgraded.lineup.d[0], [113, 115]);
now += 15000;
const count = calls.length;
assert.deepEqual((await read('BOS')).lineup, upgraded.lineup);
assert.equal(calls.length, count + 1, 'no repeated shift downloads once the lineup is ready');
const away = await read('NJD');
assert.equal(away.lineup.home, false);
assert.equal(away.lineup.opp, 'BOS');
assert.deepEqual(away.lineup.f[0], [201, 204, 207]);
now += 15000;
failed = true;
const stale = await read('BOS');
assert.equal(stale.stale, true);
assert.deepEqual(stale.lineup, upgraded.lineup);
assert.equal((await handle(request('OTT'))).status, 503);
console.log('PASS Roster Recall live final, delayed shifts, both clubs, cache reuse, outages and request validation');
