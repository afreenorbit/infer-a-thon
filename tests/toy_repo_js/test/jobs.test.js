const test = require('node:test');
const assert = require('node:assert');
const { runJob } = require('../lib/jobs');

test('job finishes', async () => {
  const job = runJob();
  await new Promise((r) => setTimeout(r, 50)); // assumes the job is done within 50ms
  assert.ok(job.done, 'job not finished in time');
});