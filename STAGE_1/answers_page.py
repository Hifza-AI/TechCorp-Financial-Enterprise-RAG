"""
answers_page.py  -  the saved answers of check_all.py as one web page: choose a question on the left, read the answer on the right, open its
sources, and mark it (good, incomplete, wrong). The marks stay in the browser; one button copies them as text.
"""
import html
import json
import re
from pathlib import Path

TOOL_WORDS = {"sir": "Sir's questions", "sector": "Sector", "place": "Company against its sector", "pair": "Comparison", "advice": "Invest or not",
              "why": "Why did profit move", "number": "One number", "company": "Company analysis"}


def esc(x):
    return html.escape(str(x if x is not None else ""), quote=False)


def line(x):
    x = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(x))
    return re.sub(r"\[([SDF]\d*)\]", r'<button class="tag" data-tag="\1">\1</button>', x)


def rendered(text):
    """The simple markdown of an answer (headings, bold, lists, tables) as HTML."""
    out, table, items = [], [], []

    def close():
        if table:
            head, *rest = table
            cells = lambda r, t: "".join(f'<{t}{" class=num" if i and re.match(r"^(?:<b>)?[-+$]?[$]?[0-9]", c) else ""}>{c}</{t}>' for i, c in enumerate(r))
            out.append(f'<div class="wide"><table><thead><tr>{cells(head, "th")}</tr></thead><tbody>' + "".join(f"<tr>{cells(r, 'td')}</tr>" for r in rest) + "</tbody></table></div>")
            table.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>")
            items.clear()
    for x in (text or "").split("\n"):
        x = x.strip()
        if x.startswith("|"):
            if items:
                close()
            if not re.fullmatch(r"[|\s:-]+", x):
                table.append([line(c.strip()) for c in x.strip("|").split("|")])
            continue
        point = re.match(r"(?:[-*\u2022]|\d+[.)])\s+(.*)", x)
        if point:
            if table:
                close()
            items.append(line(point[1]))
            continue
        close()
        head = re.match(r"(#+)\s+(.*)", x) or re.fullmatch(r"(\*\*)([^*]{2,60}?):?\*\*", x)
        if head:
            level = 4 if head[1].startswith("###") else 3
            out.append(f"<h{level}>{line(head[2])}</h{level}>")
        elif x:
            out.append(f"<p>{line(x)}</p>")
    close()
    return "".join(out)


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>All answers, for reading and marking</title>
<style>
:root{--bg:#ffffff;--side:#eef3f1;--ink:#14211d;--soft:#53645e;--line:#cfdad6;--link:#0a6150;--on:#d6e7e1;--good:#17703f;--half:#8a5a00;--bad:#a8261f;--warn:#fdf1d3}
@media(prefers-color-scheme:dark){:root{--bg:#14191a;--side:#1a2223;--ink:#e6edea;--soft:#9db0a9;--line:#314041;--link:#7fd0bb;--on:#263c38;--good:#7fd19f;--half:#e8bd62;--bad:#f39a92;--warn:#3a3118}}
*{box-sizing:border-box}html,body{height:100%}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 "Segoe UI",system-ui,sans-serif}
button,select,input,textarea{font:inherit;color:inherit}:focus-visible{outline:2px solid var(--link);outline-offset:2px}
.app{display:grid;grid-template-columns:350px minmax(0,1fr);height:100%}
aside{background:var(--side);border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
.find{padding:16px;display:grid;gap:8px;border-bottom:1px solid var(--line)}.find h1{font-size:18px;margin:0}
.find input,.find select{width:100%;padding:8px 10px;background:var(--bg);border:1px solid var(--line);border-radius:4px}
.count{color:var(--soft);font-size:14px;margin:0}
#list{overflow:auto;flex:1;margin:0;padding:0;list-style:none}
#list button{display:block;width:100%;text-align:left;background:none;border:0;border-bottom:1px solid var(--line);padding:10px 16px;cursor:pointer;line-height:1.4}
#list button:hover{background:var(--on)}#list button[aria-current=true]{background:var(--on);box-shadow:inset 4px 0 0 var(--link)}
#list small{display:block;color:var(--soft);font-size:13px}#list .good{color:var(--good)}#list .half{color:var(--half)}#list .bad{color:var(--bad)}
main{overflow:auto;padding:28px 36px 90px}.read{max-width:860px}
.read h2{font-size:25px;line-height:1.3;margin:0 0 4px;text-wrap:balance}.meta{color:var(--soft);margin:0 0 18px;font-size:14px}
.read h3{font-size:19px;margin:28px 0 6px}.read h4{font-size:16px;margin:20px 0 4px}.read p{margin:0 0 12px;max-width:75ch}.read ul{padding-left:20px;margin:0 0 14px;max-width:75ch}.read li{margin-bottom:8px}
.look{background:var(--warn);padding:10px 14px;border-radius:4px;margin:0 0 18px;font-size:15px}
.wide{overflow-x:auto;margin:0 0 16px}table{border-collapse:collapse;font-size:14.5px;font-variant-numeric:tabular-nums}th,td{text-align:left;vertical-align:top;padding:7px 14px 7px 0;border-bottom:1px solid var(--line)}th{font-weight:600}.num{text-align:right;white-space:nowrap}
.tag{border:0;background:none;color:var(--link);font-size:12px;padding:0 1px;cursor:pointer;position:relative;top:-.35em;line-height:1;text-decoration:underline}
.verdict{border-top:1px solid var(--line);margin-top:28px;padding-top:18px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.verdict button,.copy{padding:7px 14px;background:var(--bg);border:1px solid var(--line);border-radius:4px;cursor:pointer}.verdict button[aria-pressed=true]{color:var(--bg);border-color:transparent}
.verdict .good[aria-pressed=true]{background:var(--good)}.verdict .half[aria-pressed=true]{background:var(--half)}.verdict .bad[aria-pressed=true]{background:var(--bad)}
.verdict textarea{flex-basis:100%;min-height:64px;padding:8px 10px;background:var(--bg);border:1px solid var(--line);border-radius:4px}
details{border-top:1px solid var(--line);padding:10px 0}summary{cursor:pointer;color:var(--link)}details pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.55 inherit;font-family:inherit;margin:10px 0 0}
.step{display:flex;gap:8px;margin-top:22px}.step button{padding:7px 14px;background:none;border:1px solid var(--line);border-radius:4px;cursor:pointer}
@media(max-width:820px){.app{display:block;height:auto}aside{border-right:0}#list{max-height:38vh}main{padding:22px 16px 70px}}
.open{color:var(--link);font-weight:600}</style></head><body>
<div class="app"><aside><div class="find"><h1>All answers</h1>
<input id="q" type="search" placeholder="Company or words" aria-label="Search">
<select id="tool" aria-label="Kind of question"></select><select id="state" aria-label="State"><option value="">Every answer</option><option value="look">Read these first</option><option value="none">Not marked yet</option><option value="good">Marked good</option><option value="half">Marked incomplete</option><option value="bad">Marked wrong</option></select>
<p class="count" id="count"></p><button class="copy" id="copy">Copy my marks</button></div><ul id="list"></ul></aside><main><div class="read" id="read"></div></main></div>
<script type="application/json" id="data">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent),$=i=>document.getElementById(i),KEY='techcorp-marks';let M={},at=0,shown=[];
try{M=JSON.parse(localStorage.getItem(KEY)||'{}')}catch(e){}
const keep=()=>{try{localStorage.setItem(KEY,JSON.stringify(M))}catch(e){}},W={good:'good',half:'incomplete',bad:'wrong'},esc=s=>String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;');
$('tool').innerHTML='<option value="">Every kind of question</option>'+D.tools.map(([k,w,n])=>`<option value="${k}">${esc(w)} (${n})</option>`).join('');
function list(){const q=$('q').value.toLowerCase(),t=$('tool').value,s=$('state').value;
 shown=D.rows.filter(r=>(!t||r.tool===t)&&(!q||r.find.includes(q))&&(!s||(s==='look'?r.marks.length:s==='none'?!(M[r.id]||{}).v:(M[r.id]||{}).v===s)));
 $('list').innerHTML=shown.map(r=>{const v=(M[r.id]||{}).v;return `<li><button data-id="${esc(r.id)}" aria-current="${D.rows[at]===r}">${esc(r.question)}<small>${esc(r.word)}${v?` <b class="${v}">${W[v]}</b>`:r.marks.length?' <b class="half">read first</b>':''}</small></button></li>`}).join('');
 const m=D.rows.filter(r=>(M[r.id]||{}).v).length;$('count').textContent=`${shown.length} shown, ${D.rows.length} of ${D.total} answered, ${m} marked by you`}
function open_(r){if(!r)return;at=D.rows.indexOf(r);const m=M[r.id]||{};
 $('read').innerHTML=`<h2>${esc(r.question)}</h2><p class="meta">${esc(r.meta)}</p>${r.page?`<p><a class="open" href="${esc(r.page)}" target="_blank" rel="noopener">Open the full page with its pictures</a></p>`:''}${r.marks.length?`<p class="look"><b>Look at this:</b> ${r.marks.map(esc).join('; ')}</p>`:''}${r.html||'<p>No answer yet.</p>'}
 <div class="verdict"><span>This answer is</span>${Object.entries(W).map(([k,w])=>`<button class="${k}" data-v="${k}" aria-pressed="${m.v===k}">${w}</button>`).join('')}<textarea id="note" placeholder="What is missing or wrong?" aria-label="Your note">${esc(m.n)}</textarea></div>
 <h3>Sources</h3>${r.sources.map(s=>`<details id="s-${s.tag}"><summary>${s.tag}: ${esc(s.head)}</summary><pre>${esc(s.text)}</pre></details>`).join('')||'<p>None cited.</p>'}
 <div class="step"><button data-go="-1">Previous</button><button data-go="1">Next</button></div>`;
 document.querySelector('main').scrollTop=0;list()}
$('list').onclick=e=>{const b=e.target.closest('button');if(b)open_(D.rows.find(r=>r.id===b.dataset.id))};
$('read').onclick=e=>{const b=e.target.closest('button');if(!b)return;const r=D.rows[at];
 if(b.dataset.tag){const s=$('s-'+b.dataset.tag);if(s){s.open=true;s.scrollIntoView({block:'center'})}}
 else if(b.dataset.v){const m=M[r.id]=M[r.id]||{};m.v=m.v===b.dataset.v?'':b.dataset.v;keep();document.querySelectorAll('.verdict button').forEach(x=>x.setAttribute('aria-pressed',x.dataset.v===m.v));list()}
 else if(b.dataset.go){const i=shown.indexOf(r)+ +b.dataset.go;open_(shown[Math.max(0,Math.min(shown.length-1,i))])}};
$('read').oninput=e=>{if(e.target.id==='note'){const r=D.rows[at];(M[r.id]=M[r.id]||{}).n=e.target.value;keep()}};
$('copy').onclick=async()=>{const t=D.rows.filter(r=>M[r.id]&&(M[r.id].v||M[r.id].n)).map(r=>`${r.id} | ${W[M[r.id].v]||'-'} | ${r.question} | ${M[r.id].n||''}`).join('\n')||'No marks yet';
 try{await navigator.clipboard.writeText(t);$('copy').textContent='Copied'}catch(e){const a=document.createElement('textarea');a.value=t;document.body.append(a);a.select();document.execCommand('copy');a.remove();$('copy').textContent='Copied'}setTimeout(()=>$('copy').textContent='Copy my marks',1600)};
['q','tool','state'].forEach(i=>$(i).oninput=list);list();open_(D.rows[0]);
</script></body></html>"""


def page(rows, total):
    out, count = [], {}
    for r in rows:
        count[r["tool"]] = count.get(r["tool"], 0) + 1
        meta = [r.get("sector"), r.get("model") and f"model {r['model'].split('/')[-1]}", r.get("seconds") and f"{r['seconds']:.0f} seconds"]
        sources = []
        for s in r.get("sources") or []:
            pages = ", ".join(map(str, s.get("pages") or []))
            sources.append({"tag": s["tag"], "text": s.get("text") or "", "head": " ".join(str(x) for x in (s.get("company"), s.get("year"), f"PDF page {pages}" if pages else "",
                                                                                                          str(s.get("section") or "").split(" > ")[-1][:80]) if x)})
        out.append({"id": r["id"], "tool": r["tool"], "word": TOOL_WORDS.get(r["tool"], r["tool"]), "question": r["question"], "html": rendered(r.get("answer")),
                    "marks": r.get("marks") or [], "meta": ", ".join(x for x in [TOOL_WORDS.get(r["tool"], r["tool"]), *meta] if x), "sources": sources, "page": r.get("page") or "",
                    "find": " ".join([r["question"], r.get("sector") or "", *(r.get("companies") or [])]).lower()})
    data = {"rows": out, "total": total, "tools": [[k, w, count[k]] for k, w in TOOL_WORDS.items() if k in count]}
    return PAGE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))


def write(rows, path, total=None):
    path = Path(path)
    path.write_text(page(rows, total or len(rows)), encoding="utf-8")
    return path
