FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir 'smbprotocol>=1.15,<2'
WORKDIR /app
COPY worker.py nas.py web.py /app/
COPY static /app/static
CMD ["python", "/app/worker.py"]
