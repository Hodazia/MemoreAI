# Build from the REPO ROOT (so COPY paths match):
#   docker build --platform linux/arm64 -f deployment/agentcore/Dockerfile -t telegram-agentcore .
# AgentCore Runtime is ARM64 by default and serves HTTP on port 8080.
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app \
    AGENTCORE_PORT=8080

WORKDIR /app

COPY deployment/agentcore/requirements.txt /app/deployment/agentcore/requirements.txt
RUN pip install --no-cache-dir -r /app/deployment/agentcore/requirements.txt

# Copy code explicitly (never .env). Wildcard *.py cannot match dotfiles like .env.
COPY deployment/__init__.py /app/deployment/__init__.py
COPY deployment/agentcore/__init__.py /app/deployment/agentcore/__init__.py
COPY deployment/agentcore/*.py /app/deployment/agentcore/
COPY deployment/agentcore/tools /app/deployment/agentcore/tools

RUN useradd -m -u 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

CMD ["python", "deployment/agentcore/app.py"]
