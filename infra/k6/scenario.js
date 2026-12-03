// Local compose load: 80% P2P sends, 20% mock STK top-ups.
// Requires RATE_LIMITS_ENABLED=false (see compose.load.yml). AWS is not used.
import { sleep } from "k6";
import http from "k6/http";
import { Counter, Rate, Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8000";
const PIN = "2580";
const USER_COUNT = Number(__ENV.USERS || 16);
const VUS = Number(__ENV.VUS || 8);
const RAMP = __ENV.RAMP || "1m";
const STEADY = __ENV.STEADY || "2m";
const JSON_HDR = { "content-type": "application/json" };

const sendsOk = new Counter("sends_ok");
const topupsAccepted = new Counter("topups_accepted");
const expectedRefusals = new Counter("expected_refusals");
const serverErrors = new Rate("server_errors");
const sendLatency = new Trend("send_latency", true);
const topupLatency = new Trend("topup_accept_latency", true);

export const options = {
  setupTimeout: "3m",
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)"],
  scenarios: {
    mixed: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: RAMP, target: VUS },
        { duration: STEADY, target: VUS },
        { duration: "10s", target: 0 },
      ],
    },
  },
};

function classify(res) {
  const failed = res.status === 0 || res.status >= 500;
  serverErrors.add(failed);
  return failed;
}

function phoneFor(i) {
  // +254 7xxxxxxxx, last three digits 000 so the mock pays.
  return `+2547123${String(i).padStart(2, "0")}000`;
}

function inboxCode(phone) {
  const res = http.get(`${BASE}/v1/sandbox/inbox?phone=${encodeURIComponent(phone)}`);
  if (res.status !== 200) {
    throw new Error(`inbox ${res.status}: ${res.body}`);
  }
  const items = res.json();
  const match = /code is (\d{6})/.exec(items[0].body);
  if (!match) {
    throw new Error(`no code in inbox for ${phone}`);
  }
  return match[1];
}

function signIn(phone) {
  const challenge = http.post(
    `${BASE}/v1/auth/sign-in`,
    JSON.stringify({ phone, pin: PIN }),
    { headers: JSON_HDR },
  );
  if (challenge.status !== 200) {
    throw new Error(`sign-in ${challenge.status}: ${challenge.body}`);
  }
  const challengeId = challenge.json().challenge_id;
  const jar = new http.CookieJar();
  const verify = http.post(
    `${BASE}/v1/auth/verify`,
    JSON.stringify({ challenge_id: challengeId, code: inboxCode(phone) }),
    { headers: JSON_HDR, jar },
  );
  if (verify.status !== 200) {
    throw new Error(`verify ${verify.status}: ${verify.body}`);
  }
  const cookies = jar.cookiesForURL(BASE);
  const token = cookies.xmoney_session && cookies.xmoney_session[0];
  if (!token) {
    throw new Error("verify did not set xmoney_session");
  }
  return token;
}

function authParams(token, extraHeaders) {
  return {
    headers: Object.assign({ cookie: `xmoney_session=${token}` }, extraHeaders || {}),
  };
}

function fund(token, cents) {
  const started = http.post(
    `${BASE}/v1/topups`,
    JSON.stringify({ amount_cents: cents }),
    authParams(token, Object.assign({ "Idempotency-Key": `load-fund-${Date.now()}` }, JSON_HDR)),
  );
  if (started.status !== 201 && started.status !== 200) {
    throw new Error(`setup top-up ${started.status}: ${started.body}`);
  }
  const id = started.json().id;
  for (let i = 0; i < 40; i++) {
    const current = http.get(`${BASE}/v1/topups/${id}`, authParams(token));
    if (current.status === 200 && current.json().status === "succeeded") {
      return;
    }
    sleep(0.25);
  }
  throw new Error(`setup top-up ${id} did not succeed`);
}

export function setup() {
  const health = http.get(`${BASE}/health`);
  if (health.status !== 200) {
    throw new Error(`API not healthy at ${BASE}: ${health.status}`);
  }
  const users = [];
  for (let i = 0; i < USER_COUNT; i++) {
    const handle = `loadu${String(i).padStart(2, "0")}`;
    const phone = phoneFor(i);
    const registered = http.post(
      `${BASE}/v1/users`,
      JSON.stringify({ handle, phone, pin: PIN }),
      { headers: JSON_HDR },
    );
    if (registered.status !== 201 && registered.status !== 409) {
      throw new Error(`register @${handle} ${registered.status}: ${registered.body}`);
    }
    const token = signIn(phone);
    fund(token, 500_000);
    users.push({ handle, token });
  }
  return { users };
}

export default function (data) {
  const me = data.users[(__VU - 1) % data.users.length];
  const peer = data.users[__VU % data.users.length];
  const key = `${__VU}-${__ITER}-${Date.now()}`;
  if (Math.random() < 0.8) {
    const res = http.post(
      `${BASE}/v1/transfers`,
      JSON.stringify({ to: `@${peer.handle}`, amount_cents: 100, note: "k6" }),
      authParams(me.token, Object.assign({ "Idempotency-Key": key }, JSON_HDR)),
    );
    sendLatency.add(res.timings.duration);
    if (res.status === 200 || res.status === 201) {
      sendsOk.add(1);
      classify(res);
      return;
    }
    if (res.status === 402 || res.status === 409) {
      expectedRefusals.add(1);
      classify(res);
      return;
    }
    classify(res);
    return;
  }
  const res = http.post(
    `${BASE}/v1/topups`,
    JSON.stringify({ amount_cents: 10_000 }),
    authParams(me.token, Object.assign({ "Idempotency-Key": key }, JSON_HDR)),
  );
  topupLatency.add(res.timings.duration);
  if (res.status === 200 || res.status === 201) {
    topupsAccepted.add(1);
  } else if (res.status === 409) {
    expectedRefusals.add(1);
  }
  classify(res);
}

export function handleSummary(data) {
  return { stdout: textSummary(data) };
}

function textSummary(data) {
  const sends = data.metrics.sends_ok;
  const sendMs = data.metrics.send_latency;
  const errors = data.metrics.server_errors;
  const refusals = data.metrics.expected_refusals;
  const topups = data.metrics.topups_accepted;
  const lines = [
    "k6 local compose (not AWS)",
    `sends_ok count=${metricCount(sends)} rate=${metricRate(sends)}/s`,
    `send p50=${pct(sendMs, 0.5)} p95=${pct(sendMs, 0.95)} p99=${pct(sendMs, 0.99)} ms`,
    `server_errors (5xx/timeout) rate=${metricRate(errors)}`,
    `expected_refusals count=${metricCount(refusals)}`,
    `topups_accepted count=${metricCount(topups)}`,
  ];
  return `${lines.join("\n")}\n`;
}

function metricCount(metric) {
  return metric && metric.values ? metric.values.count : 0;
}

function metricRate(metric) {
  if (!metric || !metric.values) {
    return "n/a";
  }
  if (typeof metric.values.rate === "number") {
    return metric.values.rate.toFixed(2);
  }
  return "n/a";
}

function pct(metric, p) {
  if (!metric || !metric.values) {
    return "n/a";
  }
  const key = p === 0.5 ? "med" : `p(${p * 100})`;
  const value = metric.values[key];
  return typeof value === "number" ? value.toFixed(1) : "n/a";
}
