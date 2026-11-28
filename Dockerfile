# Image tag must match the playwright version in requirements.txt
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN playwright install --with-deps chromium
COPY app.py sarvam.py form_rules.json ./
COPY templates ./templates
RUN mkdir -p /data && chown pwuser:pwuser /data && chmod 700 /data
ENV BROWSER_MODE=headless DATA_DIR=/data PORT=8080 PYTHONDONTWRITEBYTECODE=1
USER pwuser
EXPOSE 8080
# One worker only: sessions live in process memory. Threads are required because the
# server's own browser calls back into /mock-portal on the same process.
CMD ["sh", "-c", "exec gunicorn --workers 1 --threads 16 --timeout 180 --no-control-socket --bind 0.0.0.0:${PORT} app:app"]
