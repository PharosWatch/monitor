FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
RUN useradd --system --uid 10003 mon && mkdir /data && chown mon /data
USER mon
ENTRYPOINT ["zlwd-monitor"]
CMD ["--config", "/data/config.toml"]
