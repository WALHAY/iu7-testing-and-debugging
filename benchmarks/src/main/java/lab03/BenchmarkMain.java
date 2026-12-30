package lab03;

import java.io.PrintWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import org.openjdk.jmh.annotations.Mode;
import org.openjdk.jmh.results.RunResult;
import org.openjdk.jmh.results.format.ResultFormatFactory;
import org.openjdk.jmh.results.format.ResultFormatType;
import org.openjdk.jmh.runner.Runner;
import org.openjdk.jmh.runner.options.OptionsBuilder;
import org.openjdk.jmh.runner.options.TimeValue;

public final class BenchmarkMain {
    private BenchmarkMain() {}
    private record Job(String name, String size, Mode mode) {}

    public static void main(String[] args) throws Exception {
        if (args.length != 7) {
            throw new IllegalArgumentException("output warmupIterations measurementIterations timeMs sizes pageSize seed");
        }
        Path output = Path.of(args[0]);
        int warmups = Integer.parseInt(args[1]);
        int measurements = Integer.parseInt(args[2]);
        int timeMs = Integer.parseInt(args[3]);
        String[] sizes = args[4].split(",");
        int pageSize = Integer.parseInt(args[5]);
        long seed = Long.parseLong(args[6]);
        if (warmups < 1 || measurements < 1 || timeMs < 1 || pageSize < 1) {
            throw new IllegalArgumentException("Parameters must be positive");
        }
        Files.createDirectories(output);
        List<Job> jobs = new ArrayList<>();
        for (String size : sizes) {
            if (Integer.parseInt(size) <= pageSize) throw new IllegalArgumentException("size must exceed pageSize");
            for (String scenario : List.of("detail", "search", "download", "mixed")) {
                for (String backend : List.of("jpa", "sql")) {
                    jobs.add(new Job("RepositoryBenchmark." + scenario + "_" + backend, size, Mode.SampleTime));
                }
            }
        }
        jobs.add(new Job("OverheadBenchmark.empty", "", Mode.AverageTime));
        jobs.add(new Job("OverheadBenchmark.empty", "", Mode.SampleTime));
        Collections.shuffle(jobs, new Random(seed));
        List<RunResult> results = new ArrayList<>();
        try (var csv = new PrintWriter(Files.newBufferedWriter(output.resolve("phases.csv")))) {
            csv.println("benchmark,mode,size,page_size,started_ms,measurement_started_ms,finished_ms,"
                    + "warmup_operations,measurement_operations,teardown_operations,total_operations");
            for (Job job : jobs) {
                var builder = new OptionsBuilder()
                        .include("^lab03\\." + job.name().replace(".", "\\.") + "$")
                        .mode(job.mode()).threads(1).forks(1)
                        .warmupIterations(warmups).warmupTime(TimeValue.milliseconds(timeMs))
                        .measurementIterations(measurements).measurementTime(TimeValue.milliseconds(timeMs))
                        .syncIterations(false).shouldFailOnError(true)
                        .jvmArgs("-Xms256m", "-Xmx256m", "-XX:+UseSerialGC", "-XX:ActiveProcessorCount=1");
                if (!job.size().isEmpty()) builder.param("size", job.size()).param("pageSize", args[5]);
                var runs = new Runner(builder.build()).run();
                results.addAll(runs);
                for (var run : runs) {
                    for (var fork : run.getBenchmarkResults()) {
                        var meta = fork.getMetadata();
                        csv.printf(Locale.ROOT, "%s,%s,%s,%s,%d,%d,%d,%d,%d,0,%d%n",
                                run.getParams().getBenchmark(), run.getParams().getMode().shortLabel(),
                                job.size(), job.size().isEmpty() ? "" : args[5],
                                meta.getStartTime(), meta.getMeasurementTime(), meta.getStopTime(),
                                meta.getWarmupOps(), meta.getMeasurementOps(),
                                meta.getWarmupOps() + meta.getMeasurementOps());
                    }
                }
                csv.flush();
            }
        }
        ResultFormatFactory.getInstance(ResultFormatType.JSON, output.resolve("jmh.json").toString()).writeOut(results);
    }
}
