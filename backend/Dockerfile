FROM python:3.12-slim

WORKDIR /app

# Set INSTALL_NLI=0 to skip the large sentence-transformers/torch runtime.
ARG INSTALL_NLI=1

COPY requirements.txt requirements-nli.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_NLI" = "1" ]; then pip install --no-cache-dir -r requirements-nli.txt; fi

COPY . .
# Normalise line endings so the entrypoint also runs when the build context was
# checked out on Windows (core.autocrlf=true turns the LF script into CRLF).
RUN sed -i 's/\r$//' docker-entrypoint.sh && chmod +x docker-entrypoint.sh

# Default to SQLite for local container runs; production sets a PostgreSQL URL.
ENV DATABASE_URL=sqlite:///./briefready.db
# Optional persistent HuggingFace cache so the NLI model is not re-downloaded.
ENV HF_HOME=/models/huggingface
# Single worker only: analysis locks and rate limiters are process-local (see
# docker-entrypoint.sh and docs/SECURITY_AND_RETENTION.md).
ENV WEB_CONCURRENCY=1
EXPOSE 8000

CMD ["./docker-entrypoint.sh"]
