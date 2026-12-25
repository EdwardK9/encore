FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt tzdata
COPY encore/ ./encore/
ENV DATA_DIR=/data TZ=Europe/London PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8477
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8477/health', timeout=4)"
CMD ["python", "-m", "encore"]
