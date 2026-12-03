# TechCorp Financial RAG: the web app and API in one container.
#
# The image holds the code and the embedding model only. The data (search index, facts database,
# 10-K PDFs, about 4 GB) is mounted at /data, or downloaded at the first start from a Hugging Face
# dataset when DATA_REPO is set (see docker/start.sh). API keys come from the environment, never the image.
#
#   docker build -t techcorp-rag .
#   docker run -p 7860:7860 --env-file .env -v "$PWD/STAGE_1:/data" techcorp-rag
#   open http://localhost:7860
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/hf \
    VECTOR_STORE=/data/vector_store FIN_DB=/data/facts.db PDF_DIR=/data/data/pdfs \
    ANSWER_CACHE=/data/answer_cache.json REQUEST_LOG=/data/logs/requests.jsonl \
    EMBED_ENGINE=onnx PORT=7860

WORKDIR /app

# No PyTorch: the embedding model runs on ONNX Runtime (same vectors, checked by STAGE_1/check_onnx.py),
# which keeps the image small and the app under 1 GB of memory.
COPY requirements-serve.txt .
RUN pip install -r requirements-serve.txt

# The model's ONNX export and tokenizer are baked in, so the container starts without downloading them.
RUN python -c "from huggingface_hub import hf_hub_download as d; [d('BAAI/bge-small-en-v1.5', f) for f in ('tokenizer.json', 'onnx/model.onnx', 'config.json')]" \
 && chmod -R a+rX /opt/hf

COPY STAGE_1/ STAGE_1/
COPY docker/start.sh /app/start.sh

# Hugging Face Spaces runs containers as user 1000; /data must be writable for the cache and logs.
RUN useradd -m -u 1000 app && mkdir -p /data && chown -R app /data /app && chmod +x /app/start.sh
USER app

EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"7860\")}/health', timeout=4)"
CMD ["/app/start.sh"]
