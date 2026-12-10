"""Check the Groq rate limit: sends one tiny request and shows Groq's own reply.

Run:     python STAGE_1/check_groq.py                 (any capacity left?)
         python STAGE_1/check_groq.py --need 5000     (room for one full answer? if not, when)
         python STAGE_1/check_groq.py qwen/qwen3.8-27b --need 5000   (judge model)
Reads GROQ_API_KEY from the repo-root .env (never paste keys anywhere else).
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ap = argparse.ArgumentParser(description="Check the Groq rate limit")
ap.add_argument("model", nargs="?", default="openai/gpt-oss-120b")
ap.add_argument("--need", type=int, default=1,
                help="ask for room for this many tokens (e.g. 5000 = one answer). The model only writes 'OK', so "
                     "the real cost is tiny; if there is no room, Groq gives the exact wait time")
ARGS = ap.parse_args()
MODEL = ARGS.model


def load_key():
    key = os.environ.get("GROQ_API_KEY")
    if key:
        return key
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("GROQ_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("GROQ_API_KEY not found in .env")


req = urllib.request.Request(
    "https://api.groq.com/openai/v1/chat/completions",
    data=json.dumps({"model": MODEL, "max_tokens": ARGS.need,
                     "messages": [{"role": "user", "content": "Reply with the single word OK."}]}).encode(),
    headers={"Authorization": f"Bearer {load_key()}",
             "Content-Type": "application/json",
             # Cloudflare returns 403/1010 to the default "Python-urllib" agent
             "User-Agent": "techcorp-rag-check/1.0"},
)
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        print(f"{MODEL}: OK -- {ARGS.need} tokens available, the evaluation can run")
        for h in ("x-ratelimit-remaining-tokens", "x-ratelimit-remaining-requests"):
            print(f"  {h}: {r.headers.get(h)}")
except urllib.error.HTTPError as e:
    body = e.read().decode(errors="replace")
    try:
        msg = json.loads(body)["error"]["message"]
    except Exception:
        msg = body
    print(f"{MODEL}: HTTP {e.code}")
    print(f"  retry-after: {e.headers.get('retry-after')} sec")
    print(f"  Groq message: {msg}")