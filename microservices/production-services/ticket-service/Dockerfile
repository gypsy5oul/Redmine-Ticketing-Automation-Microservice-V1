FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Copy shared requirements first (needed by service requirements.txt)
# Service requirements.txt uses "../../shared/requirements.txt" which resolves to /shared/requirements.txt
COPY shared/requirements.txt /shared/requirements.txt

# Copy service requirements
COPY production-services/ticket-service/requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy shared utilities (authentication and logging)
COPY shared /app/shared

# Copy application code
COPY production-services/ticket-service/main.py .
COPY production-services/ticket-service/smart_routing.py .

# Expose the service port
EXPOSE 8002

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8002/health', timeout=5)"

# Run the application
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002"]
