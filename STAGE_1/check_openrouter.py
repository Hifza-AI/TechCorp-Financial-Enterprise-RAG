"""Check OpenRouter: how much credit is left, and does one tiny request go through? Reads OPENROUTER_API_KEY from .env and never prints it.

    python STAGE_1/check_openrouter.py
"""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import answer as A                                         # noqa: E402


def ask(path, key, body=None):
    """(http status, reply as a dict)"""
    req = urllib.request.Request(A.OPENROUTER_URL + path, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": A._groq_msg(e.read().decode("utf-8", "replace"))}


def main():
    A.load_env()
    key = getattr(A.make_client(), "openrouter_key", None)
    if not key:
        raise SystemExit("OPENROUTER_API_KEY is not in .env")
    code, r = ask("/credits", key)
    d = r.get("data") or {}
    print(f"credit: ${d.get('total_credits', 0) - d.get('total_usage', 0):.2f} left of ${d.get('total_credits', 0):.2f}" if d else f"credit: not shown ({code} {r.get('error')})")
    d = ask("/key", key)[1].get("data") or {}
    print(f"this key: used ${d.get('usage') or 0:.2f}, limit {d.get('limit')}, left {d.get('limit_remaining')}")
    code, r = ask("/chat/completions", key, {"model": "openai/gpt-oss-120b", "max_tokens": 7000, "messages": [{"role": "user", "content": "Say OK"}]})
    print("test request:", "works" if code == 200 else f"{code} {r.get('error')}")


if __name__ == "__main__":
    main()
