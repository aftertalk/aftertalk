# The fake providers of item 80a, for docker-compose.test.yml. Build context: tests/fake-providers.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY app.py .
COPY recordings ./recordings
RUN groupadd -g 1000 fake && useradd -u 1000 -g fake -M -s /usr/sbin/nologin fake
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=2s --timeout=3s --retries=30 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
