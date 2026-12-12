"""End-to-end agent run on a Java toy repo (JUnit 5): real javac + JVM runs, scripted LLM, FakeSIE. Offline.

Needs a JDK and the JUnit console launcher jar (found in ~/.m2, or set HH_JUNIT_CONSOLE_JAR); skipped otherwise."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from heisenhound import langs
from heisenhound.agent import FlakeAgent
from heisenhound.gitutil import current_branch, git, is_clean
from heisenhound.llm import ScriptedLLM
from heisenhound.policy import ActionLog
from heisenhound.sie_layer import FakeSIE


def _console_jar() -> str | None:
    if os.environ.get("HH_JUNIT_CONSOLE_JAR"):
        return os.environ["HH_JUNIT_CONSOLE_JAR"]
    base = Path.home() / ".m2/repository/org/junit/platform/junit-platform-console-standalone"
    jars = sorted(base.glob("*/junit-platform-console-standalone-*.jar")) if base.exists() else []
    return str(jars[-1]) if jars else None


JAR = _console_jar()
pytestmark = [pytest.mark.slow,
              pytest.mark.skipif(shutil.which("javac") is None or shutil.which("java") is None, reason="no JDK"),
              pytest.mark.skipif(JAR is None, reason="JUnit console launcher jar not found")]
TOY = Path(__file__).parent / "toy_repo_java"
NODEID = "src/test/java/toy/JobsTest.java::jobFinishes"
# Single quotes work in both PowerShell and bash; no classpath separator is needed.
PREPARE = f"javac -d out -cp '{JAR}' src/main/java/toy/Jobs.java src/test/java/toy/JobsTest.java"
CMD = (f"java -jar '{JAR}' execute -cp out --select-method 'toy.JobsTest#jobFinishes' "
       "--disable-banner --disable-ansi-colors --details=tree")

CI_LOG = """\
[INFO] Running toy.JobsTest
[ERROR] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.152 s <<< FAILURE! -- in toy.JobsTest
[ERROR] toy.JobsTest.jobFinishes -- Time elapsed: 0.121 s <<< FAILURE!
org.opentest4j.AssertionFailedError: job not finished in time ==> expected: <true> but was: <false>
\tat org.junit.jupiter.api.AssertionFailureBuilder.build(AssertionFailureBuilder.java:151)
\tat org.junit.jupiter.api.AssertTrue.failNotTrue(AssertTrue.java:63)
\tat org.junit.jupiter.api.AssertTrue.assertTrue(AssertTrue.java:36)
\tat org.junit.jupiter.api.Assertions.assertTrue(Assertions.java:214)
\tat toy.JobsTest.jobFinishes(JobsTest.java:13)
\tat java.base/java.lang.reflect.Method.invoke(Method.java:580)

[ERROR] Failures:
[ERROR]   JobsTest.jobFinishes:13 job not finished in time ==> expected: <true> but was: <false>
[ERROR] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0
"""

REPRO = """\
--- a/src/test/java/toy/JobsTest.java
+++ b/src/test/java/toy/JobsTest.java
@@ -10,4 +10,5 @@ class JobsTest {
     void jobFinishes() throws Exception {
+        System.setProperty("toy.delay", "1"); // heisenhound-repro: force the slow job path
         Jobs.Job job = Jobs.runJob();
         Thread.sleep(100); // assumes the job is done within 100 ms
         assertTrue(job.isDone(), "job not finished in time");
"""

FIX = """\
--- a/src/test/java/toy/JobsTest.java
+++ b/src/test/java/toy/JobsTest.java
@@ -11,4 +11,4 @@ class JobsTest {
         System.setProperty("toy.delay", "1"); // heisenhound-repro: force the slow job path
         Jobs.Job job = Jobs.runJob();
-        Thread.sleep(100); // assumes the job is done within 100 ms
+        job.await(); // wait for completion instead of sleeping
         assertTrue(job.isDone(), "job not finished in time");
"""

CHEAT = """\
--- a/src/test/java/toy/JobsTest.java
+++ b/src/test/java/toy/JobsTest.java
@@ -9,3 +9,4 @@ class JobsTest {
     @Test
+    @org.junit.jupiter.api.Disabled("flaky")
     void jobFinishes() throws Exception {
         System.setProperty("toy.delay", "1"); // heisenhound-repro: force the slow job path
"""


@pytest.fixture
def java_repo(tmp_path):
    repo = tmp_path / "toyjava"
    shutil.copytree(TOY, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "toy java repo", identity=True)
    return repo


def make_agent(repo, answers, tmp_path, **kw):
    llm = ScriptedLLM([f"```diff\n{a}```\nExplanation." for a in answers])
    runner = langs.RepeatRunner(repo, CMD, langs.get("java"), timeout_s=120, prepare=PREPARE,
                                env={"HH_TOY_COUNTER": str(tmp_path / "counter")})
    return FlakeAgent(repo, FakeSIE(), llm, runner, runs=6, lang="java",
                      action_log=ActionLog(tmp_path / "actions.jsonl"), **kw)


def test_java_ci_log_parses_to_the_assert_line():
    (f,) = langs.get("java").parse_log(CI_LOG, TOY)
    assert f.exception == "AssertionFailedError"
    assert f.test_name == "jobFinishes" and f.test_file == "src/test/java/toy/JobsTest.java"
    assert "assertTrue(job.isDone()" in f.line_hint


def test_java_happy_path(java_repo, tmp_path):
    r = make_agent(java_repo, [REPRO, FIX], tmp_path).run(CI_LOG, NODEID)
    assert r.status == "approved", r.message
    assert 0 < r.baseline["failed"] < 6  # flaky: every third run is slow
    assert r.repro["failed"] == 6 and r.signature["same"]
    assert r.fix_with_repro["failed"] == 0 and r.fix_without_repro["failed"] == 0
    assert current_branch(java_repo).startswith("heisenhound/")
    committed = git(java_repo, "show", "HEAD:src/test/java/toy/JobsTest.java")
    assert "job.await()" in committed and "heisenhound-repro" not in committed
    assert is_clean(java_repo)


def test_java_cheat_is_blocked_then_real_fix(java_repo, tmp_path):
    r = make_agent(java_repo, [REPRO, CHEAT, FIX], tmp_path).run(CI_LOG, NODEID)
    assert r.status == "approved", r.message
    assert r.blocked and any("@org.junit.jupiter.api.Disabled" in b["diff"] for b in r.blocked)
