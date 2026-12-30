"""Upload the data the app needs to a Hugging Face dataset, so a container (Hugging Face Space, Azure, Docker)
can download it at start (see docker/start.sh).

    python STAGE_1/upload_data.py                  # uploads to <your user>/techcorp-rag-data (private)
    python STAGE_1/upload_data.py --check          # only lists what would be uploaded and the size

Uploads vector_store/, facts.db and data/pdfs/ (about 4 GB). The token is read from HF_TOKEN in .env and needs
write access. The upload is resumable: if it stops, run the same command again and it continues.
"""
import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
PARTS = ["vector_store/**", "facts.db", "printed_tables.db", "reasons.db", "data/pdfs/**"]


def size_of(paths):
    return sum(p.stat().st_size for p in paths if p.is_file())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=None, help="dataset id, default <your user>/techcorp-rag-data")
    ap.add_argument("--public", action="store_true", help="make the dataset public (default private)")
    ap.add_argument("--check", action="store_true", help="list what would be uploaded, upload nothing")
    a = ap.parse_args()

    files = [HERE / "facts.db", HERE / "printed_tables.db", *(HERE / "vector_store").rglob("*"), *(HERE / "data" / "pdfs").rglob("*.pdf")]
    files = [f for f in files if f.is_file()]
    missing = [p for p in ("vector_store/index.faiss", "facts.db", "printed_tables.db") if not (HERE / p).exists()]
    print(f"{len(files)} files, {size_of(files) / 1e9:.2f} GB")
    if missing:
        sys.exit(f"Missing: {', '.join(missing)}. Run this from the repo with the data in STAGE_1.")
    if a.check:
        return

    import answer as A
    A.load_env()
    token = os.environ.get("HF_TOKEN")
    if not token:
        sys.exit("HF_TOKEN is not set. Put HF_TOKEN=hf_... in the .env file at the repo root.")
    from huggingface_hub import HfApi
    api = HfApi(token=token)
    user = api.whoami()["name"]
    repo = a.repo or f"{user}/techcorp-rag-data"
    api.create_repo(repo, repo_type="dataset", private=not a.public, exist_ok=True)
    print(f"Uploading to https://huggingface.co/datasets/{repo} ({'public' if a.public else 'private'}) ...")
    print("This can take an hour or more. If it stops, run the same command again; it continues.\n")
    api.upload_large_folder(repo_id=repo, repo_type="dataset", folder_path=str(HERE), allow_patterns=PARTS)
    print(f"\nDone: https://huggingface.co/datasets/{repo}")


if __name__ == "__main__":
    main()
