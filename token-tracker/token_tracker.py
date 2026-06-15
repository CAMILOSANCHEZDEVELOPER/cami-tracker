#!/usr/bin/env python3
"""
Monitor de Tokens · Claude Code  (V1)
=====================================
Lee los transcripts locales de Claude Code en ~/.claude/projects/<proyecto>/*.jsonl
y expone un dashboard en localhost para analizar el consumo de tokens por:
  - fecha (rango)
  - modelo de IA
  - proyecto
  - tipo de token (input / output / caché leído / caché creado)
y una comparación ANTES vs DESPUÉS de una fecha de corte (para medir el ahorro
tras adoptar una técnica como el grafo de Graphify).

PRIVACIDAD: solo se leen los contadores de uso (usage) y metadatos (modelo,
fecha, proyecto). NO se almacena ni se muestra el contenido de los mensajes.

Uso:
    python token_tracker.py            # sirve en http://localhost:8099
    python token_tracker.py 8100       # otro puerto
Solo usa la librería estándar de Python (sin pip).
"""

import os
import sys
import glob
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECTS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "projects")
_cache = {"t": 0.0, "data": None}


def model_family(model: str) -> str:
    m = (model or "").lower()
    if "opus" in m:
        return "Opus"
    if "sonnet" in m:
        return "Sonnet"
    if "haiku" in m:
        return "Haiku"
    if "fable" in m:
        return "Fable"
    if not m or m == "unknown":
        return "Desconocido"
    return model


def parse_all():
    """Devuelve filas agregadas por (fecha, proyecto, modelo)."""
    rows = {}
    folder_label = {}
    if not os.path.isdir(PROJECTS_DIR):
        return {"rows": [], "projectsDir": PROJECTS_DIR, "error": "No existe ~/.claude/projects"}

    for folder in os.listdir(PROJECTS_DIR):
        fpath = os.path.join(PROJECTS_DIR, folder)
        if not os.path.isdir(fpath):
            continue
        for jf in glob.glob(os.path.join(fpath, "*.jsonl")):
            try:
                fh = open(jf, "r", encoding="utf-8", errors="ignore")
            except Exception:
                continue
            with fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    # Etiqueta de proyecto a partir del cwd real (la 1ra vez que aparece).
                    if folder not in folder_label:
                        cwd = obj.get("cwd")
                        if isinstance(cwd, str) and cwd:
                            folder_label[folder] = os.path.basename(cwd.rstrip("\\/")) or folder
                    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                    usage = msg.get("usage") or obj.get("usage")
                    if not isinstance(usage, dict):
                        continue
                    model = msg.get("model") or obj.get("model") or "unknown"
                    ts = obj.get("timestamp") or obj.get("ts") or ""
                    date = ts[:10] if isinstance(ts, str) and len(ts) >= 10 else "sin-fecha"
                    inp = int(usage.get("input_tokens", 0) or 0)
                    out = int(usage.get("output_tokens", 0) or 0)
                    cc = int(usage.get("cache_creation_input_tokens", 0) or 0)
                    cr = int(usage.get("cache_read_input_tokens", 0) or 0)
                    if (inp + out + cc + cr) == 0:
                        continue
                    key = (date, folder, model)
                    r = rows.get(key)
                    if r is None:
                        r = {"date": date, "_folder": folder, "model": model,
                             "family": model_family(model),
                             "input": 0, "output": 0, "cacheCreate": 0, "cacheRead": 0, "messages": 0}
                        rows[key] = r
                    r["input"] += inp
                    r["output"] += out
                    r["cacheCreate"] += cc
                    r["cacheRead"] += cr
                    r["messages"] += 1

    out_rows = []
    for r in rows.values():
        r["project"] = folder_label.get(r["_folder"], r["_folder"])
        r.pop("_folder", None)
        out_rows.append(r)
    out_rows.sort(key=lambda x: (x["date"], x["project"]))
    return {"rows": out_rows, "projectsDir": PROJECTS_DIR, "error": None}


def get_data():
    if _cache["data"] is not None and (time.time() - _cache["t"]) < 8:
        return _cache["data"]
    d = parse_all()
    _cache["data"] = d
    _cache["t"] = time.time()
    return d


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # silencioso

    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/data"):
            self._send(200, json.dumps(get_data()), "application/json; charset=utf-8")
            return
        if self.path.startswith("/api/refresh"):
            _cache["data"] = None
            self._send(200, json.dumps(get_data()), "application/json; charset=utf-8")
            return
        self._send(200, HTML, "text/html; charset=utf-8")


HTML = r'''<!doctype html>
<html lang="es"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Monitor de Tokens · Claude Code</title>
<style>
  :root{ --bg:#0b1220; --panel:#121b2e; --panel2:#172033; --line:#243049; --txt:#e7edf7; --mut:#8aa0c0;
    --in:#38bdf8; --out:#a78bfa; --cr:#34d399; --cc:#f59e0b; --grad1:#2c8600; --grad2:#39a900; }
  *{box-sizing:border-box}
  body{margin:0;background:radial-gradient(1200px 600px at 20% -10%,#13213b,transparent),var(--bg);color:var(--txt);
    font-family:Segoe UI,system-ui,Arial,sans-serif;font-size:14px}
  .wrap{max-width:1200px;margin:0 auto;padding:22px}
  h1{font-size:22px;margin:0 0 2px} .sub{color:var(--mut);font-size:13px;margin-bottom:18px}
  .panel{background:linear-gradient(180deg,rgba(255,255,255,.03),transparent),var(--panel);border:1px solid var(--line);
    border-radius:14px;padding:16px;margin-bottom:16px}
  .row{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
  label{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--mut);margin-bottom:5px}
  input[type=date],select{background:#0e1626;color:var(--txt);border:1px solid var(--line);border-radius:9px;padding:8px 10px;font-size:13px}
  .chips{display:flex;flex-wrap:wrap;gap:6px}
  .chip{background:#0e1626;border:1px solid var(--line);border-radius:999px;padding:5px 11px;cursor:pointer;font-size:12px;color:var(--mut);user-select:none}
  .chip.on{background:linear-gradient(90deg,var(--grad1),var(--grad2));color:#fff;border-color:transparent}
  .btn{background:#0e1626;border:1px solid var(--line);color:var(--txt);border-radius:9px;padding:8px 12px;cursor:pointer;font-size:13px}
  .btn:hover{border-color:#3a4a6b}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
  .kpi{background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:14px}
  .kpi .lab{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.06em}
  .kpi .val{font-size:26px;font-weight:800;margin-top:6px}
  .kpi .sub2{font-size:11px;color:var(--mut);margin-top:4px}
  .grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
  @media(max-width:820px){.grid2{grid-template-columns:1fr}}
  .bar-row{display:flex;align-items:center;gap:10px;margin:7px 0;font-size:13px}
  .bar-row .nm{width:140px;flex-shrink:0;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .bar-track{flex:1;height:16px;background:#0e1626;border-radius:8px;overflow:hidden}
  .bar-fill{height:100%;border-radius:8px;background:linear-gradient(90deg,var(--grad1),var(--grad2))}
  .bar-val{width:120px;text-align:right;font-variant-numeric:tabular-nums;color:var(--txt)}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line)}
  th{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.05em}
  td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
  .cmp{display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px;align-items:center}
  @media(max-width:820px){.cmp{grid-template-columns:1fr}}
  .cmp .box{background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:14px;text-align:center}
  .cmp .big{font-size:24px;font-weight:800}
  .delta.up{color:#f87171}.delta.down{color:#34d399}
  .legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--mut);font-size:12px;margin-top:8px}
  .dot{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
  details{margin-top:8px} summary{cursor:pointer;color:var(--mut)}
  .ratebox{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-top:8px;font-size:12px}
  .ratebox input{width:100%;background:#0e1626;color:var(--txt);border:1px solid var(--line);border-radius:7px;padding:5px}
  .muted{color:var(--mut)}
</style></head>
<body><div class="wrap">
  <h1>📊 Monitor de Tokens · Claude Code</h1>
  <div class="sub">Lee tus transcripts locales (<span id="pdir" class="muted"></span>). Solo cuenta tokens — no lee el contenido de tus conversaciones.</div>

  <div class="panel">
    <div class="row">
      <div><label>Desde</label><input type="date" id="from"></div>
      <div><label>Hasta</label><input type="date" id="to"></div>
      <div><label>Fecha de corte (antes/después)</label><input type="date" id="cut"></div>
      <div style="flex:1"></div>
      <button class="btn" id="reload">↻ Recargar datos</button>
    </div>
    <div style="margin-top:12px"><label>Proyectos</label><div class="chips" id="projects"></div></div>
    <div style="margin-top:12px"><label>Modelos</label><div class="chips" id="models"></div></div>
  </div>

  <div class="panel">
    <div class="kpis" id="kpis"></div>
    <div class="legend">
      <span><span class="dot" style="background:var(--in)"></span>Input</span>
      <span><span class="dot" style="background:var(--out)"></span>Output</span>
      <span><span class="dot" style="background:var(--cr)"></span>Caché leído (barato)</span>
      <span><span class="dot" style="background:var(--cc)"></span>Caché creado</span>
    </div>
  </div>

  <div class="panel">
    <h3 style="margin:0 0 4px">Antes vs Después del corte <span class="muted" id="cutlabel"></span></h3>
    <div class="muted" style="font-size:12px;margin-bottom:10px">Mide el ahorro tras adoptar el grafo (u otra técnica). Ajusta la "fecha de corte" arriba.</div>
    <div class="cmp" id="cmp"></div>
  </div>

  <div class="grid2">
    <div class="panel"><h3 style="margin:0 0 10px">Tokens por día</h3><div id="byday"></div></div>
    <div class="panel"><h3 style="margin:0 0 10px">Tokens por modelo</h3><div id="bymodel"></div></div>
  </div>
  <div class="grid2">
    <div class="panel"><h3 style="margin:0 0 10px">Tokens por proyecto</h3><div id="byproject"></div></div>
    <div class="panel">
      <h3 style="margin:0 0 10px">Costo estimado</h3>
      <div id="cost"></div>
      <details><summary>Editar tarifas (USD por millón de tokens)</summary>
        <div class="muted" style="font-size:12px;margin-top:6px">Aproximadas y editables. Se guardan en este navegador.</div>
        <div id="rates"></div>
      </details>
    </div>
  </div>

  <div class="panel">
    <h3 style="margin:0 0 10px">Detalle por día</h3>
    <div style="overflow-x:auto"><table id="tbl"><thead><tr>
      <th>Fecha</th><th>Proyecto</th><th>Modelo</th><th class="num">Input</th><th class="num">Output</th>
      <th class="num">Caché leído</th><th class="num">Caché creado</th><th class="num">Total</th></tr></thead>
      <tbody id="tbody"></tbody></table></div>
  </div>
</div>

<script>
const FAMILIES = ['Opus','Sonnet','Haiku','Fable','Desconocido'];
const DEFAULT_RATES = {
  Opus:{in:15, out:75, cc:18.75, cr:1.5}, Sonnet:{in:3, out:15, cc:3.75, cr:0.3},
  Haiku:{in:0.8, out:4, cc:1, cr:0.08}, Fable:{in:5, out:25, cc:6.25, cr:0.5},
  Desconocido:{in:0, out:0, cc:0, cr:0}
};
let RAW=[], selProjects=new Set(), selModels=new Set();
const $=s=>document.querySelector(s);
const fmt=n=>n.toLocaleString('es-CO');
const fmtUSD=n=>'$'+n.toLocaleString('es-CO',{minimumFractionDigits:2,maximumFractionDigits:2});
function getRates(){ try{return JSON.parse(localStorage.getItem('tt_rates'))||DEFAULT_RATES}catch(e){return DEFAULT_RATES} }
function setRates(r){ localStorage.setItem('tt_rates', JSON.stringify(r)); }

async function load(refresh){
  const r = await fetch(refresh?'/api/refresh':'/api/data'); const d = await r.json();
  RAW = d.rows||[]; $('#pdir').textContent = d.projectsDir||'';
  const projs=[...new Set(RAW.map(x=>x.project))].sort();
  const mods=[...new Set(RAW.map(x=>x.family))].sort();
  if(selProjects.size===0) projs.forEach(p=>selProjects.add(p));
  if(selModels.size===0) mods.forEach(m=>selModels.add(m));
  renderChips('#projects', projs, selProjects);
  renderChips('#models', mods, selModels);
  // rango de fechas por defecto
  const dates=RAW.map(x=>x.date).filter(x=>x!=='sin-fecha').sort();
  if(dates.length && !$('#from').value){ $('#from').value=dates[0]; $('#to').value=dates[dates.length-1]; }
  renderRates(); render();
}
function renderChips(sel, items, set){
  const el=$(sel); el.innerHTML='';
  items.forEach(it=>{ const c=document.createElement('div'); c.className='chip'+(set.has(it)?' on':'');
    c.textContent=it; c.onclick=()=>{ set.has(it)?set.delete(it):set.add(it); c.classList.toggle('on'); render(); }; el.appendChild(c); });
}
function renderRates(){
  const r=getRates(); const box=$('#rates'); box.innerHTML='';
  FAMILIES.forEach(f=>{
    const wrap=document.createElement('div'); wrap.style.marginTop='8px';
    wrap.innerHTML='<div style="font-weight:600;margin-bottom:3px">'+f+'</div>';
    const grid=document.createElement('div'); grid.className='ratebox';
    [['in','input'],['out','output'],['cc','caché creado'],['cr','caché leído']].forEach(([k,lab])=>{
      const i=document.createElement('input'); i.type='number'; i.step='0.01'; i.value=(r[f]&&r[f][k])||0; i.title=lab;
      i.oninput=()=>{ const rr=getRates(); rr[f]=rr[f]||{}; rr[f][k]=parseFloat(i.value)||0; setRates(rr); render(); };
      grid.appendChild(i);
    });
    wrap.appendChild(grid); box.appendChild(wrap);
  });
}
function filtered(){
  const f=$('#from').value, t=$('#to').value;
  return RAW.filter(x=> selProjects.has(x.project) && selModels.has(x.family)
    && (!f || x.date>=f) && (!t || x.date<=t) && x.date!=='sin-fecha');
}
function sum(rows){ const s={input:0,output:0,cacheCreate:0,cacheRead:0,messages:0};
  rows.forEach(r=>{s.input+=r.input;s.output+=r.output;s.cacheCreate+=r.cacheCreate;s.cacheRead+=r.cacheRead;s.messages+=r.messages;}); return s; }
function total(s){ return s.input+s.output+s.cacheCreate+s.cacheRead; }
function cost(rows){ const r=getRates(); let c=0;
  rows.forEach(x=>{ const t=r[x.family]||DEFAULT_RATES[x.family]||{in:0,out:0,cc:0,cr:0};
    c += x.input/1e6*t.in + x.output/1e6*t.out + x.cacheCreate/1e6*t.cc + x.cacheRead/1e6*t.cr; }); return c; }
function bars(sel, map){
  const el=$(sel); el.innerHTML=''; const entries=Object.entries(map).sort((a,b)=>b[1]-a[1]);
  const max=Math.max(1,...entries.map(e=>e[1]));
  entries.forEach(([k,v])=>{ const row=document.createElement('div'); row.className='bar-row';
    row.innerHTML='<div class="nm" title="'+k+'">'+k+'</div><div class="bar-track"><div class="bar-fill" style="width:'+Math.max(2,v/max*100)+'%"></div></div><div class="bar-val">'+fmt(v)+'</div>';
    el.appendChild(row); });
}
function render(){
  const rows=filtered(); const s=sum(rows);
  // KPIs
  const kpis=[
    ['Tokens totales', fmt(total(s)), s.messages+' turnos'],
    ['Input', fmt(s.input), ''],
    ['Output', fmt(s.output), ''],
    ['Caché leído', fmt(s.cacheRead), 'reutilización barata'],
    ['Caché creado', fmt(s.cacheCreate), ''],
    ['Costo estimado', fmtUSD(cost(rows)), 'tarifas editables'],
  ];
  $('#kpis').innerHTML = kpis.map(k=>'<div class="kpi"><div class="lab">'+k[0]+'</div><div class="val">'+k[1]+'</div><div class="sub2">'+k[2]+'</div></div>').join('');
  // por día / modelo / proyecto
  const byDay={}, byModel={}, byProject={};
  rows.forEach(r=>{ const t=total({input:r.input,output:r.output,cacheCreate:r.cacheCreate,cacheRead:r.cacheRead});
    byDay[r.date]=(byDay[r.date]||0)+t; byModel[r.family]=(byModel[r.family]||0)+t; byProject[r.project]=(byProject[r.project]||0)+t; });
  bars('#byday', byDay); bars('#bymodel', byModel); bars('#byproject', byProject);
  // costo por modelo
  const cByModel={}; rows.forEach(r=>{ cByModel[r.family]=(cByModel[r.family]||0)+cost([r]); });
  $('#cost').innerHTML = Object.entries(cByModel).sort((a,b)=>b[1]-a[1])
    .map(([k,v])=>'<div class="bar-row"><div class="nm">'+k+'</div><div class="bar-track"><div class="bar-fill" style="width:'+Math.max(2,v/Math.max(0.0001,Math.max(...Object.values(cByModel)))*100)+'%"></div></div><div class="bar-val">'+fmtUSD(v)+'</div></div>').join('') || '<div class="muted">Sin datos</div>';
  // tabla
  const tb=$('#tbody'); tb.innerHTML = rows.slice().sort((a,b)=>b.date.localeCompare(a.date)).slice(0,400).map(r=>{
    const t=r.input+r.output+r.cacheCreate+r.cacheRead;
    return '<tr><td>'+r.date+'</td><td>'+r.project+'</td><td>'+r.family+'</td><td class="num">'+fmt(r.input)+'</td><td class="num">'+fmt(r.output)+'</td><td class="num">'+fmt(r.cacheRead)+'</td><td class="num">'+fmt(r.cacheCreate)+'</td><td class="num">'+fmt(t)+'</td></tr>';
  }).join('');
  // antes vs despues
  const cut=$('#cut').value; $('#cutlabel').textContent = cut? '('+cut+')':'(elige una fecha)';
  const before=rows.filter(r=>cut && r.date < cut), after=rows.filter(r=>cut && r.date >= cut);
  const tb_=total(sum(before)), ta_=total(sum(after));
  const box=(title,s2,extra)=>'<div class="box"><div class="muted" style="font-size:12px">'+title+'</div><div class="big">'+fmt(total(s2))+'</div><div class="muted" style="font-size:12px">'+fmt(s2.messages)+' turnos · '+fmtUSD(extra)+'</div></div>';
  let deltaHtml='<div class="box"><div class="muted" style="font-size:12px">Cambio</div>';
  if(!cut){ deltaHtml+='<div class="big muted">—</div><div class="muted" style="font-size:12px">define la fecha de corte</div>'; }
  else { const d = tb_>0? ((ta_-tb_)/tb_*100):0; const cls=d>0?'up':'down';
    deltaHtml+='<div class="big delta '+cls+'">'+(d>0?'+':'')+d.toFixed(1)+'%</div><div class="muted" style="font-size:12px">'+(d<0?'ahorro vs antes':'más que antes')+'</div>'; }
  deltaHtml+='</div>';
  $('#cmp').innerHTML = box('Antes del corte', sum(before), cost(before)) + deltaHtml + box('Después del corte', sum(after), cost(after));
}
['from','to','cut'].forEach(id=>$('#'+id).addEventListener('change',render));
$('#reload').onclick=()=>load(true);
load(false);
</script>
</body></html>'''


def main():
    port = 8099
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Monitor de Tokens corriendo en  http://localhost:{port}")
    print(f"Leyendo: {PROJECTS_DIR}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
