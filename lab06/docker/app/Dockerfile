FROM azul/zulu-openjdk:25 AS build

WORKDIR /workspace
COPY . .

RUN chmod +x gradlew \
    && ./gradlew bootJar --no-daemon \
    && cp "$(find build/libs -maxdepth 1 -type f ! -name '*-plain.jar' -print -quit)" /tmp/app.jar

FROM azul/zulu-openjdk:25-jre

WORKDIR /app
COPY --from=build /tmp/app.jar /app/app.jar
ADD --checksum=sha256:e43a270df53c6f423e0ab157be9c27ccc01d5dc3232e162fe54777573db2f149 https://repo.maven.apache.org/maven2/io/opentelemetry/javaagent/opentelemetry-javaagent/2.33.1/opentelemetry-javaagent-2.33.1.jar /app/opentelemetry-javaagent.jar

EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
