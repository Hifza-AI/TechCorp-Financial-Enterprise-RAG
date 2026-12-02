#!/bin/sh
# Start the app. If the data is missing and DATA_REPO names a Hugging Face dataset, download it first.
set -e
if [ ! -f /data/vector_store/index.faiss ]; then
  if [ -n "$DATA_REPO" ]; then
    echo "Downloading data from the Hugging Face dataset $DATA_REPO ..."
    python - <<'PY'
import os
from huggingface_hub import snapshot_download
snapshot_download(repo_id=os.environ["DATA_REPO"], repo_type="dataset", local_dir="/data",
                  token=os.environ.get("HF_TOKEN") or None)
PY
  else
    echo "No data at /data. Mount the STAGE_1 folder at /data, or set DATA_REPO to a Hugging Face dataset." >&2
    exit 1
  fi
fi
mkdir -p /data/logs
exec python -m uvicorn api:app --app-dir /app/STAGE_1 --host 0.0.0.0 --port "${PORT:-7860}"
