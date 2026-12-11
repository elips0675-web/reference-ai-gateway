import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

// Конкурентное списание бюджета: часть запросов обязана получить 429,
// и каждый 429 обязан нести Retry-After. Сумма расходов проверяется после
// прогона через GET /v1/usage (см. scripts/loadtest_concurrent.py) или SQL.
//
//   k6 run -e BASE_URL=http://127.0.0.1:8088 -e API_KEY=sk-... -e RATE=50 \
//          -e DURATION=20s -e VUS=50 loadtest/complete.js

const ok = new Counter('complete_ok');
const quota = new Counter('complete_quota');

const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8088';
const API_KEY = __ENV.API_KEY || '';

export const options = {
  scenarios: {
    complete: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RATE || 20),
      timeUnit: '1s',
      duration: __ENV.DURATION || '20s',
      preAllocatedVUs: Number(__ENV.VUS || 20),
      maxVUs: Number(__ENV.MAX_VUS || 100),
    },
  },
  thresholds: {
    checks: ['rate>0.99'],
    http_req_duration: ['p(95)<2000'],
  },
};

export default function () {
  if (!API_KEY) {
    throw new Error('API_KEY is required: -e API_KEY=sk-...');
  }

  const response = http.post(
    `${BASE_URL}/v1/complete`,
    JSON.stringify({ prompt: 'нагрузочный тест бюджета' }),
    {
      headers: {
        'Content-Type': 'application/json',
        'X-API-Key': API_KEY,
      },
      tags: { endpoint: 'complete' },
    },
  );

  if (response.status === 200) {
    ok.add(1);
  }
  if (response.status === 429) {
    quota.add(1);
  }

  check(response, {
    'status is 200 or 429': (r) => r.status === 200 || r.status === 429,
    '429 carries Retry-After': (r) =>
      r.status !== 429 || Number(r.headers['Retry-After']) >= 1,
  });
}
