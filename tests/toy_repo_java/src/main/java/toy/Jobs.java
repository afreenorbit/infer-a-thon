package toy;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.concurrent.CountDownLatch;

/**
 * A tiny background-job API with timing jitter, like a loaded CI machine.
 * Every third run (counted across JVMs in a temp file) is slow; the system property toy.delay=1 forces the slow path.
 */
public final class Jobs {

    public static final class Job {
        private volatile boolean done;
        private final CountDownLatch finished = new CountDownLatch(1);

        public boolean isDone() {
            return done;
        }

        public void await() throws InterruptedException {
            finished.await();
        }
    }

    private Jobs() {
    }

    static int nextRun() {
        String env = System.getenv("HH_TOY_COUNTER");
        Path f = env != null ? Paths.get(env) : Paths.get(System.getProperty("java.io.tmpdir"), "hh-toy-java-counter");
        int n = 0;
        try {
            n = Integer.parseInt(new String(Files.readAllBytes(f), StandardCharsets.UTF_8).trim());
        } catch (IOException | NumberFormatException e) {
            n = 0;
        }
        try {
            Files.write(f, String.valueOf(n + 1).getBytes(StandardCharsets.UTF_8));
        } catch (IOException e) {
            // counter is best effort
        }
        return n + 1;
    }

    public static Job runJob() {
        boolean slow = "1".equals(System.getProperty("toy.delay")) || nextRun() % 3 == 0;
        Job job = new Job();
        Thread worker = new Thread(() -> {
            try {
                Thread.sleep(slow ? 400 : 1);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            job.done = true;
            job.finished.countDown();
        });
        worker.setDaemon(true);
        worker.start();
        return job;
    }
}
