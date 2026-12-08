# One image = model server (vLLM) + Forge AI platform.
# Built by GitHub Actions (no PC needed) and run on a rented GPU pod.
FROM vllm/vllm-openai:latest

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY backend /app/backend
COPY frontend /app/frontend
COPY deploy/start.sh /app/start.sh
RUN chmod +x /app/start.sh

ENV FORGE_DATA_DIR=/workspace/forge-data \
    HF_HOME=/workspace/hf-cache \
    FORGE_PORT=7860 \
    FORGE_MODEL_BASE_URL=http://127.0.0.1:8000/v1
EXPOSE 7860
ENTRYPOINT ["/app/start.sh"]
