"""
try_models.py  -  which cheap model writes the best report? The same question, facts and sources for each of them; the names stay hidden until you have read.

    python STAGE_1/try_models.py "Dell ka kya haal chal raha hai?"

Opens STAGE_1/eval/reports/try/compare.html with the answers A, B, C ...; names, prices and seconds are in try/names.json.
"""
import json
import random
import sys
import time
import webbrowser

import agent as AG
import answer as A
import answers_page
import check_openrouter
import company_report as C
import report_page as P
import reports as RP
import retriever as R

OUT = C.OUT / "try"
MOST = 1.6                                                 # dollars per million written tokens; more would not pay for 110 companies
FAMILIES = ("openai/gpt-oss-120b", "anthropic/claude-haiku", "google/gemini", "deepseek/deepseek")


class Memory(dict):
    def put(self, key, value):
        self[key] = value


def candidates(models):
    """[(id, price in, price out)]: of each family the newest text model that is cheap enough."""
    out = []
    for f in FAMILIES:
        fit = []
        for m in models:
            price = m.get("pricing") or {}
            a, b = (1e6 * float(price.get(k) or 0) for k in ("prompt", "completion"))
            if m["id"].startswith(f) and ":" not in m["id"] and 0 < b <= MOST and not any(x in m["id"] for x in ("image", "audio", "tts", "embed", "live", "distill", "preview")):
                fit.append((m.get("created") or 0, m["id"], a, b))
        if fit:
            out.append(max(fit)[1:])
    return out


def counted(chain):
    """The chain adds up the characters it sends and gets, for a rough price."""
    chain.sent = chain.got = 0
    plain = chain.generate

    def generate(client, prompt, **k):
        used, text = plain(client, prompt, **k)
        chain.sent, chain.got = chain.sent + len(prompt) + len(k.get("system") or ""), chain.got + len(text)
        return used, text
    chain.generate = generate
    return chain


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Which one reads best?</title>
<style>body{margin:0;background:#fff;color:#15211d;font:18px/1.65 "Segoe UI",system-ui,sans-serif}nav{position:sticky;top:0;background:#0d3b33;padding:12px 24px;display:flex;gap:10px;align-items:center;color:#fff;flex-wrap:wrap}
button{font:inherit;font-weight:600;padding:6px 20px;border:0;border-radius:6px;background:#245a50;color:#fff;cursor:pointer}button[aria-pressed=true]{background:#5df0bd;color:#06231d}main{max-width:820px;margin:0 auto;padding:26px 24px 90px}
h3{font-size:23px;margin:34px 0 8px}table{border-collapse:collapse;font-size:16px}td,th{padding:6px 18px 6px 0;border-bottom:1px solid #ccd8d4;text-align:left}.tag{border:0;background:#e3efeb;color:#0a6150;font-size:12px;font-weight:400;padding:1px 6px;margin:0 2px}</style>
<nav><span>QUESTION</span>BUTTONS</nav><main>BODIES</main>
<script>const b=[...document.querySelectorAll('nav button')],m=[...document.querySelectorAll('article')];b.forEach((x,i)=>x.onclick=()=>{b.forEach((y,j)=>y.setAttribute('aria-pressed',i===j));m.forEach((y,j)=>y.hidden=i!==j);scrollTo(0,0)});b[0].click()</script></html>"""


def main():
    question = " ".join(sys.argv[1:]) or "Dell ka kya haal chal raha hai?"
    A.load_env()
    client = A.make_client()
    code, got = check_openrouter.ask("/models", client.openrouter_key)
    chosen = candidates(got.get("data") or [])
    if not chosen:
        raise SystemExit(f"OpenRouter gave no list of models ({code} {got.get('error')})")
    agent, retr = AG.Agent(str(C.HERE / "facts.db")), R.Retriever(str(C.HERE / "vector_store"))
    OUT.mkdir(parents=True, exist_ok=True)
    random.shuffle(chosen)
    names, answers = {}, {}
    print(f"{len(chosen)} models write the same report. Their names stay hidden, so that you judge only the text.\n")
    for letter, (model, a, b) in zip("ABCDEF", chosen):
        chain, t0 = counted(A.ModelChain(["or:" + model])), time.time()
        try:
            e = RP.answer(question, retr, client, chain, Memory(), agent, log=lambda m: None)
        except Exception as err:                           # noqa: BLE001  one model that refuses must not stop the others
            e = {"error": f"{type(err).__name__}: {err}"[:160]}
        cost = (chain.sent * a + chain.got * b) / 4e6
        names[letter] = {"model": model, "price": [round(a, 3), round(b, 3)], "seconds": round(time.time() - t0), "about_dollars": round(cost, 4), "error": (e or {}).get("error")}
        if e and e.get("report"):
            answers[letter] = e
            (OUT / f"{letter}.html").write_text(P.page(e), encoding="utf-8")
            (OUT / f"{letter}.json").write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{letter}: {len(e['answer'].split())} words, {len(e['removed'])} sentences taken out, {e.get('stayed_english') or 0} texts stayed English, {names[letter]['seconds']} s, about ${cost:.4f}")
        else:
            print(f"{letter}: no report ({names[letter]['error'] or 'empty'}), {names[letter]['seconds']} s")
        (OUT / "names.json").write_text(json.dumps(names, indent=1), encoding="utf-8")
    (OUT / "all.json").write_text(json.dumps({k: {"answer": e["answer"], "removed": e["removed"], **names[k]} for k, e in answers.items()}, ensure_ascii=False, indent=1), encoding="utf-8")
    text = PAGE.replace("QUESTION", answers_page.esc(question)).replace("BUTTONS", "".join(f"<button>{k}</button>" for k in answers)).replace("BODIES", "".join(f"<article>{answers_page.rendered(e['answer'])}</article>" for e in answers.values()))
    (OUT / "compare.html").write_text(text, encoding="utf-8")
    if answers:
        webbrowser.open((OUT / "compare.html").as_uri())


if __name__ == "__main__":
    main()
