# Audit API: upload a municipal bill PDF, get the findings back.
FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/Khoro2001/municipal-bill-auditor"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tesseract-ocr poppler-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY auditor/ auditor/
COPY seeds/ seeds/
RUN useradd --uid 10001 --no-create-home app
USER 10001
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "auditor.api:app", "--host", "0.0.0.0", "--port", "8000"]
