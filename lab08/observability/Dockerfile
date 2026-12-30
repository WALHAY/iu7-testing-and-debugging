FROM azul/zulu-openjdk:25-jre
WORKDIR /app
COPY app.jar /app/app.jar
COPY opentelemetry-javaagent.jar /app/opentelemetry-javaagent.jar
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
