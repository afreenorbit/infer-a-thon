package toy;

import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class JobsTest {

    @Test
    void jobFinishes() throws Exception {
        Jobs.Job job = Jobs.runJob();
        Thread.sleep(100); // assumes the job is done within 100 ms
        assertTrue(job.isDone(), "job not finished in time");
    }
}
