# Background workload generator (Stage 7). Build context: testbed/loadgen.
FROM python:3.12-alpine
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir asyncpg==0.32.0 && mkdir -p /run/loadgen
COPY loadgen.py /app/loadgen.py
# Not root: the generator needs no privileges.
RUN adduser -D -u 10001 loadgen && chown loadgen /run/loadgen
USER loadgen
CMD ["python", "/app/loadgen.py"]
