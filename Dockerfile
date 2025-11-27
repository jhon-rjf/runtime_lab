FROM python:3.11-slim

# Install OpenJDK for Java execution. Use default-jdk-headless for portability.
RUN apt-get update && \
    apt-get install -y --no-install-recommends default-jdk-headless && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . /app

EXPOSE 8000

CMD ["python", "server.py"]
