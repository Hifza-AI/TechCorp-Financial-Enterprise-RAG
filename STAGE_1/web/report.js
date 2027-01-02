/* A report page: points of light form the sign of the sector and then the picture of the tool (net income through the years, two companies face to
   face, the step of the profit, the map of a sector, one line, a pair of scales); every other chart is SVG. Data: #data. */
(() => {
const D = JSON.parse(document.getElementById('data').textContent), W = D.words, $ = (s) => document.querySelector(s);
const GREEN = '#3ff0b0', DIM = '#2b6a60', RED = '#ff7468', ICE = '#7fdcff', GOLD = '#ffcb5c', LINE = '#3b7a6f';
const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
const usd = (v) => { const a = Math.abs(v), t = a >= 1e9 ? (a / 1e9).toFixed(a < 1e10 ? 2 : 1) + 'B' : (a / 1e6).toFixed(0) + 'M'; return (v < 0 ? '-$' : '$') + t; };
const tagged = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/(?:\s*\[[SD]\d+\])+/g, (m) => {
  const seen = new Set();
  return m.match(/[SD]\d+/g).map((x) => { const s = D.sources[x], label = s ? s.label : ''; if (!s || seen.has(label)) return ''; seen.add(label); return ` <button class="cite" data-s="${x}">${esc(label)}</button>`; }).join('');
});
const p = (t, c = '') => t ? `<p${c && ` class="${c}"`}>${tagged(t)}</p>` : '';
const YRS = [...(D.years || [])].reverse(), NI = YRS.map((y) => y.net_income), HUES = [GREEN, ICE, GOLD], pc = (v) => (100 * v).toFixed(1) + '%';

function cols(rows, last, hue = GREEN, dim = DIM) {
  const w = 540, h = 270, n = rows.length, cw = w / n, hi = Math.max(0, ...rows.map((r) => r[1])), lo = Math.min(0, ...rows.map((r) => r[1])), k = (h - 48 - (lo < 0 ? 18 : 0)) / (hi - lo || 1), y = (v) => 22 + (hi - v) * k, bw = Math.min(48, cw - 12);
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${rows.map((r) => r[0] + ' ' + usd(r[1])).join(', ')}">` + rows.map((r, i) => {
    const x = i * cw + (cw - bw) / 2, a = y(Math.max(0, r[1])), b = Math.max(2, Math.abs(r[1]) * k), end = i === n - 1;
    return `<rect class="${r[1] < 0 ? 'gd' : 'gu'}" x="${x}" y="${a}" width="${bw}" height="${b}" rx="3" fill="${r[1] < 0 ? RED : end || !last ? hue : dim}"/><text x="${x + bw / 2}" y="${r[1] < 0 ? a + b + 16 : a - 7}" text-anchor="middle" class="${end ? 'b' : ''}">${usd(r[1])}</text><text class="s" x="${x + bw / 2}" y="${h - 4}" text-anchor="middle">${r[0]}</text>`;
  }).join('') + `<line x1="0" x2="${w}" y1="${y(0)}" y2="${y(0)}" stroke="${LINE}"/></svg>`;
}
const stepRows = (b) => [[`${W.profit} ${b.last - 1}`, b.before, 1], ...b.steps.map((s) => [W.steps[s[0]] || s[0], s[1], 0, /^gain/.test(s[0])]), [`${W.profit} ${b.last}`, b.now, 1]];
function steps(b) {                                                 // last year's profit, what moved it, this year's profit
  const rows = stepRows(b);
  let run = 0; const pos = rows.map((r) => { const a = r[2] ? 0 : run, b = r[2] ? r[1] : run + r[1]; run = b; return [a, b]; }), all = pos.flat(), hi = Math.max(0, ...all), lo = Math.min(0, ...all);
  const w = 1010, h = 340, n = rows.length, cw = w / n, y = (v) => 30 + (hi - v) / (hi - lo || 1) * (h - 104), bw = Math.min(100, cw - 22);
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${rows.map((r) => r[0] + ' ' + usd(r[1])).join(', ')}"><line x1="0" x2="${w}" y1="${y(0)}" y2="${y(0)}" stroke="${LINE}"/>` + rows.map((r, i) => {
    const [a, b] = pos[i], t = y(Math.max(a, b)), z = Math.max(3, Math.abs(y(a) - y(b))), x = i * cw + (cw - bw) / 2, words = r[0].split(' '), lines = [''];
    words.forEach((v) => { (lines[lines.length - 1] + ' ' + v).length > 17 ? lines.push(v) : lines[lines.length - 1] += ' ' + v; });
    return `<rect class="${r[1] < 0 ? 'gd' : 'gu'}" x="${x}" y="${t}" width="${bw}" height="${z}" rx="3" fill="${r[2] ? (r[1] < 0 ? RED : GREEN) : r[1] < 0 ? '#c9574e' : r[3] ? GOLD : ICE}"/><text class="b" x="${x + bw / 2}" y="${r[1] < 0 ? t + z + 18 : t - 9}" text-anchor="middle">${r[2] || r[1] < 0 ? '' : '+'}${usd(r[1])}</text>${i < n - 1 ? `<line x1="${x + bw}" x2="${x + cw}" y1="${y(b)}" y2="${y(b)}" stroke="${LINE}" stroke-dasharray="3 3"/>` : ''}${lines.map((l, j) => `<text class="s" x="${x + bw / 2}" y="${h - 30 + j * 16}" text-anchor="middle">${esc(l.trim())}</text>`).join('')}`;
  }).join('') + '</svg>';
}
function bars(rows, med, avg, me, w = 1010, f = pc) {                 // every company by name, median and average as lines
  const rh = 32, left = w > 700 ? 230 : 172, top = avg == null ? 24 : 46, vs = rows.map((r) => r[1]), lo = Math.min(0, ...vs), k = (w - left - 78) / ((Math.max(0, ...vs) - lo) || 1), z = left - lo * k, h = rows.length * rh + top + 2, line = (v, y0, c, n) => { const x = z + v * k, end = x > w - 150; return `<line x1="${x}" x2="${x}" y1="${y0 + 5}" y2="${h}" stroke="${c}" stroke-dasharray="4 4"/><text class="b" x="${x + (end ? -6 : 6)}" y="${y0 + 11}" text-anchor="${end ? 'end' : 'start'}" style="fill:${c}">${esc(n)} ${f(v)}</text>`; };
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(rows.map((r) => r[0] + ' ' + f(r[1])).join(', '))}">` + (med == null ? '' : line(med, 0, '#ecfbf6', W.median)) + (avg == null ? '' : line(avg, 22, GOLD, W.mean)) + rows.map((r, i) => {
    const b = Math.max(2, Math.abs(r[1]) * k), x = r[1] < 0 ? z - b : z, y = top + i * rh, mine = r[0] === me;
    return `<text x="${left - 14}" y="${y + 21}" text-anchor="end" class="${mine ? 'b' : ''}">${esc(r[0])}</text><rect class="gr" x="${x}" y="${y + 6}" width="${b}" height="20" rx="4" fill="${mine ? GREEN : r[1] < 0 ? '#c9574e' : me ? DIM : '#3f9d8b'}"/><text x="${(r[1] < 0 ? z : z + b) + 8}" y="${y + 21}" style="paint-order:stroke;stroke:#0a201e;stroke-width:5px" class="${mine ? 'b' : ''}">${f(r[1])}</text>`;
  }).join('') + '</svg>';
}
const spark = (rows) => { const v = rows.map((r) => r[1]), hi = Math.max(0, ...v), lo = Math.min(0, ...v), y = (q) => 6 + (hi - q) / ((hi - lo) || 1) * 40, bw = 100 / rows.length; return `<svg class="spark" viewBox="0 0 110 62" role="img" aria-label="${W.profit}: ${rows.map((r) => r[0] + ' ' + usd(r[1])).join(', ')}">${v.map((q, i) => `<rect class="${q < 0 ? 'gd' : 'gu'}" x="${5 + i * bw}" y="${Math.min(y(0), y(q))}" width="${bw - 5}" height="${Math.max(1.5, Math.abs(y(q) - y(0)))}" rx="1.5" fill="${q < 0 ? RED : i === v.length - 1 ? GREEN : DIM}" data-t="${rows[i][0]}: ${usd(q)}"/>`).join('')}<text class="s" x="5" y="60" style="font-size:9px">${rows[0][0]}</text><text class="s" x="${100}" y="60" text-anchor="end" style="font-size:9px">${rows[rows.length - 1][0]}</text></svg>`; };
// ---------- charts of the other reports ----------
function map(b) {                                                   // growth against margin, every company one point; far outliers stand at the edge
  const w = 1010, h = 560, L = 52, R = 24, T = 26, B = 46, lim = (k, m) => { const s = b.points.map((q) => q[k]).sort((x, y) => x - y), q1 = s[Math.floor(s.length * .1)], q3 = s[Math.floor(s.length * .9)], pad = Math.max(.04, (q3 - q1) * .45); return [Math.max(s[0] - .02, q1 - pad), Math.min(s[s.length - 1] + .02, q3 + pad)]; };
  const X = lim('x'), Y = lim('y'), cl = (v, r) => Math.max(r[0], Math.min(r[1], v)), x = (v) => L + (cl(v, X) - X[0]) / (X[1] - X[0]) * (w - L - R), y = (v) => T + (Y[1] - cl(v, Y)) / (Y[1] - Y[0]) * (h - T - B);
  const tick = (r) => { const st = [.05, .1, .2, .5].find((s) => (r[1] - r[0]) / s <= 6) || 1, o = []; for (let v = Math.ceil(r[0] / st) * st; v <= r[1]; v += st) o.push(v); return o; };
  let s = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(b.points.length + ' companies: ' + W.map_axes[0] + ', ' + W.map_axes[1])}">`;
  tick(Y).forEach((v) => s += `<line x1="${L}" x2="${w - R}" y1="${y(v)}" y2="${y(v)}" stroke="#10312d"/><text class="s" x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${(100 * v).toFixed(0)}%</text>`);
  tick(X).forEach((v) => s += `<text class="s" x="${x(v)}" y="${h - 24}" text-anchor="middle">${(100 * v).toFixed(0)}%</text>`);
  s += `<text class="s" x="${(L + w - R) / 2}" y="${h - 4}" text-anchor="middle">${esc(W.map_axes[0])}</text><text class="s" x="${L}" y="14">${esc(W.map_axes[1])}</text>`;
  if (b.mx != null) s += `<line x1="${x(b.mx)}" x2="${x(b.mx)}" y1="${T}" y2="${h - B}" stroke="${LINE}" stroke-dasharray="4 5"/><text class="s" x="${x(b.mx) + 7}" y="${h - B - 8}">${W.median} ${pc(b.mx)}</text>`;
  if (b.my != null) s += `<line x1="${L}" x2="${w - R}" y1="${y(b.my)}" y2="${y(b.my)}" stroke="${LINE}" stroke-dasharray="4 5"/><text class="s" x="${w - R}" y="${y(b.my) - 7}" text-anchor="end">${W.median} ${pc(b.my)}</text>`;
  const all = b.points.length <= 16, put = [], order = [...b.points].sort((p, q) => Math.abs(q.g) - Math.abs(p.g)), dots = b.points.map((q) => [x(q.x), y(q.y)]);
  let dot = '', lab = '';
  order.forEach((q) => {
    const px = x(q.x), py = y(q.y), off = q.x > X[1] || q.x < X[0] || q.y > Y[1] || q.y < Y[0], c = q.g > 0 ? GREEN : q.g < 0 ? RED : '#6fa79c';
    dot += `<circle cx="${px}" cy="${py}" r="${q.g ? 8 : 5.5}" fill="${c}" stroke="#04100f" stroke-width="2"/><circle cx="${px}" cy="${py}" r="16" fill="transparent" data-t="${esc(q.n)}: ${pc(q.x)}, ${pc(q.y)}"/>`;
    if (!all && !q.g) return;
    const txt = q.n + (off ? ` (${pc(q.x)}, ${pc(q.y)})` : ''), len = txt.length * 7.6, tries = [[12, 5, 0], [-12, 5, 1], [0, -14, .5], [0, 24, .5], [12, -9, 0], [-12, -9, 1], [12, 19, 0], [-12, 19, 1]];
    const free = tries.find(([a, d, k]) => { const x0 = px + a - len * k, y0 = py + d - 13; return x0 > 2 && x0 + len < w - 2 && y0 > 0 && !put.some((r) => x0 < r[2] && x0 + len > r[0] && y0 < r[3] && y0 + 17 > r[1]) && !dots.some(([u, v]) => (u !== px || v !== py) && u > x0 - 8 && u < x0 + len + 8 && v > y0 - 6 && v < y0 + 22); });
    if (!free) return; const [a, d, k] = free, x0 = px + a - len * k, y0 = py + d - 13; put.push([x0, y0, x0 + len, y0 + 17]);
    lab += `<text x="${px + a}" y="${py + d}" class="${q.g ? 'b' : 's'}" text-anchor="${k === 0 ? 'start' : k === 1 ? 'end' : 'middle'}" style="paint-order:stroke;stroke:#04100f;stroke-width:5px">${esc(txt)}</text>`;
  });
  return s + dot + lab + '</svg>';
}
const shown = (b, v) => b.dollars ? usd(v) : b.times ? v.toFixed(1) + 'x' : pc(v);
function strip(b) {                                                 // every company on one line, average and median marked
  const w = 1010, h = 176, y = 100, vs = b.points.map((q) => q.v), lo = Math.min(...vs), hi = Math.max(...vs), x = (v) => 30 + (v - lo) / (hi - lo || 1) * (w - 60), top = [...b.points].sort((p, q) => p.v - q.v), ends = [top[0], top[top.length - 1]], me = b.points.find((q) => q.n === b.me);
  const left = b.med <= b.avg, tag = (v, name, c, side) => { const px = x(v), room = side < 0 ? px > 190 : px < w - 190, k = room ? side : -side; return `<line x1="${px}" x2="${px}" y1="34" y2="${y + 16}" stroke="${c}" stroke-width="2"/><text class="b" x="${px + 9 * k}" y="44" text-anchor="${k < 0 ? 'end' : 'start'}">${esc(name)} ${shown(b, v)}</text>`; };
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(b.cap)}: ${b.points.length}, ${W.median} ${shown(b, b.med)}, ${W.mean} ${shown(b, b.avg)}"><line x1="20" x2="${w - 20}" y1="${y}" y2="${y}" stroke="${LINE}"/>`
    + b.points.map((q) => `<circle cx="${x(q.v)}" cy="${y}" r="${q.n === b.me ? 11 : 8}" fill="${q.n === b.me ? GREEN : q.v < 0 ? RED : '#6fa79c'}" fill-opacity=".85" stroke="#04100f" stroke-width="1.5" data-t="${esc(q.n)}: ${shown(b, q.v)}"/>`).join('')
    + tag(b.med, W.median, '#ecfbf6', left ? -1 : 1) + tag(b.avg, W.mean, GOLD, left ? 1 : -1)
    + ends.map((q, i) => q.n === b.me ? '' : `<text x="${i ? w - 20 : 20}" y="${y + 38}" text-anchor="${i ? 'end' : 'start'}">${esc(q.n)} ${shown(b, q.v)}</text>`).join('')
    + (me ? `<text class="b" x="${Math.max(80, Math.min(w - 80, x(me.v)))}" y="${y + 62}" text-anchor="middle" style="fill:${GREEN}">${esc(me.n)} ${shown(b, me.v)}</text>` : '') + '</svg>';
}
function scales(checks) {                                           // the checks as weights on a beam that tips to the heavier side
  const pro = checks.filter((c) => c[0] > 0).length, con = checks.filter((c) => c[0] < 0).length, w = 420, h = 230, a = Math.max(-13, Math.min(13, (con - pro) * 3.4)), rad = a * Math.PI / 180, cx0 = w / 2, cy0 = 42, arm = 140;
  const end = (k) => [cx0 + k * arm * Math.cos(rad), cy0 + k * arm * Math.sin(rad)], pan = ([x, y], n, c) => { let s = `<path d="M${x} ${y}L${x - 52} ${y + 106}H${x + 52}Z" fill="none" stroke="${LINE}"/><path d="M${x - 60} ${y + 106}h120q-12 20-60 20t-60-20z" fill="${c}" fill-opacity=".28" stroke="${c}"/>`; for (let i = 0; i < n; i++) s += `<circle cx="${x + (i % 4 - (Math.min(n, 4) - 1) / 2) * 21}" cy="${y + 95 - (i >> 2) * 21}" r="9.5" fill="${c}"/>`; return s; };
  const l = end(-1), r = end(1);
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${pro} ${W.for}, ${con} ${W.against}"><path d="M${cx0} ${cy0}V206M${cx0 - 56} 208h112" stroke="${LINE}" stroke-width="4"/><path d="M${l}L${r}" stroke="#9ff5d6" stroke-width="5" stroke-linecap="round"/><circle cx="${cx0}" cy="${cy0}" r="8" fill="#ecfbf6"/>${pan(l, pro, GREEN)}${pan(r, con, RED)}</svg>`;
}
const checkList = (checks) => [[1, W.for, 'up'], [-1, W.against, 'down'], [0, W.neither, '']].map(([k, name, c]) => { const xs = checks.filter((q) => q[0] === k); return xs.length ? `<h3 class="${c}">${esc(name)}</h3><ul class="checks">${xs.map((q) => `<li>${esc(q[1])}</li>`).join('')}</ul>` : ''; }).join('');
const words = (b, i) => !i || b.rows.every((r) => r[i] && r[i].v == null && !/\d/.test(r[i].t));   // a column of names stands on the left
const table = (b, id) => `<div class="wide"><table${b.sort ? ` data-table="${id}"` : ''}><thead><tr>${b.head.map((x, i) => `<th class="${words(b, i) ? '' : 'n'}">${b.sort ? `<button data-sort="${i}">${esc(x)}</button>` : esc(x)}</th>`).join('')}</tr></thead><tbody>${rowsOf(b)}</tbody></table></div>`;
const rowsOf = (b, left = (b.head || []).map((_, i) => words(b, i))) => b.rows.map((r) => `<tr>${r.map((c, i) => `<td class="${left[i] ? '' : 'n '}${c.c || ''}">${i ? esc(c.t) : `<b>${esc(c.t)}</b>`}</td>`).join('')}</tr>`).join('');
const DRAW = {
  text: (b) => p(b.lead, 'lead') + (b.text || []).map((x) => p(x)).join(''),
  items: (b) => b.numbered ? `<ol class="causes">${b.items.map((x) => `<li><h3>${esc(x.title)}</h3>${p(x.text)}</li>`).join('')}</ol>` : `<div class="g2">${b.items.map((x) => `<div><h3>${esc(x.title)}</h3>${p(x.text)}</div>`).join('')}</div>`,
  cards: (b) => `<div class="g3" style="grid-template-columns:repeat(${Math.max(2, Math.min(3, b.items.length))},1fr)">${b.items.map((x, i) => `<div style="border-top:3px solid ${HUES[i]}"><h3>${esc(x.title)}</h3>${p(x.text)}</div>`).join('')}</div>`,
  cols: (b) => `<div class="g2">${b.charts.map((c) => `<div><p class="cap">${esc(c[0])}</p><div class="fig">${cols(c[1], 1)}</div></div>`).join('')}</div>${b.text ? `<div style="margin-top:24px">${p(b.text)}</div>` : ''}`,
  steps: (b) => `<p>${esc(b.text)}</p><div class="fig">${steps(b)}</div>${b.once ? `<div class="oneoff">${p(b.once)}</div>` : ''}${b.note ? `<p class="note" style="margin-top:12px">${esc(b.note)}</p>` : ''}`,
  pair: (b) => b.charts.map((c, k) => `<p class="cap" style="margin-top:${k ? 34 : 0}px">${esc(c[0])}</p><div class="g2">${b.sides.map((s, i) => `<div><p class="key"><i style="background:${HUES[i]}"></i>${esc(s.name)}</p><div class="fig">${cols(s.rows.map((r) => [r[0], r[k + 1]]), 0, HUES[i])}</div></div>`).join('')}</div>`).join('') + `<div style="margin-top:34px">${table(b.table)}</div><p class="note" style="margin-top:10px">${esc(b.note)}</p>`,
  faces: (b) => `<div class="faces" style="--n:${b.names.length}"><div class="fy head"><b></b>${b.names.map((n, i) => `<p class="key"><i style="background:${HUES[i]}"></i>${esc(n)}</p>`).join('')}</div>${b.years.map((y) => `<div class="fy"><b>${y.year}</b>${y.sides.map((s, i) => s ? `<div style="border-color:${HUES[i]}"><p class="who">${esc(b.names[i])}</p><h3>${esc(s.title)}</h3><p class="note">${W.profit} <span class="${s.net_income < 0 ? 'down' : 'up'}">${usd(s.net_income)}</span>, ${W.sales} ${usd(s.revenue)}</p>${p(s.text)}</div>` : '<div></div>').join('')}</div>`).join('')}</div>`,
  scales: (b) => `<div class="${b.sides.length > 1 ? 'g2' : 'g2 one'}">${b.sides.length > 1 ? b.sides.map((s, i) => `<div><p class="key"><i style="background:${HUES[i]}"></i>${esc(s.name)}</p><div class="fig sc">${scales(s.checks)}</div>${checkList(s.checks)}</div>`).join('') : `<div class="fig sc">${scales(b.sides[0].checks)}</div><div>${checkList(b.sides[0].checks)}</div>`}</div>${b.note ? `<p class="note" style="margin-top:18px">${esc(b.note)}</p>` : ''}`,
  two: (b) => `<div class="g2">${[b.left, b.right].map((x, i) => `<div class="palra ${i ? 'no' : 'yes'}"><p class="cap ${i ? 'down' : 'up'}">${esc(x[0])}</p><ul class="checks">${b.checks.filter((c) => c[0] === (i ? -1 : 1)).map((c) => `<li>${esc(c[1])}</li>`).join('')}</ul>${items(x[1])}</div>`).join('')}</div><p class="note" style="margin-top:18px">${esc(b.note)}</p>`,
  map: (b) => `<p>${esc(b.text)}</p><div class="fig">${map(b)}</div>`,
  strip: (b) => `<p>${esc(b.text)}</p><div class="${b.lines.length > 1 && b.lines[0].points.length <= 20 ? 'g2' : ''}">${b.lines.map((l) => `<div><p class="cap">${esc(l.cap)}</p><div class="fig">${l.points.length <= 20 ? bars([...l.points].sort((p, q) => q.v - p.v).map((q) => [q.n, q.v]), l.med, l.avg, l.me, b.lines.length > 1 ? 560 : 1010, (v) => shown(l, v)) : strip(l)}</div></div>`).join('')}</div>${p(b.said)}`,
  ranked: (b) => (b.note ? `<p class="note">${esc(b.note)}</p>` : '') + b.items.map((x, i) => `<div class="rk"><b class="${b.low ? 'down' : ''}">${b.plain ? '' : b.low ? '' : i + 1}</b><div><h3>${esc(x.title)}${x.verdict ? `<span class="tagv ${x.side}">${W.view}: ${esc(x.verdict)}</span>` : ''}</h3><dl>${(x.figures || []).map((f) => `<div><dt>${esc(f[0])}</dt><dd>${esc(f[1])}</dd></div>`).join('')}</dl></div><div>${x.line ? `<div class="sp">${spark(x.line)}<small>${W.profit}</small></div>` : ''}${p(x.text)}</div></div>`).join(''),
  table: (b) => table(b, b.id) + (b.note ? `<p class="note" style="margin-top:12px">${esc(b.note)}</p>` : ''),
  view: (b) => p(b.lead, 'lead') + (b.change ? `<h3>${W.change}</h3>${p(b.change)}` : '') + ((b.items || []).length ? `<h3>${esc(b.cap)}</h3><ul class="watch">${b.items.map((x) => `<li><b>${esc(x.title)}.</b> ${tagged(x.text)}</li>`).join('')}</ul>` : '') + (b.plain ? '' : `<p class="note">${W.basis}</p>`) + `<button class="more" data-s="">${W.all_sources}</button>`,
};
const items = (xs) => xs.map((x) => `<h3>${esc(x.title)}</h3>${p(x.text)}`).join('');
const one = !D.kind && D.years[0].one_off[0], oneText = one && W.one_off.replace('{what}', W.once[one.what] || one.what).replace('{amount}', usd(Math.abs(one.amount))).replace('{pre}', usd(one.before_tax)).replace('{without}', usd(one.without));
const place = !D.kind && D.place.margin && D.place.margin[0] ? W.place.replace('{n}', D.peers.length).replace('{sector}', D.sector).replace('{at}', D.place.margin[0]) : '';
const secs = D.kind ? D.blocks.map((b) => [b.id, b.title, DRAW[b.type](b), b.type === 'view' ? 'view' : '']) : [
  ['summary', W.summary, p(D.lead, 'lead') + p(D.summary)],
  ['does', W.does, p(D.business) + `<div class="g3" style="grid-template-columns:repeat(${Math.min(4, Math.max(2, D.parts.length))},1fr)">${D.parts.map((x) => `<div><h3>${esc(x.title)}</h3>${p(x.text)}</div>`).join('')}</div>`],
  ['numbers', W.numbers, `<div class="g2"><div><p class="cap">${W.sales}</p><div class="fig">${cols(YRS.map((y) => [y.year, y.revenue]), 1)}</div></div><div><p class="cap">${W.cash}</p><div class="fig">${cols(YRS.filter((y) => y.fcf != null).map((y) => [y.year, y.fcf]), 1)}</div></div></div><div style="margin-top:24px">${p(D.numbers)}</div>`],
  ['years', W.years, D.years.map((y) => `<div class="yr ${y.net_income < 0 ? '' : 'good'}" id="y${y.year}"><b>${y.year}</b><dl><dt>${W.sales}</dt><dd>${usd(y.revenue)}</dd><dt>${W.profit}</dt><dd class="${y.net_income < 0 ? 'down' : 'up'}">${usd(y.net_income)}</dd>${y.fcf == null ? '' : `<dt>${W.cash}</dt><dd class="${y.fcf < 0 ? 'down' : ''}">${usd(y.fcf)}</dd>`}</dl><div>${y.title ? `<h3>${esc(y.title)}</h3>` : ''}${p(y.text)}</div></div>`).join('')],
  D.steps.length ? ['steps', W.steps_title.replace('{year}', D.last), `<p>${W.steps_text}</p><div class="fig">${steps({last: D.last, before: D.before, now: NI[NI.length - 1], steps: D.steps})}</div>${one ? `<div class="oneoff">${p(oneText)}</div>` : ''}${D.restated ? `<p class="note" style="margin-top:12px">${W.restated}</p>` : ''}`] : null,
  D.peers.length > 2 ? ['sector', W.sector, `<p>${esc(place)}</p><div class="fig">${bars(D.peers, D.median.margin, null, D.name)}</div>`] : null,
  ['good', `${W.good} / ${W.bad}`, `<div class="g2"><div><p class="cap" style="color:${GREEN};margin-bottom:14px">${W.good}</p>${items(D.strengths)}</div><div><p class="cap" style="color:${RED};margin-bottom:14px">${W.bad}</p>${items(D.risks)}</div></div>`],
  (D.checks || []).length ? ['checks', W.checks, DRAW.scales({sides: [{name: D.name, checks: D.checks}]})] : null,
  ['view', D.view_title || W.view, p(D.view, 'lead') + (D.change ? `<h3>${W.change}</h3>${p(D.change)}` : '') + `<p class="note">${W.basis}</p><button class="more" data-s="">${W.all_sources}</button>`, 'view'],
].filter(Boolean);
if (!D.kind && D.direct) secs.unshift(['direct', D.direct_title, p(D.direct, 'lead')]);
$('#head').innerHTML = `<p class="asked">${esc(D.question)}</p><p class="name">${esc(D.name)}<span>${D.ticker ? esc(D.ticker) + ', ' : ''}${esc(D.kind ? D.under : D.sector)}</span></p><h1>${esc(D.headline || D.name)}</h1><ul class="trail">${(D.trail || [W.t_understood, W.t_years.replace('{n}', YRS.length), W.t_sources.replace('{n}', Object.keys(D.sources).length), W.t_checked]).map((x) => `<li>${x}</li>`).join('')}</ul>`;
$('#again').textContent = W.again; $('#what').textContent = D.kind ? W.canvas_of[D.hero.kind] : NI.some((v) => v < 0) ? W.canvas_loss : W.canvas;
$('#jump').innerHTML = secs.map((s) => `<a href="#${s[0]}">${esc(s[0] === 'view' && !(D.kind && D.blocks[D.blocks.length - 1].plain) ? W.view : s[1])}</a>`).join('');
const mark = (H0) => H0.map((s, i) => `<svg class="mark" viewBox="-6 -6 252 100" aria-hidden="true" style="${H0.length > 1 ? `top:${i * 48 + 4}%;height:44%` : ''}"><defs><pattern id="dots${i}" width="5" height="5" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.15" fill="${HUES[i]}"/></pattern></defs><path d="${s.sign}" fill="url(#dots${i})" fill-rule="${s.sign_rule}"/></svg>`).join('');
$('#page').innerHTML = secs.map((s, i) => `<section id="${s[0]}" class="${s[3] || ''}${i % 2 ? ' band' : ''}">${i ? '' : mark(D.hero && D.hero.sides ? D.hero.sides.slice(0, 2) : [D])}<h2>${esc(s[1])}</h2>${s[2]}</section>`).join('');
$('.tape').hidden = D.peers.length < 3;
$('#tape').innerHTML = [0, 1].map(() => `<span style="color:var(--soft)">${esc(D.tape_name || D.sector)}, ${esc(D.kind === 'measure' ? D.hero.cap : 'net margin')}</span>` + D.peers.map((r) => `<span><b>${esc(r[0])}</b><i class="${r[1] < 0 ? 'd' : ''}">${(100 * r[1]).toFixed(1)}%</i></span>`).join('')).join('').repeat(2);
$('#pt').textContent = W.sources; $('#px').textContent = W.close;
$('#ps').innerHTML = Object.entries(D.sources).map(([t, s]) => `<div class="s1" id="r${t}"><b>${esc(s.head)}</b><p>${esc(s.text)}</p></div>`).join('');
document.addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.s !== undefined) { $('#pane').classList.add('on'); document.querySelectorAll('.s1').forEach((x) => x.classList.remove('hit')); const r = b.dataset.s && document.getElementById('r' + b.dataset.s); if (r) { r.classList.add('hit'); r.scrollIntoView({block: r.offsetHeight > innerHeight * 0.7 ? 'start' : 'center'}); } }
  else if (b.dataset.sort !== undefined) {
    const tb = b.closest('table'), bl = D.blocks.find((x) => x.id === tb.dataset.table), i = +b.dataset.sort, th = b.parentNode, down = th.getAttribute('aria-sort') !== 'descending' && i > 0 || th.getAttribute('aria-sort') === 'ascending', key = (r) => r[i].v ?? (i ? -Infinity : r[i].t);
    bl.rows.sort((x, y) => (key(x) > key(y) ? 1 : key(x) < key(y) ? -1 : 0) * (down ? -1 : 1)); tb.tBodies[0].innerHTML = rowsOf(bl); tb.querySelectorAll('th').forEach((x) => x.removeAttribute('aria-sort')); th.setAttribute('aria-sort', down ? 'descending' : 'ascending');
  }
  else if (b.id === 'px') $('#pane').classList.remove('on'); else if (b.id === 'again') play();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') $('#pane').classList.remove('on'); });

const tip = document.body.appendChild(Object.assign(document.createElement('div'), {id: 'tip'}));
document.addEventListener('pointermove', (e) => { const x = e.target.dataset && e.target.dataset.t; tip.style.opacity = x ? 1 : 0; if (x) { tip.textContent = x; tip.style.left = Math.min(innerWidth - 290, e.clientX + 14) + 'px'; tip.style.top = e.clientY + 16 + 'px'; } });

const seen = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add('on'); seen.unobserve(e.target); } }), {rootMargin: '0px 0px -18% 0px'});
document.querySelectorAll('.fig,.sp').forEach((x) => seen.observe(x));

// ---------- the points of light ----------
const cv = $('#sky'), cx = cv.getContext('2d'), still = matchMedia('(prefers-reduced-motion: reduce)').matches, H = D.hero || {kind: 'area', rows: YRS.map((y) => [y.year, y.net_income])};
let w = 0, h = 0, P = [], t0 = 0, raf = 0, seed = 7, S = null; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647, small = () => w < 760;
const font = (b, z) => `${b} ${z}px Geist, "Segoe UI", sans-serif`, NEED = {area: 250, faces: 270, steps: 280, map: 330, strip: 230, columns: 330, scales: 350}, words_end = () => $('.say').offsetHeight + 34, zone = () => { const s = small(), x0 = s ? 30 : Math.max(40, (w - 1168) / 2 + 20), end = words_end(); return {x0, x1: w - x0, top: Math.max(end, h - 66 - 400), bot: h - (s ? 62 : 66)}; };
if (H.kind === 'strip' && H.points.length <= 16) H.kind = 'columns';
$('#what').textContent = D.kind ? W.canvas_of[H.kind] : $('#what').textContent;
const fit = () => { $('.top').style.height = Math.max(Math.min(900, innerHeight - 40), words_end() + NEED[H.kind] + 66) + 'px'; };
const label = (txt, x, y, c = '#fff', b = 650, z = 17, al = 'center') => { cx.textAlign = al; cx.fillStyle = c; cx.font = font(b, small() ? Math.min(12, z) : z); cx.fillText(txt, x, y); };
const dash = (x0, y0, x1, y1, c = '#4f9d8f') => { cx.strokeStyle = c; cx.setLineDash([2, 6]); cx.lineWidth = 1; cx.beginPath(); cx.moveTo(x0, y0); cx.lineTo(x1, y1); cx.stroke(); cx.setLineDash([]); };
const ring = (x, y, c, r = 8) => { cx.fillStyle = '#04100f'; cx.beginPath(); cx.arc(x, y, r, 0, 6.3); cx.fill(); cx.strokeStyle = c; cx.lineWidth = 3; cx.stroke(); };
const cut = (s, n) => s.length > n ? s.slice(0, n - 1) + '\u2026' : s, spread = () => (rnd() + rnd() + rnd()) / 1.5 - 1;
// each scene: point(i) -> [x, y, colour] for one light, over() draws lines and words, hit(x, y) what a click opens
const SCENES = {
  area() {                                                          // one figure through the years
    const g = zone(), v = H.rows.map((r) => r[1]), last = v.length - 1, hi = Math.max(0, ...v), lo = Math.min(0, ...v), x = (i) => g.x0 + i * (g.x1 - g.x0) / last, y = (q) => g.top + (hi - q) / ((hi - lo) || 1) * (g.bot - g.top);
    return {point() { const u = rnd() * last, k = Math.min(last - 1, Math.floor(u)), f = u - k, e = f * f * (3 - 2 * f), q = v[k] + (v[k + 1] - v[k]) * e; let z = y(q); z = rnd() < .45 ? z + (y(0) - z) * Math.pow(rnd(), 1.6) : z + (rnd() - .5) * 4; return [x(u), z, q < 0 ? RED : GREEN]; },
      over() { dash(g.x0, y(0), g.x1, y(0)); v.forEach((q, i) => { const px = x(i), py = y(q), e = i === 0 ? -8 : i === last ? 8 : 0, al = i === 0 ? 'left' : i === last ? 'right' : 'center', below = q < 0 && py - y(0) > 60; ring(px, py, q < 0 ? RED : GREEN); label(usd(q), px + e, py + (below ? 29 : -18), '#fff', 650, 17, al); label(H.rows[i][0], px + e, h - 14, '#9dbfb6', 500, 15, al); }); },
      hit(px, py) { const i = Math.max(0, Math.min(last, Math.round((px - g.x0) / (g.x1 - g.x0) * last))); return py > g.top - 30 && 'y' + H.rows[i][0]; }};
  },
  faces() {                                                         // net margin of two or three companies, the space between them filled
    const g = zone(), yrs = [...new Set(H.sides.flatMap((s) => s.rows.map((r) => r[0])))].sort(), all = H.sides.flatMap((s) => s.rows.map((r) => r[1])), hi = Math.max(0, ...all), lo = Math.min(0, ...all), n = yrs.length - 1, x = (i) => g.x0 + i * (g.x1 - g.x0) / n, y = (q) => g.top + 14 + (hi - q) / ((hi - lo) || 1) * (g.bot - g.top - 14);
    const L = H.sides.map((s, k) => ({c: HUES[k], name: s.name, p: s.rows.map((r) => [x(yrs.indexOf(r[0])), y(r[1]), r[1]])}));
    return {point() { const s = L[Math.floor(rnd() * L.length)], u = rnd() * (s.p.length - 1), k = Math.min(s.p.length - 2, Math.floor(u)), f = u - k, a = s.p[k], b = s.p[k + 1], z = a[1] + (b[1] - a[1]) * f; return [a[0] + (b[0] - a[0]) * f, rnd() < .7 ? z + (rnd() - .5) * 5 : z + (y(0) - z) * Math.pow(rnd(), 1.8), s.c]; },
      over() { dash(g.x0, y(0), g.x1, y(0)); yrs.forEach((t1, i) => label(t1, x(i), h - 14, '#9dbfb6', 500, 15, i === 0 ? 'left' : i === n ? 'right' : 'center'));
        L.forEach((s) => s.p.forEach((q, i) => { ring(q[0], q[1], s.c, 7); const other = L.filter((o) => o !== s).flatMap((o) => o.p.filter((r) => r[0] === q[0])), under = other.some((o) => o[1] < q[1] && q[1] - o[1] < 70); if (small() && i % 2) return; label(pc(q[2]), q[0], q[1] + (under ? 28 : -16), s.c, 650, 16, q[0] === g.x0 ? 'left' : q[0] === g.x1 ? 'right' : 'center'); })); }};
  },
  steps() {                                                         // the profit turns, step by step
    const g = zone(), rows = stepRows(H); let run = 0; const pos = rows.map((r) => { const a = r[2] ? 0 : run, b = r[2] ? r[1] : run + r[1]; run = b; return [a, b]; }), all = pos.flat(), hi = Math.max(0, ...all), lo = Math.min(0, ...all), top = g.top + 12, y = (v) => top + (hi - v) / ((hi - lo) || 1) * (g.bot - top - 14), cw = (g.x1 - g.x0) / rows.length, bw = Math.min(118, cw * .72);
    const area = pos.map(([a, b]) => Math.abs(y(a) - y(b)) + 4), sum = area.reduce((a, b) => a + b, 0), hue = (r) => r[2] ? (r[1] < 0 ? RED : GREEN) : r[1] < 0 ? RED : r[3] ? GOLD : ICE;
    return {point() { let q = rnd() * sum, i = 0; while (i < area.length - 1 && q > area[i]) q -= area[i++]; const [a, b] = pos[i], t1 = Math.min(y(a), y(b)); return [g.x0 + i * cw + (cw - bw) / 2 + rnd() * bw, t1 + rnd() * area[i], hue(rows[i])]; },
      over() { dash(g.x0, y(0), g.x1, y(0)); rows.forEach((r, i) => { const [a, b] = pos[i], px = g.x0 + i * cw + cw / 2, low = r[1] < 0; label((r[2] || low ? '' : '+') + usd(r[1]), px, low ? Math.max(y(a), y(b)) + 22 : Math.min(y(a), y(b)) - 10); label(cut(r[0], small() ? 9 : 24), px, h - 12, '#9dbfb6', 500, small() ? 10 : 14.5); }); },
      hit: () => 'steps'};
  },
  map() {                                                           // every company one cluster: growth to the right, margin upwards
    const g = zone(), q = (k) => { const s = H.points.map((r) => r[k]).sort((a, b) => a - b), a = s[Math.floor(s.length * .08)], b = s[Math.floor(s.length * .92)], d = (b - a) * .3 || .05; return [Math.max(s[0], a - d), Math.min(s[s.length - 1], b + d)]; }, X = q('x'), Y = q('y'), cl = (v, r) => Math.max(0, Math.min(1, (v - r[0]) / ((r[1] - r[0]) || 1))), x = (v) => g.x0 + 30 + cl(v, X) * (g.x1 - g.x0 - 60), y = (v) => g.bot - 6 - cl(v, Y) * (g.bot - g.top - 26);
    const C = H.points.map((r) => ({...r, px: x(r.x), py: y(r.y), c: r.g > 0 ? GREEN : r.g < 0 ? RED : '#6fa79c', r: r.g ? 13 : 7})), big = C.filter((r) => r.g), pool = big.concat(big, big, C);
    return {point() { const o = pool[Math.floor(rnd() * pool.length)]; return [o.px + spread() * o.r, o.py + spread() * o.r, o.c]; },
      over() { if (H.my != null) dash(g.x0, y(H.my), g.x1, y(H.my)); if (H.mx != null) dash(x(H.mx), g.top - 4, x(H.mx), g.bot + 10); const put = []; big.sort((a, b) => b.g - a.g).forEach((o) => { cx.font = font(650, small() ? 12 : 16); const len = cx.measureText(o.n).width, k = [[1, 6], [-1, 6], [0, -20], [0, 32]].find(([d, e]) => { const a = d > 0 ? o.px + 20 : d < 0 ? o.px - 20 - len : o.px - len / 2, b = o.py + e - 15; return a > 4 && a + len < w - 4 && !put.some((r) => a < r[2] && a + len > r[0] && b < r[3] && b + 19 > r[1]) && !big.some((z) => z !== o && z.px > a - 10 && z.px < a + len + 10 && z.py > b - 8 && z.py < b + 24); }); if (!k) return; const [d, e] = k, a = d > 0 ? o.px + 20 : d < 0 ? o.px - 20 - len : o.px - len / 2; put.push([a, o.py + e - 15, a + len, o.py + e + 4]); label(o.n, a, o.py + e, '#fff', 650, 16, 'left'); });
        label(W.map_axes[0] + ' \u2192', g.x1, h - 14, '#9dbfb6', 500, 15, 'right'); if (!small()) label('\u2191 ' + W.map_axes[1], g.x0, h - 14, '#9dbfb6', 500, 15, 'left'); },
      tip(a, b) { const o = C.map((r) => [Math.hypot(r.px - a, r.py - b), r]).sort((p, q) => p[0] - q[0])[0]; return o && o[0] < 26 && `${o[1].n}: ${W.map_axes[0]} ${pc(o[1].x)}, ${W.map_axes[1]} ${pc(o[1].y)}`; }, hit: (a, b) => b > g.top && 'map'};
  },
  strip() {                                                         // all on one line, each a small hill of light
    const g = zone(), vs = H.points.map((r) => r.v), lo = Math.min(...vs), hi = Math.max(...vs), y = g.bot - 34, x = (v) => g.x0 + 24 + (v - lo) / ((hi - lo) || 1) * (g.x1 - g.x0 - 48), bin = {}, C = H.points.map((r) => { const px = x(r.v), k = Math.round(px / 24), up = bin[k] = (bin[k] || 0) + 1; return {...r, px, py: y - (up - 1) * 24, c: r.n === H.me ? GREEN : r.v < 0 ? RED : ICE}; }), ends = [...C].sort((a, b) => a.v - b.v), F = (v) => H.times ? v.toFixed(1) + 'x' : pc(v);
    return {point() { const o = C[Math.floor(rnd() * C.length)], me = o.n === H.me ? 15 : 10; return rnd() < .1 ? [g.x0 + rnd() * (g.x1 - g.x0), y + 16, '#2b6a60'] : [o.px + spread() * me, o.py + spread() * me, o.c]; },
      over() { const l = H.med <= H.avg; [[H.med, W.median, '#ecfbf6', l ? -1 : 1], [H.avg, W.mean, GOLD, l ? 1 : -1]].forEach(([v, n, c, k]) => { const px = x(v); cx.strokeStyle = c; cx.lineWidth = 2; cx.beginPath(); cx.moveTo(px, g.top - 8); cx.lineTo(px, y + 16); cx.stroke(); label(`${n} ${F(v)}`, px + 10 * k, g.top + 6, c, 650, 18, k < 0 ? 'right' : 'left'); });
        const a = ends[0], b = ends[ends.length - 1], me = C.find((o) => o.n === H.me); label(`${a.n} ${F(a.v)}`, g.x0, y + 44, '#cfe5de', 600, 15, 'left'); label(`${b.n} ${F(b.v)}`, g.x1, y + 44, '#cfe5de', 600, 15, 'right'); if (me && me !== a && me !== b) label(`${me.n} ${F(me.v)}`, me.px, y + (Math.min(me.px - g.x0, g.x1 - me.px) < 280 ? 66 : 44), GREEN, 650, 16); },
      tip(a, b) { const o = C.map((r) => [Math.hypot(r.px - a, r.py - b), r]).sort((p, q) => p[0] - q[0])[0]; return o && o[0] < 22 && `${o[1].n}: ${F(o[1].v)}`; },
      hit: (a, b) => b > g.top && 'average'};
  },
  columns() {                                                       // one column of light for every company, its name below
    const g = zone(), v = [...H.points].sort((a, b) => b.v - a.v), lo = Math.min(0, ...v.map((r) => r.v)), hi = Math.max(0, ...v.map((r) => r.v)), top = g.top + 24, bot = g.bot - 34, y = (q) => top + (hi - q) / ((hi - lo) || 1) * (bot - top), cw = (g.x1 - g.x0) / v.length, bw = Math.min(58, cw * .62), F = (q) => H.times ? q.toFixed(1) + 'x' : pc(q), hue = (r) => r.n === H.me ? GREEN : r.v < 0 ? RED : r.v >= H.med ? GREEN : ICE;
    const C = v.map((r, i) => ({...r, x: g.x0 + (i + .5) * cw, a: Math.min(y(0), y(r.v)), b: Math.max(5, Math.abs(y(r.v) - y(0)))})), sum = C.reduce((s, r) => s + r.b + 12, 0);
    const wrap = (n, z) => { cx.font = font(560, z); const o = ['']; n.replace(/\s*\(.*\)/, '').split(' ').forEach((k) => { const q = (o[o.length - 1] + ' ' + k).trim(); cx.measureText(q).width > cw - 4 && o[o.length - 1] ? o.push(k) : o[o.length - 1] = q; }); return o.slice(0, 2); };
    return {point() { let q = rnd() * sum, i = 0; while (i < C.length - 1 && q > C[i].b + 12) q -= C[i++].b + 12; const r = C[i]; return [r.x + (rnd() - .5) * bw, r.a + rnd() * r.b, hue(r)]; },
      over() { [[H.med, W.median, '#ecfbf6', 0], [H.avg, W.mean, GOLD, 1]].forEach(([q, n, c, up]) => { dash(g.x0, y(q), g.x1, y(q), c); label(`${n} ${F(q)}`, g.x1, y(q) + ((H.avg > H.med) === !!up ? -8 : 20), c, 650, 17, 'right'); });
        C.forEach((r, i) => { const z = small() ? 9 : 14; if (!small()) label(F(r.v), r.x, r.a - 8, r.v < 0 ? RED : '#fff', 650, 15); if (small()) { cx.save(); cx.translate(r.x + 3, bot + 14); cx.rotate(-Math.PI / 2.6); label(r.n.split(' ')[0], 0, 0, '#cfe5de', 560, 10, 'right'); cx.restore(); } else wrap(r.n, z).forEach((l, j) => label(l, r.x, bot + 30 + j * 16, r.n === H.me ? GREEN : '#cfe5de', 560, z)); }); },
      tip(px) { const r = C[Math.floor((px - g.x0) / cw)]; return r && `${r.n}: ${F(r.v)}`; }, hit: (a, b) => b > g.top && 'average'};
  },
  scales() {                                                        // what speaks for it on the left pan, what against it on the right
    const g = zone(), pro = H.checks.filter((c) => c[0] > 0), con = H.checks.filter((c) => c[0] < 0), s = small(), mx = (g.x0 + g.x1) / 2, arm = s ? (g.x1 - g.x0) * .27 : Math.min((g.x1 - g.x0) * .31, 370), tilt = Math.max(-24, Math.min(24, (con.length - pro.length) * 8)), by = g.top + 34, ends = [[mx - arm, by - tilt], [mx + arm, by + tilt]], drop = g.bot - by - 74, pan = s ? 78 : 176, side = [pro, con];
    const pill = (k, i) => { const n = side[k].length, per = s ? 1 : 2, row = Math.floor(i / per), inrow = Math.min(per, n - row * per), pw = s ? 124 : 158, ph = s ? 23 : 32; return [ends[k][0] + (i % per - (inrow - 1) / 2) * (pw + 8) - pw / 2, ends[k][1] + drop - 8 - (row + 1) * (ph + 5), pw, ph]; };
    return {point() { const u = rnd(); if (u < .16) { const f = rnd() * 2 - 1; return [mx + f * arm, by + f * tilt + spread() * 2.5, '#9ff5d6']; } if (u < .24) return [mx + spread() * 3, by + rnd() * (g.bot + 24 - by), DIM]; if (u < .28) return [mx + spread() * 70, g.bot + 24 + spread() * 3, DIM];
        const k = u < .64 ? 0 : 1, c = k ? RED : GREEN, n = side[k].length; if (rnd() < .5 || !n) { const f = rnd() * 2 - 1; return [ends[k][0] + f * pan, ends[k][1] + drop + (1 - f * f) * 20 * Math.sqrt(rnd()), c]; } const q = pill(k, Math.floor(rnd() * n)), e = rnd() * 2 * (q[2] + q[3]); return e < q[2] ? [q[0] + e, q[1], c] : e < q[2] + q[3] ? [q[0] + q[2], q[1] + e - q[2], c] : e < 2 * q[2] + q[3] ? [q[0] + e - q[2] - q[3], q[1] + q[3], c] : [q[0], q[1] + e - 2 * q[2] - q[3], c]; },
      over() { ends.forEach((e) => { cx.strokeStyle = '#3b7a6f'; cx.lineWidth = 1.2; cx.beginPath(); cx.moveTo(e[0] - pan, e[1] + drop); cx.lineTo(e[0], e[1]); cx.lineTo(e[0] + pan, e[1] + drop); cx.stroke(); }); ring(mx, by, '#ecfbf6', 7);
        side.forEach((xs, k) => { xs.forEach((c, i) => { const q = pill(k, i); cx.fillStyle = k ? '#3a1513' : '#0b3a2d'; cx.beginPath(); cx.roundRect(q[0], q[1], q[2], q[3], 7); cx.fill(); cx.strokeStyle = k ? RED : GREEN; cx.lineWidth = 1.4; cx.stroke(); label(c[1], q[0] + q[2] / 2, q[1] + q[3] / 2 + 5, '#fff', 600, 15); }); label(`${k ? W.against : W.for}: ${xs.length}`, ends[k][0], ends[k][1] + drop + 44, k ? RED : GREEN, 650, 19); }); },
      hit: (a, b) => b > g.top && 'scales'};
  },
};
function inside(path, rule, n) { const o = []; let g = 0; while (o.length < n && g++ < n * 80) { const x = rnd() * 240, y = rnd() * 86; if (cx.isPointInPath(path, x, y, rule)) o.push([x, y]); } return o; }
function build() {
  fit(); const d = Math.min(2, devicePixelRatio || 1); w = cv.clientWidth; h = cv.clientHeight; cv.width = w * d; cv.height = h * d; seed = 7; cx.setTransform(1, 0, 0, 1, 0, 0); S = SCENES[H.kind]();
  const s = small(), signs = H.sides ? H.sides.slice(0, 2).map((x, i) => [new Path2D(x.sign), x.sign_rule, HUES[i]]) : [[new Path2D(D.sign), D.sign_rule, null]], two = signs.length > 1, n = Math.round((s ? 460 : 1500) / signs.length), wide = s ? w * .4 : Math.min(w * .36, 520), sc = (two ? wide * .56 : wide) / 240;
  P = []; const from = [], put = (tx, ty, sx, sy, r, c, net) => P.push({x: 0, y: 0, a: rnd() * w, b: rnd() * h, sx, sy, tx, ty, r, c, d: rnd() * .5, w: rnd() * 6.3, net});
  signs.forEach(([path, rule, hue], i) => { const right = s ? w * .56 : w - w * .05 - wide - (w > 1300 ? (w - 1240) / 4 : 0), ox = two ? right + i * wide * .5 : right, oy = (s ? h * .03 : h * .17) + (two ? i * 86 * sc * 1.12 : 0), at = (q) => [ox + q[0] * sc, oy + q[1] * sc];
    inside(path, rule, n).forEach((q) => { const a = at(q); put(a[0], a[1], a[0], a[1], .8 + rnd() * 1.1, hue || (rnd() < .5 ? ICE : GREEN)); }); inside(path, rule, n).forEach((q) => from.push(at(q))); });
  from.forEach((a) => { const q = S.point(); put(q[0], q[1], a[0], a[1], .8 + rnd() * 1.2, q[2]); });
  for (let i = 0; i < (s ? 30 : 70); i++) { const x = rnd() * w, y = rnd() * h; put(x, y, x, y, 1.4, '#5fbfae', 1); const q = P[P.length - 1]; q.a = x; q.b = y; }
}
const M = {x: -999, y: -999}; cv.parentNode.addEventListener('pointermove', (e) => { const r = cv.getBoundingClientRect(); M.x = e.clientX - r.left; M.y = e.clientY - r.top; const s = S.tip && performance.now() - t0 > 4200 && S.tip(M.x, M.y); if (s && M.y > zone().top - 20) { tip.textContent = s; tip.style.opacity = 1; tip.style.left = Math.min(innerWidth - 290, e.clientX + 14) + 'px'; tip.style.top = e.clientY + 16 + 'px'; } }); cv.parentNode.addEventListener('pointerleave', () => { M.x = M.y = -999; });
const ez = (t) => t < 0 ? 0 : t > 1 ? 1 : t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
function draw(now) {
  const t = still ? 9 : (now - t0) / 1000; cx.setTransform(cv.width / w, 0, 0, cv.height / h, 0, 0); cx.clearRect(0, 0, w, h);
  const net = P.filter((q) => q.net); cx.lineWidth = .7;
  for (let i = 0; i < net.length; i++) for (let j = i + 1; j < net.length; j++) { const a = net[i], b = net[j], d = Math.hypot(a.x - b.x, a.y - b.y); if (d < 130) { cx.strokeStyle = `rgba(95,191,174,${(1 - d / 130) * .26})`; cx.beginPath(); cx.moveTo(a.x, a.y); cx.lineTo(b.x, b.y); cx.stroke(); } }
  for (const q of P) { const e1 = ez((t - .5 - q.d) / 1.2), e2 = ez((t - 2.4 - q.d) / 1.4), j = still ? 0 : Math.sin(now / 900 + q.w) * (q.net ? 9 : .7), mx = q.a + (q.sx - q.a) * e1, my = q.b + (q.sy - q.b) * e1; q.x = mx + (q.tx - mx) * e2 + j; q.y = my + (q.ty - my) * e2 + (q.net ? Math.cos(now / 1100 + q.w) * 9 : j * .6); const dx = q.x - M.x, dy = q.y - M.y, dd = dx * dx + dy * dy; if (dd < 4900 && !still) { const k = (1 - Math.sqrt(dd) / 70) * 16 / (Math.sqrt(dd) + 1); q.x += dx * k; q.y += dy * k; } cx.globalAlpha = q.net ? .7 : .9; cx.fillStyle = q.c; cx.beginPath(); cx.arc(q.x, q.y, q.r, 0, 6.3); cx.fill(); }
  const show = ez(t - 3.6); if (show > 0) { cx.globalAlpha = show; S.over(); }
  cx.globalAlpha = 1; if (!still) raf = requestAnimationFrame(draw);
}
function play() { cancelAnimationFrame(raf); build(); t0 = performance.now(); still ? draw(0) : raf = requestAnimationFrame(draw); }
cv.setAttribute('aria-label', D.kind ? $('#what').textContent : `${W.profit}: ${YRS.map((y) => y.year + ' ' + usd(y.net_income)).join(', ')}`);
cv.onclick = (e) => { const id = S.hit && S.hit(e.offsetX, e.offsetY), el = id && document.getElementById(id); if (el) el.scrollIntoView({block: 'center'}); };
let rz; addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { if (cv.clientWidth !== w) { build(); t0 = performance.now() - 9000; still && draw(0); } }, 150); });
new IntersectionObserver((e) => { cancelAnimationFrame(raf); if (e[0].isIntersecting && !still && t0) raf = requestAnimationFrame(draw); }).observe(cv);
play();
})();
