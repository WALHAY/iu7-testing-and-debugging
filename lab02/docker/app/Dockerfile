FROM azul/zulu-openjdk:25 AS build

WORKDIR /workspace
COPY . .

RUN chmod +x gradlew \
    && ./gradlew bootJar --no-daemon \
    && cp "$(find build/libs -maxdepth 1 -type f ! -name '*-plain.jar' -print -quit)" /tmp/app.jar

FROM azul/zulu-openjdk:25-jre

WORKDIR /app
COPY --from=build /tmp/app.jar /app/app.jar

EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
