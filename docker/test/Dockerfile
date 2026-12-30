FROM azul/zulu-openjdk:25

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl python3 tcpdump \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY . .

RUN chmod +x gradlew

ENTRYPOINT ["./gradlew"]
