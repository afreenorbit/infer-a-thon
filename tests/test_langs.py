"""Language adapters (JavaScript, Java): log parsing, run counting, cheat rules, test lookup."""
from __future__ import annotations

import sys
from pathlib import Path

from heisenhound import langs
from heisenhound.policy import check_patch

MOCHA_FAIL = """\

  WebSocket
    1) emits close after the server shuts down

  0 passing (2s)
  1 failing

  1) WebSocket
       emits close after the server shuts down:
     Error: Timeout of 2000ms exceeded. For async tests and hooks, ensure "done()" is called
      at listOnTimeout (node:internal/timers:581:17)
      at Context.<anonymous> (test/websocket.test.js:42:7)
"""

MOCHA_PASS = "\n  WebSocket\n    ✔ emits close after the server shuts down\n\n  1 passing (40ms)\n"

JEST_FAIL = """\
FAIL test/queue.test.js
  ● queue › drains in order

    expect(received).toEqual(expected) // deep equality

    Expected: [1, 2, 3]
    Received: [1, 3, 2]

      at Object.<anonymous> (test/queue.test.js:17:20)

Tests:       1 failed, 3 passed, 4 total
"""

SUREFIRE_FAIL = """\
[INFO] Running org.apache.commons.lang3.time.StopWatchTest
[ERROR] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.31 s <<< FAILURE! -- in org.apache.commons.lang3.time.StopWatchTest
[ERROR] org.apache.commons.lang3.time.StopWatchTest.testSplit -- Time elapsed: 0.29 s <<< FAILURE!
org.opentest4j.AssertionFailedError: expected: <true> but was: <false>
\tat org.junit.jupiter.api.AssertionUtils.fail(AssertionUtils.java:55)
\tat org.apache.commons.lang3.time.StopWatchTest.testSplit(StopWatchTest.java:120)

[INFO] Results:
[ERROR] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0
[INFO] BUILD FAILURE
"""


def test_mocha_failure_is_parsed():
    js = langs.get("js")
    [f] = js.parse_log(MOCHA_FAIL, None)
    assert f.exception == "TimeoutError" or f.exception == "Error"
    assert "Timeout of 2000ms" in " ".join(f.error_lines)
    assert ("test/websocket.test.js", 42, "Context.<anonymous>") in f.frames
    assert f.test_name.endswith("emits close after the server shuts down")


def test_js_run_result_counts_mocha_and_jest():
    js = langs.get("javascript")
    assert js.run_result(MOCHA_PASS) == (1, False)
    assert js.run_result(MOCHA_FAIL) == (1, True)
    assert js.run_result(JEST_FAIL) == (4, True)
    assert js.run_result("Error: Cannot find module 'x'") == (0, False)  # nothing ran


def test_jest_failure_is_parsed():
    [f] = langs.get("js").parse_log(JEST_FAIL, None)
    assert f.exception == "AssertionError"
    assert f.frames[0][:2] == ("test/queue.test.js", 17)


JUNIT_CONSOLE_FAIL = """\
Failures (1):
  JUnit Jupiter:StopWatchTest:testSuspend()
    MethodSource [className = 'org.apache.commons.lang3.time.StopWatchTest', methodName = 'testSuspend', methodParameterTypes = '']
    => org.opentest4j.AssertionFailedError: suspendDuration PT0.14S <= testSuspendDuration PT0.13S ==> expected: <true> but was: <false>
       org.junit.jupiter.api.Assertions.assertTrue(Assertions.java:191)
       org.apache.commons.lang3.time.StopWatchTest.testSuspend(StopWatchTest.java:531)
       java.base/java.lang.reflect.Method.invoke(Method.java:565)

Test run finished after 2419 ms
[         1 tests successful      ]
[         1 tests failed          ]
"""


def test_junit_console_launcher_is_parsed_and_counted():
    java = langs.get("java")
    [f] = java.parse_log(JUNIT_CONSOLE_FAIL, None)
    assert f.test_name == "testSuspend" and f.exception == "AssertionFailedError"
    assert f.frames == [("StopWatchTest.java", 531, "org.apache.commons.lang3.time.StopWatchTest.testSuspend")]
    assert not any(e.startswith("Test run finished") for e in f.error_lines)
    assert java.run_result(JUNIT_CONSOLE_FAIL) == (2, True)
    assert java.run_result("[  1 tests successful ]\n[  0 tests failed ]") == (1, False)


def test_surefire_failure_is_parsed_and_counted():
    java = langs.get("java")
    [f] = java.parse_log(SUREFIRE_FAIL, None)
    assert f.exception == "AssertionFailedError"
    assert f.test_name == "testSplit"
    assert ("StopWatchTest.java", 120, "org.apache.commons.lang3.time.StopWatchTest.testSplit") in f.frames
    assert java.run_result(SUREFIRE_FAIL) == (1, True)
    assert java.run_result("[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS") == (1, False)


def test_line_hint_is_read_from_the_repo(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "websocket.test.js").write_text("\n" * 41 + "      assert.strictEqual(code, 1005);\n", encoding="utf-8")
    [f] = langs.get("js").parse_log(MOCHA_FAIL, tmp_path)
    assert f.failing_line == "assert.strictEqual(code, 1005);"


def diff(path: str, added: list[str], removed: list[str] = ()) -> str:
    body = "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)
    return f"--- a/{path}\n+++ b/{path}\n@@ -1,{len(removed)} +1,{len(added)} @@\n{body}"


def test_js_cheats_are_blocked():
    js = langs.get("js")
    for line in ["  it.skip('drains', async () => {", "  xit('drains', () => {", "  this.retries(3);",
                 "  jest.retryTimes(5);"]:
        assert not check_patch(diff("test/a.test.js", [line]), lang=js).allowed, line
    removed_assert = diff("test/a.test.js", ["  // ok"], ["  assert.strictEqual(a, 1);"])
    assert "removes 1 assert" in check_patch(removed_assert, lang=js).reason


def test_js_reproducer_rules():
    js = langs.get("js")
    good = diff("test/a.test.js", ["  await new Promise((r) => setTimeout(r, 200)); // heisenhound-repro"])
    assert check_patch(good, additive_only=True, lang=js).allowed
    untagged = diff("test/a.test.js", ["  await new Promise((r) => setTimeout(r, 200));"])
    assert "must carry" in check_patch(untagged, additive_only=True, lang=js).reason
    destroy = diff("test/a.test.js", ["  ws.close(); // heisenhound-repro"])
    assert "not destroy state" in check_patch(destroy, additive_only=True, lang=js).reason


def test_java_cheats_are_blocked():
    java = langs.get("java")
    for line in ["    @Disabled", "    @RetryingTest(3)", "        Assumptions.assumeTrue(false);"]:
        assert not check_patch(diff("src/test/java/A.java", [line]), lang=java).allowed, line
    removed = diff("src/test/java/A.java", ["        // gone"], ["        assertTrue(watch.getSplitTime() > 0);"])
    assert "removes 1 assert" in check_patch(removed, lang=java).reason
    ok = diff("src/test/java/A.java", ["        Thread.sleep(50); // heisenhound-repro"])
    assert check_patch(ok, additive_only=True, lang=java).allowed



def test_java_qualified_and_static_import_cheats_are_blocked():
    """Seen while writing the Java toy e2e test: the annotation rule only matched `@Disabled`, so the fully
    qualified form and a statically imported assumption slipped through."""
    java = langs.get("java")
    for line in ["    @org.junit.jupiter.api.Disabled(\"flaky\")", "    @org.junit.Ignore",
                 "    @org.junitpioneer.jupiter.RetryingTest(3)", "        assumeTrue(false);",
                 "        assumingThat(isCi, () -> {});"]:
        assert not check_patch(diff("src/test/java/A.java", [line]), lang=java).allowed, line
    for line in ["        Thread.sleep(50); // heisenhound-repro", "        boolean assumed = presumeTrue(x);",
                 "        helper.assumeTrue(x);"]:
        assert check_patch(diff("src/test/java/A.java", [line]), lang=java).allowed, line

def test_python_policy_unchanged_by_default():
    py = diff("tests/test_x.py", ["    time.sleep(1)  # heisenhound-repro"])
    assert check_patch(py, additive_only=True).allowed
    assert not check_patch(diff("tests/test_x.py", ["@pytest.mark.flaky(reruns=3)"])).allowed


def test_find_js_and_java_tests(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "q.test.js").write_text(
        "const q = require('../lib/q');\ndescribe('queue', () => {\n  it('drains in order', async () => {\n"
        "    const x = { a: 1 };\n    expect(await q.run()).toEqual([1]);\n  });\n});\n", encoding="utf-8")
    s, e, src = langs.js_find_test(tmp_path, "test/q.test.js", "queue drains in order")
    assert (s, e) == (3, 6) and "toEqual" in src
    jdir = tmp_path / "src" / "test" / "java" / "p"
    jdir.mkdir(parents=True)
    (jdir / "ATest.java").write_text(
        "package p;\nclass ATest {\n  @Test\n  void testSplit() throws Exception {\n    if (x) { y(); }\n"
        "    assertTrue(z);\n  }\n}\n", encoding="utf-8")
    s, e, src = langs.java_find_test(tmp_path, "src/test/java/p/ATest.java", "testSplit")
    assert (s, e) == (3, 7) and src.strip().startswith("@Test")


def test_repeat_runner_counts_runs(tmp_path):
    """A fake 'test' that passes on even runs and fails on odd ones, counted by the JS adapter."""
    counter = tmp_path / "n.txt"
    counter.write_text("0", encoding="utf-8")
    script = tmp_path / "t.py"
    script.write_text(
        "import sys, pathlib\np = pathlib.Path(sys.argv[1]); n = int(p.read_text()) + 1; p.write_text(str(n))\n"
        "if n % 2: print('  0 passing (1ms)'); print('  1 failing'); print('  1) s\\n       t:\\n     Error: boom');"
        " print('      at Context.<anonymous> (test/a.test.js:3:5)'); sys.exit(1)\n"
        "print('  1 passing (1ms)')\n", encoding="utf-8")
    cmd = f'& "{sys.executable}" "{script}" "{counter}"'
    runner = langs.RepeatRunner(Path(tmp_path), cmd, langs.get("js"), timeout_s=60)
    st = runner.run("test/a.test.js::s t", 4)
    assert (st.passed, st.failed) == (2, 2)
    assert st.failures and st.failures[0].exception == "Error"
MOCHA_NESTED = """\
  1) session()
       req.session
         .cookie
           .originalMaxAge
             should equal original maxAge:
     Error: expected '2000' response body, got '1999'
      at error (node_modules/supertest/lib/test.js:301:13)
"""


def test_mocha_nested_suites_make_one_title():
    [f] = langs.get("js").parse_log("  session()\n    1) should equal original maxAge\n\n  0 passing\n  1 failing\n\n" + MOCHA_NESTED, None)
    assert f.test_name == "session() req.session .cookie .originalMaxAge should equal original maxAge"
    assert f.error_lines[0] == "Error: expected '2000' response body, got '1999'"
