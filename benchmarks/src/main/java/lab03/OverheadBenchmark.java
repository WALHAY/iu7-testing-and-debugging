package lab03;

import java.util.concurrent.TimeUnit;
import org.openjdk.jmh.annotations.*;

@BenchmarkMode({Mode.AverageTime, Mode.SampleTime})
@OutputTimeUnit(TimeUnit.NANOSECONDS)
public class OverheadBenchmark {
    // AverageTime estimates the harness floor; SampleTime includes the sampling timer.
    @Benchmark
    public void empty() {}
}
