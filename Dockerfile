FROM python:3.12-slim

WORKDIR /app
# PYTHONPATH lets the pages in ui/ import the app package.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app

COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock

COPY . .

# Run as a normal user. The Chroma folder must belong to that user before the volume is mounted.
RUN useradd --create-home appuser && mkdir -p chroma_db && chown appuser:appuser chroma_db
USER appuser

EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"]

CMD ["sh", "-c", "python -m scripts.init_db && exec streamlit run ui/main.py --server.address=0.0.0.0 --server.port=8501 --server.headless=true"]
