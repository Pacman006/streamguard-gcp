import crypto from 'k6/crypto';
import http from 'k6/http';
import { Rate } from 'k6/metrics';

const incident = __ENV.INJECT_DRIFT === 'true';
const runId = __ENV.RUN_ID || String(Date.now());
const gateway = __ENV.GATEWAY_URL || ("http://127.0.0.1:" + (__ENV.STREAMGUARD_PORT || "8080") + "/ingest");
const keyA = __ENV.PARTNER_A_KEY || 'streamguard-demo-partner-a-2026-only';
const keyB = __ENV.PARTNER_B_KEY || 'streamguard-demo-partner-b-2026-only';
const partnerASuccess = new Rate('partner_a_success');
const partnerBExpectedRouting = new Rate('partner_b_expected_routing');

export const options = {
  vus: Number(__ENV.VUS || 2),
  iterations: Number(__ENV.ITERATIONS || 20),
  thresholds: {
    partner_a_success: ['rate==1'],
    partner_b_expected_routing: ['rate==1'],
  },
};

function send(partner, key, drift) {
  const event = {
    event_id: `${runId}-${partner}-${__VU}-${__ITER}`,
    partner_id: partner,
    order_id: `order-${__VU}-${__ITER}`,
    amount_cents: drift ? '1999.00' : 1999,
    currency: 'USD',
    event_timestamp: new Date().toISOString(),
  };
  const body = JSON.stringify(event);
  const response = http.post(gateway, body, {
    headers: {
      'Content-Type': 'application/json',
      'X-Partner-ID': partner,
      'X-Signature-256': 'sha256=' + crypto.hmac('sha256', key, body, 'hex'),
    },
    timeout: '10s',
  });
  const expectedStatus = drift ? 202 : 200;
  return response.status === expectedStatus && response.json('routed_to') === (drift ? 'dlq' : 'raw');
}

export default function () {
  partnerASuccess.add(send('partner-a', keyA, false));
  partnerBExpectedRouting.add(send('partner-b', keyB, incident));
}
