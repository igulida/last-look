# Last Look, a single dependency-free stdlib server plus the Mistral SDK for the live calls.
# The API key is NEVER baked into the image; pass it at runtime (see docker-compose.yml / README).
FROM python:3.12-slim

WORKDIR /app

# the only runtime dependency that matters: the Mistral SDK for OCR + extraction.
# Pinned to 1.12.x: the 2.x rewrite dropped the top-level `from mistralai import Mistral` export.
RUN pip install --no-cache-dir "mistralai==1.12.4"

# the engine, the web surface, and the synthetic scenario (the document images are pre-rendered)
COPY src/ src/
COPY web/ web/
COPY scenarios/ scenarios/
COPY serve.py .

ENV PYTHONPATH=/app/src
# bind 0.0.0.0 and honour the platform's $PORT (Cloud Run injects PORT, defaults to 8080).
ENV HOST=0.0.0.0
EXPOSE 8080

# serve.py reads HOST and PORT from the env (PORT is set by Cloud Run; 8200 locally if unset).
CMD ["python", "serve.py"]
