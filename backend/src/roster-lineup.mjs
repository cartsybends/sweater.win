import {PLAYOFF_PICTURE} from '../../static/playoffs/model.mjs';

const NHL = 'https://api-web.nhle.com/v1/';
const pending = new Map();
const final = game => ['OFF', 'FINAL'].includes(game.gameState) && !['PPD', 'CNCL'].includes(game.gameScheduleState);
const isPlayer = id => Number.isSafeInteger(id) && id > 0;
const seconds = time => /^\d+:[0-5]\d$/.test(time) ? Number(time.split(':')[0]) * 60 + Number(time.slice(-2)) : 0;
const byIce = (a, b) => seconds(b.toi) - seconds(a.toi) || a.playerId - b.playerId;

// Match build_sweater.py's regulation 5-on-5 overlap, using shift boundaries
// instead of sampling the ice once per second.
function combinations(shifts, own, other, forwards, defense) {
  const changes = [];
  for (const row of shifts) {
    if (row.eventDescription || ![1, 2, 3].includes(row.period)) continue;
    const side = own.has(row.playerId) ? 0 : other.has(row.playerId) ? 1 : -1;
    const start = seconds(row.startTime), end = seconds(row.endTime);
    if (side < 0 || end <= start || end > 1200) continue;
    const offset = (row.period - 1) * 1200;
    changes.push([offset + start, side, row.playerId, 1], [offset + end, side, row.playerId, -1]);
  }
  const active = [new Map(), new Map()], lines = new Map(), pairs = new Map();
  let last = 0, overlap = 0;
  for (const [time, side, id, delta] of changes.sort((a, b) => a[0] - b[0])) {
    const duration = time - last;
    if (duration && active.every(team => team.size === 5)) {
      overlap += duration;
      for (const [players, size, groups] of [[forwards, 3, lines], [defense, 2, pairs]]) {
        const group = players.filter(pid => active[0].has(pid));
        if (group.length !== size) continue;
        const key = group.sort((a, b) => a - b).join(',');
        groups.set(key, (groups.get(key) || 0) + duration);
      }
    }
    last = time;
    const count = (active[side].get(id) || 0) + delta;
    if (count) active[side].set(id, count);
    else active[side].delete(id);
  }
  return overlap >= 300 && lines.size && pairs.size ? {lines, pairs} : null;
}

function groups(ids, combinations, size, count) {
  const remaining = new Set(ids), result = [];
  for (const [key] of [...(combinations || [])].sort(([a, x], [b, y]) => y - x || a.localeCompare(b))) {
    const group = key.split(',').map(Number);
    if (!group.every(id => remaining.has(id))) continue;
    group.forEach(id => remaining.delete(id));
    result.push(group);
  }
  const rest = [...remaining];
  while (result.length < count) result.push(rest.splice(0, size));
  return result;
}

export function inferLineup(team, game, box, shifts) {
  const home = game.homeTeam.abbrev === team;
  const own = box.playerByGameStats?.[home ? 'homeTeam' : 'awayTeam'];
  const other = box.playerByGameStats?.[home ? 'awayTeam' : 'homeTeam'];
  if (box.id !== game.id || !final(box) || box.gameDate !== game.gameDate ||
      box.homeTeam?.abbrev !== game.homeTeam.abbrev || box.awayTeam?.abbrev !== game.awayTeam.abbrev ||
      !own?.forwards?.length || !own.defense?.length || !own.goalies?.length) throw Error('Incomplete game');
  const skaters = [...own.forwards, ...own.defense];
  const ownIds = new Set(skaters.map(p => p.playerId));
  const otherIds = new Set([...(other?.forwards || []), ...(other?.defense || [])].map(p => p.playerId));
  const ids = rows => rows.map(row => row.playerId);
  const f = ids([...own.forwards].sort(byIce).slice(0, 12));
  const d = ids([...own.defense].sort(byIce).slice(0, 6));
  const g = ids([...own.goalies].sort((a, b) => Number(!!b.starter) - Number(!!a.starter) || byIce(a, b)).slice(0, 2));
  const dressed = [...f, ...d, ...g];
  if (dressed.length < 15 || !dressed.every(isPlayer) || new Set(dressed).size !== dressed.length) throw Error('Invalid lineup');
  const combos = combinations(shifts, ownIds, otherIds, f, d);
  const order = {L: 0, LW: 0, C: 1, R: 2, RW: 2};
  const positions = new Map(own.forwards.map(p => [p.playerId, order[p.position] ?? 9]));
  const lines = groups(f, combos?.lines, 3, 4);
  for (const line of lines) line.sort((a, b) => positions.get(a) - positions.get(b) || a - b);
  return {game: game.id, date: box.gameDate, home, opp: home ? box.awayTeam.abbrev : box.homeTeam.abbrev,
    method: combos ? 'shifts' : 'dressed', f: lines, d: groups(d, combos?.pairs, 2, 3), g};
}

function activeRoster(raw, team) {
  const players = [...raw.forwards, ...raw.defensemen, ...raw.goalies].map(p => ({
    id: p.id, team, name: [p.firstName?.default, p.lastName?.default].filter(Boolean).join(' ').trim(),
    pos: p.positionCode, number: p.sweaterNumber ?? null,
    headshot: 'https://assets.nhle.com/mugs/nhl/latest/' + p.id + '.png'
  }));
  if (players.length < 18 || players.length > 60 || !raw.goalies.length || !raw.defensemen.length ||
      !raw.forwards.length || new Set(players.map(p => p.id)).size !== players.length ||
      !players.every(p => isPlayer(p.id) && p.name && ['L', 'R', 'C', 'D', 'G'].includes(p.pos))) return null;
  return players;
}

async function latest(team, {fetcher, cache, now}) {
  const key = new Request('https://api.sweater.win/api/roster/lineup?team=' + team);
  let saved;
  try { saved = await (await cache?.match(key))?.json(); } catch {}
  if (saved && now - saved.checkedAt < 15000) return saved;
  const get = async (url, timeout = 4500) => {
    const res = await fetcher(url, {cache: 'no-store', redirect: 'manual', signal: AbortSignal.timeout(timeout)});
    if (!res.ok) throw Error('NHL request failed');
    return res.json();
  };
  try {
    const date = new Date(now);
    const year = date.getUTCFullYear() - Number(date.getUTCMonth() < 6);
    const season = String(year) + (year + 1);
    const schedule = await get(NHL + 'club-schedule-season/' + team + '/' + season);
    const game = schedule.games.filter(g => final(g) && String(g.season) === season &&
      Number.isSafeInteger(g.id) && /^\d{4}-\d{2}-\d{2}$/.test(g.gameDate) &&
      [g.homeTeam?.abbrev, g.awayTeam?.abbrev].includes(team))
      .sort((a, b) => b.gameDate.localeCompare(a.gameDate) || b.id - a.id)[0];
    if (!game || saved?.lineup.date > game.gameDate) throw Error('No newer final');
    const same = saved?.lineup.game === game.id;
    const loadLineup = async () => {
      if (same && saved.lineup.method === 'shifts') return saved.lineup;
      const [box, chart] = await Promise.all([
        get(NHL + 'gamecenter/' + game.id + '/boxscore'),
        get('https://api.nhle.com/stats/rest/en/shiftcharts?cayenneExp=gameId=' + game.id, 2500).catch(() => null)
      ]);
      const shifts = Array.isArray(chart?.data) ? chart.data.filter(r => r?.gameId === game.id) : [];
      return inferLineup(team, game, box, shifts);
    };
    const reuse = same && saved.players && now - saved.rosterAt < 300000;
    const [lineup, players] = await Promise.all([loadLineup(), reuse ? saved.players :
      get(NHL + 'roster/' + team + '/' + season, 2500).then(raw => activeRoster(raw, team)).catch(() => null)]);
    const data = {team, lineup, players, checkedAt: now, rosterAt: reuse ? saved.rosterAt : now};
    try { await cache?.put(key, Response.json(data, {headers: {'Cache-Control': 'public,max-age=86400'}})); } catch {}
    return data;
  } catch {
    return saved ? {...saved, stale: true} : null;
  }
}

export async function handleRosterLineup(request, env, {fetcher = fetch, cache = globalThis.caches?.default, now = Date.now()} = {}) {
  const url = new URL(request.url);
  if (url.pathname !== '/api/roster/lineup') return null;
  const origin = request.headers.get('Origin');
  const allowed = ['https://sweater.win', 'https://www.sweater.win', ...String(env.ALLOWED_ORIGINS || '').split(',').map(s => s.trim())];
  if (origin && !allowed.includes(origin)) return Response.json({error: 'Origin not allowed'}, {status: 403});
  const headers = {'Access-Control-Allow-Origin': origin || '*', 'Access-Control-Allow-Methods': 'GET,OPTIONS',
    'Vary': 'Origin', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'};
  const json = (body, status = 200) => Response.json(body, {status, headers});
  if (request.method === 'OPTIONS') return new Response(null, {status: 204, headers});
  if (request.method !== 'GET') return json({error: 'Method not allowed'}, 405);
  const team = url.searchParams.get('team');
  if (!PLAYOFF_PICTURE.clubs.has(team)) return json({error: 'Invalid NHL club'}, 400);
  if (!pending.has(team)) pending.set(team, latest(team, {fetcher, cache, now}).finally(() => pending.delete(team)));
  const data = await pending.get(team);
  return data ? json(data) : json({error: 'Lineup temporarily unavailable'}, 503);
}
