// T-133 load test: the design §22.1 request mix against staging, with the §22.2 latency budgets
// as pass/fail thresholds. Synthetic data only (tests/load/data-seed/seed.py).
//
//   k6 run -e BASE_URL=https://partner.staging.tijori.ai -e SCENARIO=ramp tests/load/scenarios/partner_mix.js
//
// SCENARIO: ramp (to 500 RPS, the design capacity) | soak (100 RPS for 30 minutes) | spike (0 → 800 RPS).
import http from 'k6/http';
import { check, fail } from 'k6';
import { SharedArray } from 'k6/data';
import exec from 'k6/execution';

const BASE = (__ENV.BASE_URL || '').replace(/\/$/, '');
if (!BASE.startsWith('https://')) fail('BASE_URL must be the https staging URL');
const API = `${BASE}/api/v1/partner`;
const USERS = new SharedArray('users', () => JSON.parse(open(__ENV.CREDENTIALS || '../credentials.json')).users);

const SCENARIOS = {
  ramp: {
    executor: 'ramping-arrival-rate',
    startRate: 20,
    timeUnit: '1s',
    preAllocatedVUs: 200,
    maxVUs: 800,
    stages: [
      { target: 100, duration: '5m' },
      { target: 500, duration: '10m' },
      { target: 500, duration: '10m' },
      { target: 0, duration: '2m' },
    ],
  },
  soak: { executor: 'constant-arrival-rate', rate: 100, timeUnit: '1s', duration: '30m', preAllocatedVUs: 100, maxVUs: 300 },
  spike: {
    executor: 'ramping-arrival-rate',
    startRate: 50,
    timeUnit: '1s',
    preAllocatedVUs: 300,
    maxVUs: 1200,
    stages: [
      { target: 50, duration: '2m' },
      { target: 800, duration: '30s' },
      { target: 800, duration: '3m' },
      { target: 50, duration: '1m' },
    ],
  },
};

// p95 budgets per endpoint class (design §22.2), server-side; error rate under 1% overall.
export const options = {
  scenarios: { load: SCENARIOS[__ENV.SCENARIO || 'ramp'] },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{class:cached}': ['p(95)<150'],
    'http_req_duration{class:list}': ['p(95)<250'],
    'http_req_duration{class:detail}': ['p(95)<250'],
    'http_req_duration{class:dashboard}': ['p(95)<400'],
    'http_req_duration{class:write}': ['p(95)<250'],
    'http_req_duration{class:auth}': ['p(95)<250'],
    checks: ['rate>0.99'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

// Per-VU session state: each VU signs in as one seeded advisor and refreshes before expiry.
let session = null;

function user() {
  return USERS[(exec.vu.idInTest - 1) % USERS.length];
}

function refresh() {
  const u = session ? session.user : user();
  const res = http.post(`${API}/auth/refresh`, null, {
    headers: {
      'X-CSRF-Token': session ? session.csrf : u.csrf_token,
      Cookie: `tj_rt=${session ? session.refresh : u.refresh_token}; tj_csrf=${session ? session.csrf : u.csrf_token}`,
    },
    tags: { class: 'auth' },
  });
  if (!check(res, { 'refresh ok': (r) => r.status === 200 })) fail(`refresh failed: ${res.status}`);
  // Refresh tokens rotate: keep the new pair from the response cookies.
  const jar = res.cookies;
  session = {
    user: u,
    access: res.json('access_token'),
    refresh: jar.tj_rt ? jar.tj_rt[0].value : u.refresh_token,
    csrf: jar.tj_csrf ? jar.tj_csrf[0].value : u.csrf_token,
    until: Date.now() + (res.json('expires_in') - 60) * 1000,
  };
}

function get(path, cls) {
  return http.get(`${API}${path}`, { headers: { Authorization: `Bearer ${session.access}` }, tags: { class: cls } });
}

function pick(list) {
  return list[Math.floor(Math.random() * list.length)];
}

export default function () {
  if (!session || Date.now() > session.until) refresh();
  const families = session.user.family_ids;
  const roll = Math.random() * 100;
  let res;
  if (roll < 30) {
    res = get('/families?limit=25', 'list'); // 55% list/detail reads
  } else if (roll < 45) {
    res = get(`/families/${pick(families)}`, 'detail');
  } else if (roll < 55) {
    res = get('/tasks?mine=true&status=ACTIVE', 'list');
  } else if (roll < 70) {
    res = get('/dashboard', 'dashboard'); // 15% dashboard
  } else if (roll < 80) {
    res = get('/documents/shared', 'detail'); // 10% share reads (key release needs device keys: separate scenario)
  } else if (roll < 90) {
    res = http.post(
      `${API}/tasks`,
      JSON.stringify({
        title: 'Load test follow-up',
        owner: { type: 'PARTNER_USER', id: session.user.user_id },
        family_id: pick(families),
        due_at: new Date(Date.now() + 86400000).toISOString(),
      }),
      { headers: { Authorization: `Bearer ${session.access}`, 'Content-Type': 'application/json' }, tags: { class: 'write' } },
    ); // 10% writes
  } else {
    res = roll < 95 ? get('/me', 'cached') : get('/notifications', 'cached'); // 10% auth/notifications
  }
  check(res, { 'status 2xx': (r) => r.status >= 200 && r.status < 300 });
}
