// A tiny background-job API with timing jitter, like a loaded CI machine.
// Every third run (counted across processes in a temp file) is slow; TOY_DELAY=1 forces the slow path.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function nextRun() {
  const f = process.env.HH_TOY_COUNTER || path.join(os.tmpdir(), 'hh-toy-js-counter');
  let n = 0;
  try { n = parseInt(fs.readFileSync(f, 'utf8'), 10) || 0; } catch {}
  fs.writeFileSync(f, String(n + 1));
  return n + 1;
}

function runJob() {
  const slow = process.env.TOY_DELAY === '1' || nextRun() % 3 === 0;
  const job = { done: false };
  let resolve;
  job.finished = new Promise((r) => { resolve = r; });
  setTimeout(() => { job.done = true; resolve(); }, slow ? 200 : 1);
  job.wait = () => job.finished;
  return job;
}

module.exports = { runJob };