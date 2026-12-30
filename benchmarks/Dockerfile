FROM azul/zulu-openjdk:25@sha256:04ed44f07bdb2330861dab4c7c1755b3fb86c0bb01f163dbcc123af05790a891 AS build
WORKDIR /workspace
COPY gradlew build.gradle settings.gradle ./
COPY gradle ./gradle
COPY layers ./layers
COPY benchmarks/build.gradle ./benchmarks/
COPY benchmarks/src ./benchmarks/src
COPY sql/init.sql ./sql/init.sql
RUN --mount=type=cache,target=/root/.gradle chmod +x gradlew && ./gradlew --no-daemon :benchmarks:installDist

FROM azul/zulu-openjdk:25-jre@sha256:5b2f19bee85c2067fde01edb55a626b6a7bc6b8197ad1d80b9d03d1483dc3a55
WORKDIR /benchmarks
COPY --from=build /workspace/benchmarks/build/install/benchmarks ./
ENTRYPOINT ["/benchmarks/bin/benchmarks"]
