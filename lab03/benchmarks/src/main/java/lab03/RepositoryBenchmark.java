package lab03;

import java.util.concurrent.TimeUnit;
import org.openjdk.jmh.annotations.*;

@State(Scope.Thread)
@BenchmarkMode(Mode.SampleTime)
@OutputTimeUnit(TimeUnit.NANOSECONDS)
public class RepositoryBenchmark {
    @Param({"1000", "10000"}) public int size;
    @Param({"20"}) public int pageSize;
    private DatabaseFixture fixture;

    @Setup(Level.Trial)
    public void setup() { fixture = new DatabaseFixture(size, pageSize); }

    @TearDown(Level.Trial)
    public void teardown() { if (fixture != null) fixture.close(); }

    @Benchmark public Object detail_jpa() { return fixture.detailJpa(); }
    @Benchmark public Object detail_sql() { return fixture.detailSql(); }
    @Benchmark public Object search_jpa() { return fixture.searchJpa(); }
    @Benchmark public Object search_sql() { return fixture.searchSql(); }
    @Benchmark public void download_jpa() { fixture.downloadJpa(); }
    @Benchmark public void download_sql() { fixture.downloadSql(); }
    @Benchmark public Object mixed_jpa() { return fixture.mixedJpa(); }
    @Benchmark public Object mixed_sql() { return fixture.mixedSql(); }
}
