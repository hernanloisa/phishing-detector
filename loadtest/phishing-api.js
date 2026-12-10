// TFI stage 11: load test of POST /v1/check, run INSIDE the cluster
// (loadtest/phishing-k6-job.yaml) so the Service spreads the requests over
// every replica. One constant-VUs scenario per concurrency level, one after
// the other; the summary prints one JSON line per level.
//   API_URL   default http://phishing-api:8080
//   API_KEY   required (from the phishing-api-keys Secret)
//   BATCH     domains per request (default 10)
//   DURATION  seconds per level (default 60)
//   LEVELS    concurrency levels (default "1,2,5,10")
//   LABEL     free text for the results (e.g. "replicas=3")
import http from "k6/http";
import { check } from "k6";
import { SharedArray } from "k6/data";

const API_URL = __ENV.API_URL || "http://phishing-api:8080";
const API_KEY = __ENV.API_KEY;
const BATCH = Number(__ENV.BATCH || 10);
const DURATION = Number(__ENV.DURATION || 60);
const LEVELS = (__ENV.LEVELS || "1,2,5,10").split(",").map(Number);
const PAUSE = 10;

const domains = new SharedArray("domains", () => open("/data/domains.txt").split("\n").filter((d) => d));

const scenarios = {};
const thresholds = {};
LEVELS.forEach((vus, i) => {
  const name = `vus_${vus}`;
  scenarios[name] = {
    executor: "constant-vus", vus, duration: `${DURATION}s`,
    startTime: `${i * (DURATION + PAUSE)}s`,
  };
  // thresholds on the per-scenario submetrics make k6 keep them for the summary
  thresholds[`http_req_duration{scenario:${name}}`] = ["p(95)<5000"];
  thresholds[`http_req_failed{scenario:${name}}`] = ["rate<0.05"];
  thresholds[`http_reqs{scenario:${name}}`] = ["count>0"];
});

export const options = { scenarios, thresholds, summaryTrendStats: ["avg", "med", "p(95)", "p(99)", "max"] };

export function setup() {
  if (!API_KEY) throw new Error("API_KEY is required");
}

export default function () {
  const start = Math.floor(Math.random() * (domains.length - BATCH));
  const batch = [];
  for (let i = start; i < start + BATCH; i++) batch.push(domains[i]);
  const res = http.post(`${API_URL}/v1/check`, JSON.stringify({ domains: batch, source: "api" }), {
    headers: { "Content-Type": "application/json", "X-API-Key": API_KEY },
  });
  check(res, { "status 200": (r) => r.status === 200 });
}

export function handleSummary(data) {
  const rows = LEVELS.map((vus) => {
    const s = `{scenario:vus_${vus}}`;
    const d = data.metrics[`http_req_duration${s}`].values;
    const n = data.metrics[`http_reqs${s}`].values.count;
    const failed = data.metrics[`http_req_failed${s}`].values.rate;
    return JSON.stringify({
      label: __ENV.LABEL || "", concurrency: vus, batch: BATCH, requests: n,
      requests_per_s: +(n / DURATION).toFixed(1), domains_per_s: Math.round((n * BATCH) / DURATION),
      p50_ms: +d.med.toFixed(1), p95_ms: +d["p(95)"].toFixed(1), p99_ms: +d["p(99)"].toFixed(1),
      failed: +failed.toFixed(4),
    });
  });
  return { stdout: `\n=== RESULTS ${__ENV.LABEL || ""} ===\n${rows.join("\n")}\n` };
}
