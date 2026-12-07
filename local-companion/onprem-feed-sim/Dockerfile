FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1

RUN groupadd --gid 10001 appuser && \
    useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY --chown=10001:10001 concentrator.py /app/concentrator.py

USER 10001:10001

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python", "-B", "-X", "utf8", "/app/concentrator.py", "--healthcheck"]

ENTRYPOINT ["python", "-B", "-X", "utf8", "/app/concentrator.py"]
CMD ["--json"]
