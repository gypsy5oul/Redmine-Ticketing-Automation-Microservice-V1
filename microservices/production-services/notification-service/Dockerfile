FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && \
    apt-get install -y gcc postgresql-client && \
    rm -rf /var/lib/apt/lists/*

# Install shared dependencies
COPY shared/requirements.txt /app/shared-requirements.txt
RUN pip install --no-cache-dir -r /app/shared-requirements.txt

# Install service-specific dependencies
COPY production-services/notification-service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy shared module
COPY shared /app/shared

# Copy service code
COPY production-services/notification-service/main.py .

# Expose service port
EXPOSE 8012

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8012/health', timeout=5)"

# Run
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8012"]
