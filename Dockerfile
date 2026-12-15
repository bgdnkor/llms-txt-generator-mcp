FROM python:3.12-slim

LABEL io.modelcontextprotocol.server.name="io.github.bgdnkor/llms-txt-generator-mcp"
LABEL org.opencontainers.image.source="https://github.com/bgdnkor/llms-txt-generator-mcp"
LABEL org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY extractor.py generator.py mcp_server.py ./

RUN useradd --create-home --shell /usr/sbin/nologin mcpuser
USER mcpuser

ENTRYPOINT ["python3", "mcp_server.py"]
