FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --gid 10001 newspaper && useradd --uid 10001 --gid 10001 --no-create-home newspaper
COPY --chown=newspaper:newspaper *.py sources.yaml ./
COPY --chown=newspaper:newspaper services/ ./services/
COPY --chown=newspaper:newspaper database/ ./database/
COPY --chown=newspaper:newspaper templates/ ./templates/
RUN mkdir -p /app/output && chown newspaper:newspaper /app/output

USER newspaper
CMD ["python", "main.py"]
