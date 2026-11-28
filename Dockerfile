FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py deck_forms.py ./
COPY templates ./templates
ENV PORT=8080 PYTHONDONTWRITEBYTECODE=1
USER nobody
EXPOSE 8080
# One worker only: sessions live in process memory.
CMD ["sh", "-c", "exec gunicorn --workers 1 --threads 16 --timeout 180 --no-control-socket --bind 0.0.0.0:${PORT} app:app"]
