import http from 'k6/http';
import { check, sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Rate, Trend } from 'k6/metrics';

const plan = JSON.parse(__ENV.PLAN);
const base = __ENV.BASE_URL || 'http://app:8080/api/v1';
const modrinthMock = __ENV.LAB08_MODRINTH_MOCK === 'true';
const stress = plan.name === 'stress';
// Lab06 creates real 2FA sessions before measurement and refreshes them per iteration.
const preparedSessions = __ENV.SESSIONS_FILE ? JSON.parse(open(__ENV.SESSIONS_FILE)) : null;
const latency = new Trend('operation_latency', true);
const failures = new Rate('unexpected_failure');
const rejected = new Counter('expected_rejections');
const operations = new Counter('operations');
const sessions = new Counter('sessions');
const clock = new Trend('scenario_elapsed_seconds');

export const options = {
  scenarios: {
    users: {
      executor: 'ramping-vus', startVUs: plan.phases[0].vus,
      stages: plan.phases.map(p => ({ duration: `${p.seconds}s`, target: p.vus })),
      gracefulRampDown: '5s', gracefulStop: '10s',
    },
  },
  thresholds: modrinthMock ? {
    [`operations{phase:${stress ? 'overload' : 'steady'},operation:modrinth}`]: ['count>0'],
    'unexpected_failure{operation:modrinth}': ['rate==0'],
  } : {},
  summaryTrendStats: ['min', 'med', 'p(75)', 'p(90)', 'p(95)', 'p(99)', 'max'],
  systemTags: ['status', 'method', 'name', 'scenario', 'expected_response'],
};

function phase() {
  const elapsed = (Date.now() - exec.scenario.startTime) / 1000;
  let end = 0;
  for (const p of plan.phases) {
    end += p.seconds;
    if (elapsed < end) return p.name;
  }
  return 'grace';
}

function request(method, path, body, name, expected, token, invalid = false, validate = null) {
  const tags = { phase: phase(), operation: name, invalid: String(invalid) };
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  const response = http.request(method, base + path, body, {
    headers, tags: { ...tags, name }, timeout: '5s',
    responseCallback: http.expectedStatuses(expected),
  });
  let data = null;
  try { data = response.json(); } catch (_) { /* HTTP failure or empty body */ }
  const ok = response.status === expected && (!validate || validate(data));
  tags.outcome = !ok ? 'failure' : invalid ? 'rejected' : 'success';
  check(response, { 'expected status and body': () => ok }, tags);
  latency.add(response.timings.duration, tags);
  failures.add(!ok, tags);
  operations.add(1, tags);
  if (invalid && ok) rejected.add(1, tags);
  return ok ? data : null;
}

export default function () {
  clock.add((Date.now() - exec.scenario.startTime) / 1000);
  const username = `load-user-${__VU}`;
  const auth = preparedSessions
    ? request('POST', '/auth/refresh', { refreshToken: preparedSessions[username] },
      'refresh', 200, null, false, d => d && typeof d.accessToken === 'string' && d.accessToken.length > 0)
    : request('POST', '/auth/login', { username, password: 'load-password' },
      'login', 200, null, false, d => d && typeof d.accessToken === 'string' && d.accessToken.length > 0);
  if (!auth) { sleep(plan.think_seconds); return; }
  const token = auth.accessToken;
  // Five sessions = 5 logins + 25 actions = 30 HTTP operations.
  // Inject 3 or 6 invalid actions: exactly 10% or 20% of all HTTP operations.
  const invalid = i => ((__ITER % 5) * 5 + i + __VU) % 25 < plan.error_percent * 0.3;
  const page = (__ITER + __VU) % 10;
  request('GET', invalid(0) ? '/games?page=-1&size=20' : `/games?page=0&size=20`,
    null, 'games', invalid(0) ? 400 : 200, token, invalid(0),
    invalid(0) ? null : d => d && Array.isArray(d.content) && d.content.length > 0);
  const mods = request('GET', invalid(1) ? '/mods?page=-1&size=20' : `/mods?page=${page}&size=20`,
    null, 'mods', invalid(1) ? 400 : 200, token, invalid(1),
    invalid(1) ? null : d => d && Array.isArray(d.content) && d.content.length > 0);
  const mod = mods && mods.content ? mods.content[(__ITER + __VU) % mods.content.length].id : 'load-mod-1';
  request('GET', invalid(2) ? '/mods/missing-load-mod' : `/mods/${mod}`, null,
    'detail', invalid(2) ? 404 : 200, token, invalid(2),
    invalid(2) ? null : d => d && d.id === mod);
  if (modrinthMock) {
    if (stress) {
      request('GET', '/integrations/modrinth/projects/create/recommendations?gameVersion=1.21.1&loader=neoforge&tag=technology',
        null, 'modrinth', 200, null, false, d => Array.isArray(d) && d.length === 4 &&
          d[0]?.slug === 'mekanism' && d.every(hit => hit?.slug && hit.slug !== 'create'));
    } else {
      request('GET', '/integrations/modrinth/projects/sodium', null, 'modrinth', 200, null,
        false, d => d && d.slug === 'sodium' && d.title === 'Sodium (WireMock)');
    }
  }
  request('GET', invalid(3) ? `/mods/${mod}/versions?page=-1&size=20` : `/mods/${mod}/versions?page=0&size=20`,
    null, 'versions', invalid(3) ? 400 : 200, token, invalid(3),
    invalid(3) ? null : d => d && Array.isArray(d.content) && d.content.length > 0);
  if (invalid(4)) {
    request('PATCH', '/users', { name: 'Unauthorized' }, 'profile', 401, null, true);
  } else if (__ITER % 5 === 0) {
    request('PATCH', '/users', { name: `Load User ${__ITER}` }, 'profile', 200, token,
      false, d => d && d.username === username && d.name === `Load User ${__ITER}`);
  } else {
    request('GET', `/users/${username}`, null, 'profile', 200, token, false,
      d => d && d.username === username);
  }
  sessions.add(1, { phase: phase() });
  sleep(plan.think_seconds * (0.75 + ((__ITER + __VU) % 11) / 20));
}

export function handleSummary(data) {
  return { '/results/k6-summary.json': JSON.stringify(data, null, 2) };
}
