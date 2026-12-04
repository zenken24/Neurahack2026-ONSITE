FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
# Read-only inputs: Data_Pack originals + A's generated history (data/). Case DB lives on the /data volume.
COPY Data_Pack/ Data_Pack/
COPY data/ data/
COPY web/mock.json web/mock.json
COPY server/ server/
RUN chmod -R a+rX /app && useradd -r -u 10001 app && mkdir -p /var/lib/nrw && chown app /var/lib/nrw
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "server.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
