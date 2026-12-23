FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright GL_DATA=/data
WORKDIR /opt/guanlan
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps chromium --only-shell && chmod -R a+rX /ms-playwright && useradd -m -u 10001 guanlan && mkdir -p /data && chown guanlan /data
COPY migrate.py reports.py app.py archive.py national.py index.html directory.json ./
USER guanlan
CMD ["python","app.py"]
