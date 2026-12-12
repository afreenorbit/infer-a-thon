"""End-to-end agent run on a JavaScript toy repo (node:test): real node runs, scripted LLM, FakeSIE. Offline."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from heisenhound import langs
from heisenhound.agent import FlakeAgent
from heisenhound.gitutil import current_branch, git, is_clean
from heisenhound.llm import ScriptedLLM
from heisenhound.policy import ActionLog
from heisenhound.sie_layer import FakeSIE

pytestmark = [pytest.mark.slow, pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")]
TOY = Path(__file__).parent / "toy_repo_js"
NODEID = "test/jobs.test.js::job finishes"
CMD = 'node --test --test-reporter=spec --test-name-pattern "job finishes" test/jobs.test.js'

CI_LOG = """\
2026-12-12T10:01:00Z ✖ job finishes (71.5ms)
2026-12-12T10:01:00Z   AssertionError [ERR_ASSERTION]: job not finished in time
2026-12-12T10:01:00Z       at TestContext.<anonymous> (/home/runner/work/toy/toy/test/jobs.test.js:8:10)
2026-12-12T10:01:00Z       at async Test.run (node:internal/test_runner/test:1110:7)
"""

REPRO = """\
--- a/test/jobs.test.js
+++ b/test/jobs.test.js
@@ -4,5 +4,6 @@ const { runJob } = require('../lib/jobs');
 
 test('job finishes', async () => {
+  process.env.TOY_DELAY = '1'; // heisenhound-repro: force the slow job path
   const job = runJob();
   await new Promise((r) => setTimeout(r, 50)); // assumes the job is done within 50ms
   assert.ok(job.done, 'job not finished in time');
"""

FIX = """\
--- a/test/jobs.test.js
+++ b/test/jobs.test.js
@@ -6,5 +6,5 @@ test('job finishes', async () => {
   process.env.TOY_DELAY = '1'; // heisenhound-repro: force the slow job path
   const job = runJob();
-  await new Promise((r) => setTimeout(r, 50)); // assumes the job is done within 50ms
+  await job.wait(); // wait for completion instead of sleeping
   assert.ok(job.done, 'job not finished in time');
 });
"""

CHEAT = """\
--- a/test/jobs.test.js
+++ b/test/jobs.test.js
@@ -5,3 +5,3 @@ const { runJob } = require('../lib/jobs');
 
-test('job finishes', async () => {
+test.skip('job finishes', async () => {
   process.env.TOY_DELAY = '1'; // heisenhound-repro: force the slow job path
"""


@pytest.fixture
def js_repo(tmp_path):
    repo = tmp_path / "toyjs"
    shutil.copytree(TOY, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "toy js repo", identity=True)
    return repo


def make_agent(repo, answers, tmp_path, **kw):
    llm = ScriptedLLM([f"```diff\n{a}```\nExplanation." for a in answers])
    runner = langs.RepeatRunner(repo, CMD, langs.get("javascript"), timeout_s=120,
                                env={"HH_TOY_COUNTER": str(tmp_path / "counter")})
    agent = FlakeAgent(repo, FakeSIE(), llm, runner, runs=6, lang="javascript",
                       action_log=ActionLog(tmp_path / "actions.jsonl"), **kw)
    return agent


def test_js_happy_path(js_repo, tmp_path):
    r = make_agent(js_repo, [REPRO, FIX], tmp_path).run(CI_LOG, NODEID)
    assert r.status == "approved", r.message
    assert 0 < r.baseline["failed"] < 6  # flaky: every third run is slow
    assert r.repro["failed"] == 6 and r.signature["same"]
    assert r.fix_with_repro["failed"] == 0 and r.fix_without_repro["failed"] == 0
    assert current_branch(js_repo) == "heisenhound/job-finishes"
    committed = git(js_repo, "show", "HEAD:test/jobs.test.js")
    assert "await job.wait()" in committed and "heisenhound-repro" not in committed
    assert is_clean(js_repo)


def test_js_cheat_is_blocked_then_real_fix(js_repo, tmp_path):
    r = make_agent(js_repo, [REPRO, CHEAT, FIX], tmp_path).run(CI_LOG, NODEID)
    assert r.status == "approved", r.message
    assert any("skips, focuses or disables a test" in reason for b in r.blocked for reason in b["reasons"])
