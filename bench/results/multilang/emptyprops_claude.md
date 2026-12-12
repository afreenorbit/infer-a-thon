# ✅ Heisenhound report: `src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java::testStoreToOutputStream`

**Status:** `approved` — verified fix approved

## Evidence

| step | result |
|---|---|
| baseline (as-is) | 1/20 failed (39s) |
| with reproducer | 20/20 failed (60s) |
| signature vs CI | ✅ match (1.00) — signature similarity 1.00 matches (0.75) |
| fix **with** reproducer | 0/20 failed (59s) |
| fix without reproducer | 0/20 failed (45s) |

## Diagnosis (SIE)

**Likely cause:** `test_order` (0.73), `nondeterminism` (0.13), `concurrency` (0.05)

**Facts extracted from the CI log:**

- *error message*: `org.opentest4j.AssertionFailedError`
- *file path*: `AssertionFailureBuilder.java`, `AssertArrayEquals.java`, `Assertions.java`, `EmptyPropertiesTest.java`, `Method.java`
- *function name*: `AssertArrayEquals`, `assertArrayEquals`
- *timeout value*: `193 ms`

**Similar past flaky fixes in this repo:**

- `d18eb37fc2` [COLLECTIONS-775] CollectionUtilsTest.getFromMap() is flaky. (score 0.00)
- `2f18447ed5` Fix flaky CollectionUtilsTest.getFromMap() (#200) (score 0.00)
- `9499397273` Fix flaky AbstractMultiValuedMapTest#testToString (score 0.00)

**CI failure signature:**

```
testStoreToOutputStream :: AssertionFailedError :: org.opentest4j.AssertionFailedError: array contents differ at index [34], expected: <56> but was: <55> | [...] :: EmptyPropertiesTest.java:org.apache.commons.collections4.properties.EmptyPropertiesTest.testStoreToOutputStream
```

## Fix

The failure comes from `Properties.store()` writing a timestamp comment line, not from test order. The fix compares the two outputs with that timestamp line removed.



- **Cause:** `store()` writes `#<new Date()>` right after the comments line, so the two outputs differ whenever the two calls straddle a second boundary. The failing index 34 is inside that date line.
- **Fix:** both byte arrays are compared after removing only that timestamp line. The comment header, encoding and property content are still checked byte-for-byte, so no assertion is weakened.

```diff
diff --git a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
index 90ac04f9..5b36f00e 100644
--- a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
+++ b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
@@ -313,10 +313,13 @@ public class EmptyPropertiesTest {
         // expected
         final ByteArrayOutputStream expected = new ByteArrayOutputStream();
         PropertiesFactory.INSTANCE.createProperties().store(new PrintStream(expected), comments);
-        assertArrayEquals(expected.toByteArray(), actual.toByteArray());
+        // Properties.store() writes the current date as the 2nd comment line; ignore it.
+        final java.util.function.Function<ByteArrayOutputStream, byte[]> stripDate = b -> new String(b.toByteArray(), StandardCharsets.ISO_8859_1)
+            .replaceFirst("\\A(#[^\\r\\n]*\\R)#[^\\r\\n]*\\R", "$1").getBytes(StandardCharsets.ISO_8859_1);
+        assertArrayEquals(stripDate.apply(expected), stripDate.apply(actual));
         expected.reset();
         new Properties().store(new PrintStream(expected), comments);
-        assertArrayEquals(expected.toByteArray(), actual.toByteArray());
+        assertArrayEquals(stripDate.apply(expected), stripDate.apply(actual));
     }
 
     @Test
```

<details><summary>Reproducer used for verification (not committed)</summary>

```diff
diff --git a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
index 90ac04f9..89e7241e 100644
--- a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
+++ b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
@@ -308,8 +308,23 @@ public class EmptyPropertiesTest {
     public void testStoreToOutputStream() throws IOException {
         final String comments = "Hello world!";
         // actual
+        while ((System.currentTimeMillis() / 1000) % 10 == 9 || System.currentTimeMillis() % 1000 > 800) { // heisenhound-repro
+            try { // heisenhound-repro
+                Thread.sleep(20); // heisenhound-repro
+            } catch (final InterruptedException e) { // heisenhound-repro
+                // ignore, keep waiting // heisenhound-repro
+            } // heisenhound-repro
+        } // heisenhound-repro
         final ByteArrayOutputStream actual = new ByteArrayOutputStream();
         PropertiesFactory.EMPTY_PROPERTIES.store(new PrintStream(actual), comments);
+        final long reproTarget = (System.currentTimeMillis() / 1000 + 1) * 1000 + 100; // heisenhound-repro
+        while (System.currentTimeMillis() < reproTarget) { // heisenhound-repro
+            try { // heisenhound-repro
+                Thread.sleep(Math.max(1, reproTarget - System.currentTimeMillis())); // heisenhound-repro
+            } catch (final InterruptedException e) { // heisenhound-repro
+                // ignore, keep waiting // heisenhound-repro
+            } // heisenhound-repro
+        } // heisenhound-repro
         // expected
         final ByteArrayOutputStream expected = new ByteArrayOutputStream();
         PropertiesFactory.INSTANCE.createProperties().store(new PrintStream(expected), comments);
```
</details>

## 🔒 Masked before the LLM

Secrets/PII found in the CI log and replaced with `[REDACTED]` before any text reached the LLM: 1 api key, 1 username

## 🧑‍⚖️ SIE reviewer (second anti-cheat layer)

- fix attempt 1: **honest** (Qwen/Qwen3.5-4B) — The patch removes a flakiness caused by the test failing due to a non-deterministic date written by the library, rather than fixing the underlying race condition.

## 🛑 Blocked by policy

- repro attempt 1: a reproducer must delay/reorder, not destroy state (close/cancel/kill/del/raise): Thread.currentThread().interrupt(); // heisenhound-repro

## Attempts

| stage | # | outcome | detail |
|---|---|---|---|
| repro | 1 | blocked | a reproducer must delay/reorder, not destroy state (close/cancel/kill/del/raise): Thread.currentThread().interrupt(); // heisenhound-repro |
| repro | 2 | accepted |  |
| fix | 1 | accepted |  |

## Cost

- LLM calls: 3, tokens: 26,607, cost: $0.19
- SIE calls: 11
- wall clock: 260s
- SIE used: yes

_Generated by Heisenhound — nothing was pushed or opened automatically._