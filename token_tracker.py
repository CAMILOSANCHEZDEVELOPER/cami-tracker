#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CamiTrack — Motor (V4)
======================
Panel tipo "Motor Agentico" para tu imperio de IA. Un solo servidor (solo libreria
estandar de Python) que muestra, leyendo directo tus archivos (CERO tokens de Claude):

  - Inicio:    racha de dias activos, score, gasto en IA, tiempo ahorrado, actividad,
               suscripciones vs equivalente en tokens.
  - Skills:    cada comando/skill que usas, cuantas veces, cuanto tiempo/dinero ahorra.
  - Memoria:   mapa de nodos de tu memoria (memory/*.md + CLAUDE.md) con [[enlaces]].
  - Actividad: actividad por dia, sesiones recientes, por modelo y por proyecto.
  - Config:    tarifas, suscripciones, y el TOGGLE de IA (Claude vs Hermes/Ollama)
               para los analisis inteligentes.

El "analisis IA" es lo unico que llama a un modelo: lo eliges tu. Hermes = Ollama local
(gratis). Claude = API (requiere key). Mostrar/contar/sumar NO usa IA: es Python puro.

Uso:   python token_tracker.py [puerto] [host] [clave]
"""

import os
import sys
import glob
import json
import time
import re
import socket
import subprocess
import datetime
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HOME = os.path.expanduser("~")
PROJECTS_DIR = os.path.join(HOME, ".claude", "projects")
GRAPH_JSON = os.environ.get("GRAPHIFY_GRAPH_JSON") or os.path.join(
    HOME, "Desktop", "CERTIFICATON OFICIAL", "graphify-out", "graph.json")
PROJECT_DIR = os.path.dirname(os.path.dirname(GRAPH_JSON))
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "tracker_config.json")
APIKEY = "6969"

RUN_CMDS = {
    "extract":  {"argv": ["graphify", "extract", ".", "--force"], "args": 0},
    "cluster":  {"argv": ["graphify", "cluster-only", ".", "--no-label"], "args": 0},
    "update":   {"argv": ["graphify", "update", "./src"], "args": 0},
    "callflow": {"argv": ["graphify", "export", "callflow-html"], "args": 0},
    "hook":     {"argv": ["graphify", "hook", "install"], "args": 0},
    "version":  {"argv": ["graphify", "--version"], "args": 0},
    "claudeinstall": {"argv": ["graphify", "claude", "install"], "args": 0},
    "prs":      {"argv": ["graphify", "prs"], "args": 0},
    "query":    {"argv": ["graphify", "query"], "args": 1},
    "explain":  {"argv": ["graphify", "explain"], "args": 1},
    "path":     {"argv": ["graphify", "path"], "args": 2},
}

DEFAULT_RATES = {
    "Opus 4.8":   {"in": 15,  "out": 75, "cc": 18.75, "cr": 1.5},
    "Opus 4.7":   {"in": 15,  "out": 75, "cc": 18.75, "cr": 1.5},
    "Sonnet 4.6": {"in": 3,   "out": 15, "cc": 3.75,  "cr": 0.3},
    "Haiku 4.5":  {"in": 0.8, "out": 4,  "cc": 1,     "cr": 0.08},
    "Fable 5":    {"in": 5,   "out": 25, "cc": 6.25,  "cr": 0.5},
    "Desconocido": {"in": 3,  "out": 15, "cc": 3.75,  "cr": 0.3},
}

DEFAULT_CONFIG = {
    "hourlyRate": 25,
    "copPerUsd": 4000,
    "aiBackend": "hermes",
    "ollamaModel": "",
    "ollamaUrl": "http://localhost:11434",
    "claudeApiKey": "",
    "rates": DEFAULT_RATES,
    "skillMinutes": {},
    "defaultSkillMinutes": 6,
    "subscriptions": [
        {"name": "Claude Max 20x", "provider": "Anthropic", "price": 200},
        {"name": "ChatGPT Plus", "provider": "OpenAI", "price": 20},
    ],
}

FCOLOR = {"Opus 4.8": "#a78bfa", "Opus 4.7": "#8b5cf6", "Sonnet 4.6": "#38bdf8",
          "Haiku 4.5": "#34d399", "Fable 5": "#f472b6", "Desconocido": "#94a3b8"}

CMD_RE = re.compile(r"<command-name>\s*/?([A-Za-z0-9_:.\-]{1,60})")
LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
_scan_cache = {"t": 0.0, "data": None}


# ----------------------------------------------------------------------- config
def read_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        if os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user = json.load(f)
            if isinstance(user, dict):
                for k, v in user.items():
                    if k == "rates" and isinstance(v, dict):
                        rr = dict(DEFAULT_RATES)
                        rr.update(v)
                        cfg["rates"] = rr
                    else:
                        cfg[k] = v
    except Exception:
        pass
    return cfg


def write_config(patch):
    cfg = read_config()
    if isinstance(patch, dict):
        for k, v in patch.items():
            if k == "claudeApiKey" and v == "__keep__":
                continue
            cfg[k] = v
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return cfg


def public_config(cfg):
    c = json.loads(json.dumps(cfg))
    c["hasClaudeKey"] = bool(cfg.get("claudeApiKey"))
    c.pop("claudeApiKey", None)
    return c


# ------------------------------------------------------------------------ utils
def model_family(model):
    m = (model or "").lower()
    if "opus" in m and "4-8" in m:
        return "Opus 4.8"
    if "opus" in m and ("4-7" in m or "4.7" in m):
        return "Opus 4.7"
    if "opus" in m:
        return "Opus 4.8"
    if "sonnet" in m:
        return "Sonnet 4.6"
    if "haiku" in m:
        return "Haiku 4.5"
    if "fable" in m:
        return "Fable 5"
    if not m or m == "unknown":
        return "Desconocido"
    return model


def relt_epoch(ep):
    s = max(0.0, time.time() - ep)
    if s < 3600:
        return "hace %dm" % int(s / 60)
    if s < 86400:
        return "hace %dh" % int(s / 3600)
    return "hace %dd" % int(s / 86400)


def relt_iso(ts):
    try:
        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return relt_epoch(dt.timestamp())
    except Exception:
        return ""


def cost_of(tok, rate):
    return (tok.get("input", 0) / 1e6 * rate["in"] + tok.get("output", 0) / 1e6 * rate["out"]
            + tok.get("cacheCreate", 0) / 1e6 * rate["cc"] + tok.get("cacheRead", 0) / 1e6 * rate["cr"])


def fmt_dur(secs):
    s = int(secs)
    if s < 60:
        return "%ds" % s
    if s < 3600:
        return "%dm" % (s // 60)
    return "%dh %dm" % (s // 3600, (s % 3600) // 60)


def row_cost(r, rates):
    rate = rates.get(r["family"]) or rates.get("Desconocido") or DEFAULT_RATES["Desconocido"]
    return cost_of(r, rate)


def port_open(host, port, t=0.4):
    try:
        s = socket.create_connection((host, port), timeout=t)
        s.close()
        return True
    except Exception:
        return False


# ------------------------------------------------------------------- scan jsonl
def scan_all():
    rows = {}
    folder_label = {}
    sessions = set()
    sessmap = {}
    commands = {}
    today = datetime.date.today()
    last7 = set((today - datetime.timedelta(d)).isoformat() for d in range(7))
    if not os.path.isdir(PROJECTS_DIR):
        return {"rows": [], "sessions": [], "commands": {}, "folderLabel": {},
                "projectsDir": PROJECTS_DIR, "error": "No existe ~/.claude/projects"}
    for folder in os.listdir(PROJECTS_DIR):
        fpath = os.path.join(PROJECTS_DIR, folder)
        if not os.path.isdir(fpath):
            continue
        for jf in glob.glob(os.path.join(fpath, "*.jsonl")):
            session_id = os.path.splitext(os.path.basename(jf))[0]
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
                    ts = obj.get("timestamp") or obj.get("ts") or ""
                    date = ts[:10] if isinstance(ts, str) and len(ts) >= 10 else "sin-fecha"
                    if folder not in folder_label:
                        cwd = obj.get("cwd")
                        if isinstance(cwd, str) and cwd:
                            folder_label[folder] = os.path.basename(cwd.rstrip("\\/")) or folder
                    if "command-name" in line:
                        m = CMD_RE.search(line)
                        if m:
                            nm = m.group(1)
                            c = commands.get(nm)
                            if c is None:
                                c = {"count": 0, "count7d": 0, "last": ""}
                                commands[nm] = c
                            c["count"] += 1
                            if date in last7:
                                c["count7d"] += 1
                            if ts > c["last"]:
                                c["last"] = ts
                    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                    usage = msg.get("usage") or obj.get("usage")
                    if not isinstance(usage, dict):
                        continue
                    model = msg.get("model") or obj.get("model") or "unknown"
                    inp = int(usage.get("input_tokens", 0) or 0)
                    out = int(usage.get("output_tokens", 0) or 0)
                    cc = int(usage.get("cache_creation_input_tokens", 0) or 0)
                    cr = int(usage.get("cache_read_input_tokens", 0) or 0)
                    if (inp + out + cc + cr) == 0:
                        continue
                    sid = obj.get("sessionId") or session_id
                    sessions.add((date, folder, sid))
                    fam = model_family(model)
                    key = (date, folder, fam)
                    r = rows.get(key)
                    if r is None:
                        r = {"date": date, "_folder": folder, "family": fam,
                             "input": 0, "output": 0, "cacheCreate": 0, "cacheRead": 0, "messages": 0}
                        rows[key] = r
                    r["input"] += inp
                    r["output"] += out
                    r["cacheCreate"] += cc
                    r["cacheRead"] += cr
                    r["messages"] += 1
                    sk = (folder, sid)
                    sm = sessmap.get(sk)
                    if sm is None:
                        sm = {"session": sid, "_folder": folder, "input": 0, "output": 0,
                              "cacheCreate": 0, "cacheRead": 0, "messages": 0, "famtok": {},
                              "first": ts, "last": ts, "lastDate": date}
                        sessmap[sk] = sm
                    sm["input"] += inp
                    sm["output"] += out
                    sm["cacheCreate"] += cc
                    sm["cacheRead"] += cr
                    sm["messages"] += 1
                    sm["famtok"][fam] = sm["famtok"].get(fam, 0) + (inp + out + cc + cr)
                    if ts:
                        if not sm["first"] or ts < sm["first"]:
                            sm["first"] = ts
                        if ts > sm["last"]:
                            sm["last"] = ts
                            sm["lastDate"] = date
    out_rows = []
    for r in rows.values():
        r["project"] = folder_label.get(r["_folder"], r["_folder"])
        r.pop("_folder", None)
        out_rows.append(r)
    out_rows.sort(key=lambda x: (x["date"], x["project"]))
    sess = [{"date": d, "project": folder_label.get(f, f), "session": s} for (d, f, s) in sessions]
    runs = []
    for sm in sessmap.values():
        ft = sm.pop("famtok", {})
        sm["family"] = max(ft, key=ft.get) if ft else "Desconocido"
        sm["project"] = folder_label.get(sm["_folder"], sm["_folder"])
        sm.pop("_folder", None)
        runs.append(sm)
    return {"rows": out_rows, "sessions": sess, "commands": commands, "runs": runs,
            "folderLabel": folder_label, "projectsDir": PROJECTS_DIR, "error": None}


def get_scan():
    if _scan_cache["data"] is not None and (time.time() - _scan_cache["t"]) < 8:
        return _scan_cache["data"]
    _scan_cache["data"] = scan_all()
    _scan_cache["t"] = time.time()
    return _scan_cache["data"]


# --------------------------------------------------------------------- overview
def calc_streak(active):
    if not active:
        return 0
    today = datetime.date.today()
    start = today if today.isoformat() in active else (today - datetime.timedelta(1))
    if start.isoformat() not in active:
        return 0
    s = 0
    d = start
    while d.isoformat() in active:
        s += 1
        d = d - datetime.timedelta(1)
    return s


def get_overview(scan, cfg, days=28):
    rows = scan["rows"]
    rates = cfg["rates"]
    today = datetime.date.today()
    window = [(today - datetime.timedelta(d)).isoformat() for d in range(days)][::-1]
    win_set = set(window)
    last7 = set((today - datetime.timedelta(d)).isoformat() for d in range(7))

    daily = {d: 0.0 for d in window}
    spend_win = 0.0
    tokens_win = 0
    turns_total = 0
    turns_7d = 0
    active_all = set()
    proj_win = set()

    for r in rows:
        c = row_cost(r, rates)
        turns_total += r["messages"]
        if r["date"] != "sin-fecha":
            active_all.add(r["date"])
        if r["date"] in win_set:
            daily[r["date"]] += c
            spend_win += c
            tokens_win += r["input"] + r["output"] + r["cacheCreate"] + r["cacheRead"]
            proj_win.add(r["project"])
        if r["date"] in last7:
            turns_7d += r["messages"]

    sess_win = sum(1 for s in scan["sessions"] if s["date"] in win_set)
    streak = calc_streak(active_all)
    active_win = len(active_all & win_set)
    subs_total = sum(float(s.get("price", 0) or 0) for s in cfg.get("subscriptions", []))

    score = 0
    score += min(40, streak * 8)
    score += 20 if os.path.isfile(GRAPH_JSON) else 0
    score += min(25, active_win * 2)
    score += min(15, len(glob.glob(os.path.join(PROJECTS_DIR, "*", "memory", "*.md"))))
    score = min(100, int(score))

    return {
        "spendWin": round(spend_win, 2),
        "spendCop": round(spend_win * cfg["copPerUsd"]),
        "spark": [round(daily[d], 4) for d in window],
        "sparkDates": window,
        "diasActivos": active_win,
        "streak": streak,
        "turns": turns_total,
        "turns7d": turns_7d,
        "proyectos": len(proj_win),
        "sesiones": sess_win,
        "tokensWin": tokens_win,
        "score": score,
        "subsTotal": round(subs_total, 2),
        "subsCop": round(subs_total * cfg["copPerUsd"]),
        "apiEquiv": round(spend_win, 2),
        "days": days,
    }


# ----------------------------------------------------------------------- skills
SKILL_ICONS = {"graphify": "\U0001F578️", "compact": "\U0001F9F9", "clear": "✨",
               "code-review": "\U0001F50E", "loop": "\U0001F501"}


def get_skills(scan, cfg):
    cmds = scan["commands"]
    mins_cfg = cfg.get("skillMinutes", {})
    dmin = float(cfg.get("defaultSkillMinutes", 6))
    rate_h = float(cfg.get("hourlyRate", 25))
    out = []
    for name, info in cmds.items():
        mins = float(mins_cfg.get(name, dmin))
        saved_min = info["count"] * mins
        money = saved_min / 60.0 * rate_h
        out.append({
            "name": name,
            "uses": info["count"],
            "uses7d": info.get("count7d", 0),
            "minPerUse": mins,
            "savedMin": round(saved_min),
            "savedUsd": round(money, 2),
            "savedUsd7d": round(info.get("count7d", 0) * mins / 60.0 * rate_h, 2),
            "lastRel": relt_iso(info.get("last", "")),
            "icon": SKILL_ICONS.get(name, "⚙️"),
        })
    out.sort(key=lambda x: x["uses"], reverse=True)
    total_saved = round(sum(s["savedUsd"] for s in out), 2)
    return {"skills": out, "totalSavedUsd": total_saved,
            "totalSavedCop": round(total_saved * cfg["copPerUsd"]), "count": len(out)}


# ----------------------------------------------------------------------- memory
def classify_mem(base, slug):
    if base in ("CLAUDE.md",) or base == "MEMORY.md":
        return "nucleo"
    s = slug.lower()
    if s.startswith("feedback"):
        return "decision"
    if s.startswith("project"):
        return "workspace"
    if s.startswith("user"):
        return "nucleo"
    return "archivo"


def get_memory(cfg):
    files = list(glob.glob(os.path.join(PROJECTS_DIR, "*", "memory", "*.md")))
    for extra in [os.path.join(HOME, ".claude", "CLAUDE.md"), os.path.join(PROJECT_DIR, "CLAUDE.md")]:
        if os.path.isfile(extra):
            files.append(extra)
    now = time.time()
    raw = []
    namemap = {}
    used_ids = set()
    for fp in files:
        try:
            st = os.stat(fp)
        except Exception:
            continue
        base = os.path.basename(fp)
        slug = os.path.splitext(base)[0]
        nid = slug
        if base in ("CLAUDE.md", "MEMORY.md"):
            parent = os.path.basename(os.path.dirname(os.path.dirname(fp))) if base == "CLAUDE.md" else os.path.basename(os.path.dirname(os.path.dirname(fp)))
            nid = base + ":" + parent
        n = nid
        i = 2
        while n in used_ids:
            n = nid + "#" + str(i)
            i += 1
        nid = n
        used_ids.add(nid)
        try:
            parts = fp.replace("\\", "/").split("/")
            proj = parts[parts.index("projects") + 1] if "projects" in parts else "global"
        except Exception:
            proj = "global"
        age_days = (now - st.st_mtime) / 86400.0
        typ = classify_mem(base, slug)
        obsolete = age_days > 45 and typ != "nucleo"
        node = {"id": nid, "label": slug, "type": typ, "ageDays": round(age_days, 1),
                "size": st.st_size, "obsolete": obsolete, "mtime": st.st_mtime, "project": proj}
        raw.append((node, fp, slug, base))
        namemap.setdefault(slug, nid)
        namemap.setdefault(base, nid)
    edges = []
    nodes = []
    for node, fp, slug, base in raw:
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except Exception:
            txt = ""
        for tgt in LINK_RE.findall(txt):
            t = tgt.strip()
            tid = namemap.get(t) or namemap.get(t + ".md") or namemap.get(t.replace("-", "_"))
            if tid and tid != node["id"]:
                edges.append({"source": node["id"], "target": tid})
        nodes.append(node)
    rs = sorted(raw, key=lambda x: x[0]["mtime"], reverse=True)[:6]
    signals = [{"name": x[3], "rel": relt_epoch(x[0]["mtime"])} for x in rs]
    types = set(n["type"] for n in nodes)
    projs = set(n["project"] for n in nodes)
    obs = sum(1 for n in nodes if n["obsolete"])
    return {"nodes": nodes, "edges": edges, "signals": signals,
            "counts": {"memorias": len(nodes), "tipos": len(types),
                       "proyectos": len(projs), "obsoletas": obs}}


# --------------------------------------------------------------------- activity
def get_activity(scan, cfg, days=28):
    rows = scan["rows"]
    rates = cfg["rates"]
    today = datetime.date.today()
    window = [(today - datetime.timedelta(d)).isoformat() for d in range(days)][::-1]
    win_set = set(window)
    daily = {d: {"msgs": 0, "spend": 0.0, "sess": 0} for d in window}
    bymodel = {}
    byproject = {}
    for r in rows:
        c = row_cost(r, rates)
        if r["date"] in win_set:
            daily[r["date"]]["msgs"] += r["messages"]
            daily[r["date"]]["spend"] += c
            fm = r["family"]
            m = bymodel.setdefault(fm, {"family": fm, "tokens": 0, "spend": 0.0, "msgs": 0})
            m["tokens"] += r["input"] + r["output"] + r["cacheCreate"] + r["cacheRead"]
            m["spend"] += c
            m["msgs"] += r["messages"]
            p = byproject.setdefault(r["project"], {"project": r["project"], "tokens": 0, "spend": 0.0})
            p["tokens"] += r["input"] + r["output"] + r["cacheCreate"] + r["cacheRead"]
            p["spend"] += c
    for s in scan["sessions"]:
        if s["date"] in daily:
            daily[s["date"]]["sess"] += 1
    series = [{"date": d, "msgs": daily[d]["msgs"], "spend": round(daily[d]["spend"], 3),
               "sess": daily[d]["sess"]} for d in window]
    recent = sorted(scan["sessions"], key=lambda s: s["date"], reverse=True)[:15]
    bm = sorted(bymodel.values(), key=lambda x: x["spend"], reverse=True)
    bp = sorted(byproject.values(), key=lambda x: x["spend"], reverse=True)
    for x in bm:
        x["spend"] = round(x["spend"], 2)
        x["color"] = FCOLOR.get(x["family"], "#94a3b8")
    for x in bp:
        x["spend"] = round(x["spend"], 2)
    return {"series": series, "recent": recent, "byModel": bm, "byProject": bp}


def get_runs(scan, cfg, limit=40):
    rates = cfg["rates"]
    out = []
    for sm in scan.get("runs", []):
        rate = rates.get(sm["family"]) or rates.get("Desconocido") or DEFAULT_RATES["Desconocido"]
        cost = cost_of(sm, rate)
        toks = sm["input"] + sm["output"] + sm["cacheCreate"] + sm["cacheRead"]
        dur = ""
        try:
            a = datetime.datetime.fromisoformat(sm["first"].replace("Z", "+00:00"))
            b = datetime.datetime.fromisoformat(sm["last"].replace("Z", "+00:00"))
            dur = fmt_dur(max(0.0, (b - a).total_seconds()))
        except Exception:
            pass
        out.append({"session": (sm["session"] or "")[:8], "project": sm["project"],
                    "date": sm.get("lastDate", ""), "family": sm["family"],
                    "messages": sm["messages"], "tokens": toks,
                    "cost": round(cost, 2), "costCop": round(cost * cfg["copPerUsd"]),
                    "dur": dur, "rel": relt_iso(sm["last"]), "_last": sm["last"]})
    out.sort(key=lambda x: x["_last"], reverse=True)
    for x in out:
        x.pop("_last", None)
    total = sum(x["cost"] for x in out)
    return {"runs": out[:limit], "count": len(out), "totalCost": round(total, 2),
            "totalCop": round(total * cfg["copPerUsd"])}


# ------------------------------------------------------------------------ stack
def get_stack():
    src = []
    src.append({"name": "Claude Projects", "live": os.path.isdir(PROJECTS_DIR), "kind": "datos"})
    src.append({"name": "Grafo (graphify)", "live": os.path.isfile(GRAPH_JSON), "kind": "grafo"})
    src.append({"name": "Ollama / Hermes", "live": port_open("127.0.0.1", 11434), "kind": "IA local"})
    src.append({"name": "CERTIFICATON :3000", "live": port_open("127.0.0.1", 3000), "kind": "app"})
    src.append({"name": "Postgres :5432", "live": port_open("127.0.0.1", 5432), "kind": "db"})
    src.append({"name": "Memoria (.md)", "live": bool(glob.glob(os.path.join(PROJECTS_DIR, "*", "memory", "*.md"))), "kind": "memoria"})
    live = sum(1 for s in src if s["live"])
    return {"sources": src, "live": live, "total": len(src)}


_sched_cache = {"t": 0.0, "data": None}


def get_scheduled():
    if _sched_cache["data"] is not None and (time.time() - _sched_cache["t"]) < 60:
        return _sched_cache["data"]
    tasks = []
    try:
        p = subprocess.run(["schtasks", "/query", "/fo", "csv", "/nh"],
                           capture_output=True, text=True, timeout=10,
                           shell=False, encoding="utf-8", errors="ignore")
        seen = set()
        for line in (p.stdout or "").splitlines():
            line = line.strip()
            if not line or '","' not in line:
                continue
            parts = [c.strip().strip('"') for c in line.split('","')]
            name = parts[0].strip().strip('"')
            nxt = parts[1] if len(parts) > 1 else ""
            status = parts[2] if len(parts) > 2 else ""
            if not name or name == "TaskName":
                continue
            low = name.lower()
            if low.startswith("\\microsoft\\") or "\\windows\\" in low:
                continue
            short = name.rsplit("\\", 1)[-1]
            if not short or short in seen:
                continue
            seen.add(short)
            tasks.append({"name": short, "next": nxt, "status": status})
            if len(tasks) >= 16:
                break
    except Exception:
        pass
    res = {"tasks": tasks, "count": len(tasks)}
    _sched_cache["data"] = res
    _sched_cache["t"] = time.time()
    return res


# --------------------------------------------------------------------- IA bridge
def ollama_models(cfg):
    try:
        url = cfg.get("ollamaUrl", "http://localhost:11434").rstrip("/") + "/api/tags"
        resp = urllib.request.urlopen(url, timeout=3)
        data = json.loads(resp.read().decode("utf-8", "ignore"))
        return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def run_hermes(cfg, prompt):
    models = ollama_models(cfg)
    model = cfg.get("ollamaModel") or (models[0] if models else "")
    if not model:
        return {"ok": False, "text": "No detecte ningun modelo en Ollama (localhost:11434). Instala uno, p.ej.:  ollama pull hermes3"}
    body = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8")
    try:
        req = urllib.request.Request(cfg.get("ollamaUrl", "http://localhost:11434").rstrip("/") + "/api/generate",
                                     data=body, headers={"Content-Type": "application/json"})
        resp = urllib.request.urlopen(req, timeout=150)
        data = json.loads(resp.read().decode("utf-8", "ignore"))
        return {"ok": True, "text": (data.get("response", "") or "").strip() or "(sin respuesta)", "model": model, "backend": "Hermes (Ollama local)"}
    except Exception as e:
        return {"ok": False, "text": "Error hablando con Ollama/Hermes: " + str(e)}


def run_claude(cfg, prompt):
    key = (cfg.get("claudeApiKey") or "").strip()
    if not key:
        return {"ok": False, "text": "Falta tu API key de Claude (ponla en Config), o usa Hermes (local, gratis). Nota: la red con inspeccion TLS puede bloquear la API."}
    body = json.dumps({"model": "claude-fable-5", "max_tokens": 700,
                       "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    try:
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body,
                                     headers={"content-type": "application/json", "x-api-key": key,
                                              "anthropic-version": "2023-06-01"})
        resp = urllib.request.urlopen(req, timeout=60)
        data = json.loads(resp.read().decode("utf-8", "ignore"))
        txt = "".join(b.get("text", "") for b in data.get("content", []) if isinstance(b, dict))
        return {"ok": True, "text": txt.strip() or "(sin respuesta)", "backend": "Claude API"}
    except Exception as e:
        return {"ok": False, "text": "Error con la API de Claude: " + str(e)}


def build_analysis_prompt(scan, cfg):
    ov = get_overview(scan, cfg)
    sk = get_skills(scan, cfg)
    top = ", ".join("%s(%dx)" % (s["name"], s["uses"]) for s in sk["skills"][:6]) or "ninguna"
    return (
        "Eres un analista de productividad con IA. En espanol, breve y accionable (max 8 lineas, con vinetas). "
        "Estos son mis datos de uso de asistentes de IA en los ultimos %d dias:\n"
        "- Gasto estimado: $%.2f USD\n- Dias activos: %d (racha %d)\n- Turnos: %d (ult. 7d: %d)\n"
        "- Proyectos: %d | Sesiones: %d\n- Skills mas usadas: %s\n"
        "- Suscripciones que pago al mes: $%.0f USD\n\n"
        "Dame: 1) un diagnostico corto, 2) 3 consejos concretos para ahorrar tokens sin perder calidad "
        "(menciona usar el grafo de codigo y compactar/limpiar contexto al cambiar de tarea), "
        "3) que skill deberia crear o usar mas." % (
            ov["days"], ov["spendWin"], ov["diasActivos"], ov["streak"], ov["turns"],
            ov["turns7d"], ov["proyectos"], ov["sesiones"], top, ov["subsTotal"]))


_conn_cache = {"t": 0.0, "data": None}
CLAUDE_JSON = os.path.expanduser("~/.claude.json")

# dependencia (substring) -> (etiqueta, icono)
CONN_DETECT = [
    (("firebase",), "Firebase", "\U0001F525"),
    (("@prisma", "/prisma", "typeorm", "sequelize", "/pg", "postgres"), "Postgres/Prisma", "\U0001F418"),
    (("better-sqlite3", "sqlite3"), "SQLite", "\U0001F5C3"),
    (("ioredis", "/redis"), "Redis", "\U0001F7E5"),
    (("bullmq", "bull-board"), "Colas (BullMQ)", "\U0001F4E5"),
    (("nodemailer",), "Email/Gmail", "✉️"),
    (("baileys", "open-wa", "whatsapp-web", "venom-bot", "wppconnect"), "WhatsApp", "\U0001F4AC"),
    (("groq",), "Groq", "⚡"),
    (("openai",), "OpenAI", "\U0001F916"),
    (("@anthropic", "anthropic"), "Anthropic/Claude", "\U0001F451"),
    (("genkit", "google-genai", "generative-ai"), "Gemini/Genkit", "✨"),
    (("ollama",), "Ollama", "\U0001F999"),
    (("@slack",), "Slack", "\U0001F4AC"),
    (("googleapis", "google-auth-library"), "Google APIs", "\U0001F4C7"),
    (("discord",), "Discord", "\U0001F47E"),
    (("telegraf", "telegram"), "Telegram", "✈️"),
    (("twilio",), "Twilio", "\U0001F4DE"),
    (("stripe",), "Stripe", "\U0001F4B3"),
    (("@aws-sdk", "aws-sdk"), "AWS", "☁️"),
    (("dockerode",), "Docker", "\U0001F433"),
    (("@nestjs",), "NestJS", "\U0001F408"),
    (("/next",), "Next.js", "▲"),
    (("playwright", "puppeteer"), "Browser (automation)", "\U0001F3AD"),
    (("@notionhq", "/notion"), "Notion", "\U0001F4D3"),
    (("airtable",), "Airtable", "\U0001F4CA"),
    (("resend",), "Resend", "\U0001F4E8"),
    (("ccxt", "binance", "alpaca-"), "Exchange/Trading", "\U0001F4C8"),
    (("fastapi", "flask", "uvicorn"), "API (Python)", "\U0001F40D"),
]


def _detect_deps(path):
    names = set()
    pjs = [os.path.join(path, "package.json")] + glob.glob(os.path.join(path, "*", "package.json"))
    pjs = [p for p in pjs if "node_modules" not in p]
    for pj in pjs[:14]:
        try:
            j = json.load(open(pj, encoding="utf-8"))
            names |= set((j.get("dependencies") or {}).keys())
            names |= set((j.get("devDependencies") or {}).keys())
        except Exception:
            pass
    req = os.path.join(path, "requirements.txt")
    if os.path.isfile(req):
        try:
            for ln in open(req, encoding="utf-8", errors="ignore"):
                nm = ln.strip().split("==")[0].split(">=")[0].split("[")[0].strip().lower()
                if nm and not nm.startswith("#"):
                    names.add(nm)
        except Exception:
            pass
    return set("/" + n.lower() for n in names)


def get_connections():
    if _conn_cache["data"] is not None and (time.time() - _conn_cache["t"]) < 120:
        return _conn_cache["data"]
    cj = {}
    try:
        cj = json.load(open(CLAUDE_JSON, encoding="utf-8"))
    except Exception:
        pass
    projs = cj.get("projects") or {}
    out, seen = [], set()
    for path in projs.keys():
        if not isinstance(path, str) or not os.path.isdir(path):
            continue
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        name = os.path.basename(path.rstrip("/\\")) or path
        deps = _detect_deps(path)
        items, added = [], set()
        for keys, label, icon in CONN_DETECT:
            if label in added:
                continue
            if any(any(k in d for d in deps) for k in keys):
                items.append({"label": label, "icon": icon})
                added.add(label)
        if os.path.isfile(os.path.join(path, "prisma", "schema.prisma")) and "Postgres/Prisma" not in added:
            items.append({"label": "Postgres/Prisma", "icon": "\U0001F418"})
            added.add("Postgres/Prisma")
        if os.path.isfile(os.path.join(path, "firebase.json")) and "Firebase" not in added:
            items.append({"label": "Firebase", "icon": "\U0001F525"})
            added.add("Firebase")
        pc = projs.get(path) or {}
        mcp = list((pc.get("mcpServers") or {}).keys()) if isinstance(pc, dict) else []
        for m in mcp:
            items.append({"label": m + " (MCP)", "icon": "\U0001F50C"})
        env = os.path.isfile(os.path.join(path, ".env"))
        out.append({"name": name, "env": env, "mcpCount": len(mcp),
                    "items": items[:18], "count": len(items)})
    out.sort(key=lambda x: x["count"], reverse=True)
    res = {"projects": out, "count": len(out)}
    _conn_cache["data"] = res
    _conn_cache["t"] = time.time()
    return res


DREAM_PATH = os.path.join(SCRIPT_DIR, "dream.json")


def _dream_day():
    now = datetime.datetime.now()
    d = now.date() if now.hour >= 7 else (now.date() - datetime.timedelta(1))
    return d.isoformat()


def _dream_next():
    now = datetime.datetime.now()
    nxt = now.replace(hour=7, minute=0, second=0, microsecond=0)
    if now.hour >= 7:
        nxt += datetime.timedelta(1)
    return nxt.strftime("%Y-%m-%d 07:00")


def _build_dream_items(ov, sk, mem, runs, daystr):
    counts = mem.get("counts") or {}
    pool = []
    sc = ov.get("score", 0)
    if sc < 100:
        pool.append(("Sube tu score a 100", "Vas en %d/100. Manten la racha y actualiza grafos para sumar." % sc, "\U0001F3AF"))
    pool.append(("Cuida tu racha (%d dias)" % ov.get("streak", 0), "Entra hoy aunque sea una consulta corta y no la rompas.", "\U0001F525"))
    if counts.get("obsoletas", 0):
        pool.append(("Limpia %d memorias obsoletas" % counts["obsoletas"], "Corre /consolidate-memory para fusionar y podar lo viejo.", "\U0001F9F9"))
    if sk.get("count", 0) < 4:
        pool.append(("Usa mas skills/comandos", "Detecte %d skills. /compact y /clear ahorran contexto y tokens." % sk.get("count", 0), "✨"))
    rr = runs.get("runs") or []
    if rr:
        pool.append(("Tu sesion mas cara: $%.0f" % (rr[0].get("cost", 0) or 0), "Para tareas simples usa Sonnet/Haiku en vez de Opus y baja el costo.", "\U0001F4B8"))
    pool.append(("Reconstruye el grafo cada noche", "Programa 'graphify update .' en Tareas programadas para mantenerlo fresco.", "\U0001F578️"))
    pool.append(("Documenta una decision de hoy", "Guarda en memory/ lo que decidiste hoy; tu yo-futuro lo agradecera.", "\U0001F4DD"))
    pool.append(("Equivalente-API vs lo que pagas", "Si tu uso-equivalente supera la suscripcion, te esta rindiendo.", "\U0001F4CA"))
    pool.append(("Aisla analisis pesados en Hermes", "Usa el toggle de IA y deja a Hermes (local) el trabajo de datos.", "\U0001F999"))
    pool.append(("Revisa Conexiones por proyecto", "Mira que tienes enchufado y enchufa lo que falte (MCPs, DB).", "\U0001F50C"))
    pool.append(("Haz un /code-review de tu rama", "Antes de cerrar el dia, una revision rapida atrapa bugs baratos.", "\U0001F50E"))
    pool.append(("Respalda tu base y memorias", "Un backup hoy te evita un mal dia manana.", "\U0001F4BE"))
    seed = sum(ord(c) for c in daystr)
    off = seed % max(1, len(pool))
    ordered = pool[off:] + pool[:off]
    items, seent = [], set()
    for t, dt, ic in ordered:
        if t in seent:
            continue
        seent.add(t)
        items.append({"title": t, "detail": dt, "icon": ic})
        if len(items) >= 6:
            break
    return items


def get_dream(cfg, ov, sk, mem, runs):
    day = _dream_day()
    try:
        data = json.load(open(DREAM_PATH, encoding="utf-8"))
    except Exception:
        data = None
    if isinstance(data, dict) and data.get("day") == day and data.get("items"):
        return data
    data = {"day": day, "generatedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "nextAt": _dream_next(), "items": _build_dream_items(ov, sk, mem, runs, day), "source": "auto"}
    try:
        with open(DREAM_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return data


def build_dash(cfg):
    scan = get_scan()
    ov = get_overview(scan, cfg)
    sk = get_skills(scan, cfg)
    mem = get_memory(cfg)
    runs = get_runs(scan, cfg)
    return {
        "overview": ov,
        "skills": sk,
        "memory": mem,
        "activity": get_activity(scan, cfg),
        "runs": runs,
        "stack": get_stack(),
        "scheduled": get_scheduled(),
        "connections": get_connections(),
        "dream": get_dream(cfg, ov, sk, mem, runs),
        "config": public_config(cfg),
        "ollamaModels": ollama_models(cfg),
        "today": datetime.date.today().isoformat(),
        "projectsDir": PROJECTS_DIR,
        "graphAvailable": os.path.isfile(GRAPH_JSON),
        "error": scan.get("error"),
    }


# ----------------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _auth_ok(self):
        if not APIKEY:
            return True, False
        q = parse_qs(urlparse(self.path).query)
        if q.get("key", [""])[0] == APIKEY:
            return True, True
        ck = self.headers.get("Cookie", "")
        for part in ck.split(";"):
            if part.strip().startswith("tkey="):
                if part.strip()[5:] == APIKEY:
                    return True, False
        return False, False

    def _send(self, code, body, ctype, set_cookie=False):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if set_cookie and APIKEY:
            self.send_header("Set-Cookie", "tkey=%s; Path=/; SameSite=Lax" % APIKEY)
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _is_local(self):
        try:
            return self.client_address[0] in ("127.0.0.1", "::1", "localhost")
        except Exception:
            return False

    def _read_json(self):
        try:
            ln = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(ln) or b"{}")
        except Exception:
            return {}

    def do_POST(self):
        ok, _ = self._auth_ok()
        if not ok:
            self._send(401, '{"ok":false,"error":"clave"}', "application/json; charset=utf-8")
            return
        path = urlparse(self.path).path
        if path == "/api/config":
            patch = self._read_json()
            cfg = write_config(patch if isinstance(patch, dict) else {})
            _scan_cache["data"] = None
            self._send(200, json.dumps({"ok": True, "config": public_config(cfg)}), "application/json; charset=utf-8")
            return
        if path == "/api/analyze":
            body = self._read_json()
            cfg = read_config()
            backend = body.get("backend") or cfg.get("aiBackend", "hermes")
            prompt = body.get("prompt") or build_analysis_prompt(get_scan(), cfg)
            res = run_hermes(cfg, prompt) if backend == "hermes" else run_claude(cfg, prompt)
            self._send(200, json.dumps(res), "application/json; charset=utf-8")
            return
        if path == "/api/run":
            if not self._is_local():
                self._send(403, '{"ok":false,"error":"Solo se puede ejecutar desde la maquina local."}', "application/json; charset=utf-8")
                return
            body = self._read_json()
            cid = body.get("id")
            args = body.get("args") or []
            spec = RUN_CMDS.get(cid)
            if not spec:
                self._send(400, '{"ok":false,"error":"comando no permitido"}', "application/json; charset=utf-8")
                return
            argv = list(spec["argv"])
            for a in args[:spec["args"]]:
                a = str(a).replace("\r", " ").replace("\n", " ").strip()
                if a:
                    argv.append(a)
            try:
                p = subprocess.run(argv, cwd=PROJECT_DIR, capture_output=True, text=True, timeout=240,
                                   shell=False, encoding="utf-8", errors="ignore")
                out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
                self._send(200, json.dumps({"ok": p.returncode == 0, "cmd": " ".join(argv), "output": out[:20000]}),
                           "application/json; charset=utf-8")
            except Exception as e:
                self._send(200, json.dumps({"ok": False, "cmd": " ".join(argv), "output": "ERROR: " + str(e)}),
                           "application/json; charset=utf-8")
            return
        self._send(404, '{"error":"no encontrado"}', "application/json; charset=utf-8")

    def do_GET(self):
        ok, setck = self._auth_ok()
        if not ok:
            self._send(200, LOGIN_HTML, "text/html; charset=utf-8")
            return
        path = urlparse(self.path).path
        if path.startswith("/api/refresh"):
            _scan_cache["data"] = None
            self._send(200, json.dumps(build_dash(read_config())), "application/json; charset=utf-8")
            return
        if path.startswith("/api/dash"):
            self._send(200, json.dumps(build_dash(read_config())), "application/json; charset=utf-8")
            return
        if path == "/graph.json":
            if os.path.isfile(GRAPH_JSON):
                try:
                    with open(GRAPH_JSON, "rb") as f:
                        self._send(200, f.read(), "application/json; charset=utf-8")
                    return
                except Exception:
                    pass
            self._send(404, '{"error":"graph.json no encontrado"}', "application/json; charset=utf-8")
            return
        self._send(200, HTML, "text/html; charset=utf-8", set_cookie=setck)


LOGIN_HTML = r'''<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>CamiTrack — Acceso</title>
<style>body{margin:0;height:100vh;display:grid;place-items:center;background:radial-gradient(900px 500px at 50% -10%,#2a1d07,#0a0805);
font-family:Segoe UI,system-ui,Arial;color:#f3ead7}.box{background:#15110a;border:1px solid #3a2c12;border-radius:18px;padding:32px;width:330px;text-align:center;box-shadow:0 24px 70px -20px #000}
h1{margin:0 0 4px;font-size:21px;color:#f5b942}p{color:#b9a981;font-size:13px;margin:0 0 18px}
input{width:100%;padding:12px;border-radius:11px;border:1px solid #3a2c12;background:#0d0a05;color:#fff;font-size:16px;text-align:center;letter-spacing:3px}
button{width:100%;margin-top:12px;padding:12px;border:none;border-radius:11px;background:linear-gradient(90deg,#b9831a,#f5b942);color:#1a1304;font-weight:800;font-size:15px;cursor:pointer}</style></head>
<body><div class="box"><h1>&#128081; CamiTrack</h1><p>Ingresa la contrasena para entrar a tu imperio</p>
<input id="k" type="password" placeholder="Contrasena" autofocus onkeydown="if(event.key==='Enter')go()">
<button onclick="go()">Entrar</button></div>
<script>function go(){var v=document.getElementById('k').value;location.href='/?key='+encodeURIComponent(v);}</script>
</body></html>'''


HTML = r'''<!doctype html><html lang="es"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>CamiTrack — Motor</title>
<style>
:root{--bg:#0a0805;--bg2:#0f0c07;--panel:#15110a;--panel2:#191309;--line:#33280f;--txt:#f3ead7;--mut:#a99873;
 --gold:#f5b942;--gold2:#b9831a;--amber:#e0a32e;--green:#3ec28a;--red:#ef6b5b;--blue:#5bb0e6;--purple:#a78bfa;--pink:#f472b6;}
*{box-sizing:border-box}
body{margin:0;color:var(--txt);font-family:Segoe UI,system-ui,Arial,sans-serif;font-size:14px;background:
 radial-gradient(1100px 600px at 90% -10%,#2a1c07,transparent),radial-gradient(800px 500px at -5% 0,#241a08,transparent),var(--bg)}
a{color:var(--gold)}
.app{display:flex;min-height:100vh}
/* sidebar */
.side{width:215px;flex-shrink:0;background:linear-gradient(180deg,#120e07,#0c0905);border-right:1px solid var(--line);
 padding:16px 12px;display:flex;flex-direction:column;gap:6px;position:sticky;top:0;height:100vh;overflow:auto}
.brand{display:flex;align-items:center;gap:9px;padding:6px 8px 12px}
.brand .c{font-size:22px}.brand b{font-size:16px;color:var(--gold)}.brand small{display:block;color:var(--mut);font-size:10px;letter-spacing:.18em}
.sec{color:var(--mut);font-size:10px;letter-spacing:.16em;margin:12px 8px 4px}
.nav{display:flex;align-items:center;gap:10px;padding:9px 11px;border-radius:10px;cursor:pointer;color:#cdbf9d;font-weight:600;font-size:13px}
.nav:hover{background:#1c1509}.nav.on{background:linear-gradient(90deg,rgba(245,185,66,.18),transparent);color:var(--gold);box-shadow:inset 2px 0 0 var(--gold)}
.nav .i{width:16px;text-align:center}
.asist{margin-top:6px}
.acard{display:flex;align-items:center;justify-content:center;height:46px;border-radius:10px;border:1px solid var(--line);
 margin:6px 0;font-weight:900;letter-spacing:.06em;font-size:14px;background:#0d0a05}
.acard.her{color:#f5b942;text-shadow:0 0 18px rgba(245,185,66,.5)}
.acard.claw{color:#fff;background:linear-gradient(90deg,#3a0d0d,#7a1414)}
.seg{display:flex;background:#0d0a05;border:1px solid var(--line);border-radius:10px;padding:3px;margin-top:6px}
.seg button{flex:1;border:none;background:transparent;color:var(--mut);padding:7px;border-radius:8px;cursor:pointer;font-weight:700;font-size:12px}
.seg button.on{background:linear-gradient(90deg,var(--gold2),var(--gold));color:#1a1304}
.foot{margin-top:auto;padding:10px 8px;color:var(--mut);font-size:12px;border-top:1px solid var(--line)}
.foot b{color:var(--gold)}
/* main */
.main{flex:1;min-width:0;padding:20px 26px}
.top{display:flex;align-items:center;gap:12px;margin-bottom:18px}
.top h2{margin:0;font-size:18px}.top .mut{color:var(--mut);font-size:12px}
.btn{background:#17110a;border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:8px 13px;cursor:pointer;font-weight:600}
.btn:hover{border-color:#5a481f}.btn.gold{background:linear-gradient(90deg,var(--gold2),var(--gold));color:#1a1304;border:none;font-weight:800}
.view{display:none}.view.on{display:block;animation:fade .25s}
@keyframes fade{from{opacity:0;transform:translateY(4px)}to{opacity:1}}
.grid{display:grid;gap:14px}
.g4{grid-template-columns:repeat(4,1fr)}.g3{grid-template-columns:repeat(3,1fr)}.g2{grid-template-columns:1fr 1fr}
@media(max-width:1050px){.g4{grid-template-columns:1fr 1fr}.g3{grid-template-columns:1fr}.g2{grid-template-columns:1fr}}
.card{background:linear-gradient(180deg,rgba(245,185,66,.04),transparent),var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px;position:relative}
.card .lab{color:var(--mut);font-size:11px;letter-spacing:.08em;text-transform:uppercase}
.card .big{font-size:32px;font-weight:900;margin-top:6px;line-height:1}
.card .sub{color:var(--mut);font-size:12px;margin-top:6px}
.hero{display:flex;align-items:center;gap:22px;background:linear-gradient(120deg,rgba(245,185,66,.07),transparent),var(--panel);
 border:1px solid var(--line);border-radius:18px;padding:18px 22px;margin-bottom:14px}
.hero .greet{font-size:20px;font-weight:800}.hero .gm{color:var(--mut);font-size:13px;margin-top:2px}
.ring{--p:0;width:84px;height:84px;border-radius:50%;flex-shrink:0;display:grid;place-items:center;
 background:conic-gradient(var(--gold) calc(var(--p)*1%),#241a09 0);}
.ring i{width:66px;height:66px;border-radius:50%;background:var(--panel);display:grid;place-items:center;font-style:normal;font-weight:900;font-size:22px;color:var(--gold)}
.spark{width:100%;height:46px;margin-top:8px}
.pill{display:inline-block;font-size:11px;font-weight:700;border-radius:999px;padding:2px 9px}
.pill.up{background:rgba(62,194,138,.16);color:var(--green)}.pill.dn{background:rgba(239,107,91,.16);color:var(--red)}
.subtabs{display:flex;gap:8px;margin:4px 0 12px}
.subtab{padding:7px 13px;border:1px solid var(--line);border-radius:9px;color:var(--mut);cursor:pointer;font-weight:600;font-size:12px}
.subtab.on{background:#1c1509;color:var(--gold);border-color:#5a481f}
.subrow{display:flex;align-items:center;gap:10px;background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:11px 13px;margin-bottom:8px}
.subrow .nm{font-weight:700}.subrow .pr{margin-left:auto;font-weight:800;color:var(--gold)}
/* skills */
.skgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:13px}
.sk{background:linear-gradient(180deg,rgba(62,194,138,.05),transparent),var(--panel);border:1px solid var(--line);border-radius:15px;padding:14px;position:relative}
.sk .ic{width:38px;height:38px;border-radius:10px;background:#0e1a13;border:1px solid #1f3a2b;display:grid;place-items:center;font-size:18px}
.sk .dot{position:absolute;top:14px;right:14px;width:9px;height:9px;border-radius:50%;background:var(--green);box-shadow:0 0 10px var(--green)}
.sk .nm{font-weight:800;margin-top:10px}.sk .lu{color:var(--mut);font-size:11px;margin-top:2px}
.sk .mny{font-size:24px;font-weight:900;color:var(--green);margin-top:10px}.sk .ms{color:var(--mut);font-size:11px}
.sk .ft{display:flex;justify-content:space-between;border-top:1px solid var(--line);margin-top:11px;padding-top:9px;font-size:12px;color:var(--mut)}
.sk .ft b{color:var(--txt)}
/* memory graph */
#memwrap{position:relative;height:460px;border-radius:16px;overflow:hidden;border:1px solid var(--line);background:radial-gradient(700px 400px at 50% 30%,#1a1206,#08060300)}
#memcv{width:100%;height:100%;display:block;cursor:grab}#memcv:active{cursor:grabbing}
.leg{position:absolute;top:12px;left:12px;background:rgba(13,10,5,.72);border:1px solid var(--line);border-radius:11px;padding:9px 11px;font-size:12px;backdrop-filter:blur(6px)}
.leg div{margin:3px 0;color:#cdbf9d}.dotc{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.sig{position:absolute;top:12px;right:12px;width:230px;background:rgba(13,10,5,.72);border:1px solid var(--line);border-radius:11px;padding:9px 11px;font-size:12px;backdrop-filter:blur(6px)}
.sig .k{color:var(--mut);font-size:10px;letter-spacing:.1em;text-transform:uppercase;margin-bottom:4px}
.sig .it{padding:5px 0;border-top:1px solid var(--line)}.sig .it b{color:#e9dcbf;font-weight:600}.sig .it span{color:var(--mut)}
.counts{display:flex;gap:18px;margin-top:12px;color:var(--mut);font-size:13px}.counts b{color:var(--gold);font-size:16px}
/* bars */
.brow{display:flex;align-items:center;gap:10px;margin:6px 0;font-size:13px}
.brow .nm{width:120px;flex-shrink:0;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.btr{flex:1;height:16px;background:#0d0a05;border-radius:8px;overflow:hidden}.bseg{height:100%;background:linear-gradient(90deg,var(--gold2),var(--gold))}
.bval{width:120px;text-align:right;color:var(--mut);font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line)}
th{color:var(--mut);font-size:11px;text-transform:uppercase}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.field{margin:10px 0}.field label{display:block;color:var(--mut);font-size:11px;text-transform:uppercase;margin-bottom:5px}
input,select{background:#0d0a05;color:var(--txt);border:1px solid var(--line);border-radius:9px;padding:9px 11px;font-size:13px}
.inp{width:140px}.aiout{background:#0d0a05;border:1px solid var(--line);border-left:3px solid var(--gold);border-radius:11px;padding:13px;margin-top:12px;white-space:pre-wrap;line-height:1.55;min-height:30px}
.note{background:#0d0a05;border:1px solid var(--line);border-left:3px solid var(--blue);border-radius:11px;padding:12px;font-size:13px;line-height:1.5;color:#cdbf9d}
.conngrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(175px,1fr));gap:10px;margin-top:12px}
.conn{display:flex;align-items:center;gap:9px;background:rgba(255,255,255,.03);border:1px solid var(--line);border-radius:11px;padding:9px 12px;font-size:13px}
.conn .ci{font-size:17px;line-height:1}
.conn::before{content:'';width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 7px var(--green);flex:0 0 auto}
.muted{color:var(--mut)}
#gwrap{position:relative;height:520px;border-radius:16px;overflow:hidden;border:1px solid var(--line);background:radial-gradient(800px 460px at 75% 0,#1c1407,transparent),#0a0703}
#gcv{width:100%;height:100%;display:block;cursor:grab}#gcv:active{cursor:grabbing}
.gui{position:absolute;z-index:3}
#gtop{top:12px;left:12px;right:12px;display:flex;gap:8px;flex-wrap:wrap}
.gcard{background:rgba(13,10,5,.82);border:1px solid var(--line);border-radius:11px;padding:7px 11px;backdrop-filter:blur(8px)}
#gside{top:58px;right:12px;width:270px;max-height:78%;overflow:auto;display:none;font-size:13px}
#gside .k{color:var(--mut);font-size:11px;text-transform:uppercase;margin-top:6px}
#gside .nb{padding:3px 0;border-top:1px solid var(--line);cursor:pointer}#gside .nb:hover{color:var(--gold)}
.cmd{display:grid;grid-template-columns:1fr auto;gap:8px;align-items:center;background:#0d0a05;border:1px solid var(--line);border-radius:11px;padding:9px 11px;margin:7px 0}
.cmd code{color:var(--gold);font-family:Consolas,monospace;font-size:13px;word-break:break-all}
.cmd .d{color:var(--mut);font-size:12px;margin-top:2px}
.cmd button{background:linear-gradient(90deg,var(--gold2),var(--gold));border:none;color:#1a1304;border-radius:8px;padding:7px 12px;cursor:pointer;font-weight:700}
.grp-title{font-weight:800;margin:16px 0 4px;color:#e9dcbf}
.badge{display:inline-block;background:#1f3a2b;color:var(--green);font-weight:800;border-radius:6px;padding:2px 8px;font-size:11px}
#gwrap{height:600px;box-shadow:inset 0 0 120px rgba(0,0,0,.55)}
.gbtn{cursor:pointer;color:#fff;font-weight:800;min-width:30px;text-align:center;user-select:none;font-size:15px}
.gbtn:hover{color:var(--gold)}
#gstats{top:56px;left:12px;font-size:11px;color:var(--mut);display:none;padding:5px 10px}
#gleg{bottom:12px;left:12px;display:flex;gap:9px;flex-wrap:wrap;max-width:72%;font-size:11px;padding:7px 10px}
#gleg .lc{display:flex;align-items:center;gap:5px;color:#cdbf9d;cursor:pointer}
#gleg .lc:hover{color:var(--gold)}
#gleg .lc i{width:9px;height:9px;border-radius:50%;display:inline-block}
#gtip{position:fixed;z-index:9;pointer-events:none;display:none;background:rgba(9,6,2,.94);border:1px solid var(--line);color:#f3ead7;padding:5px 10px;border-radius:8px;font-size:12px;max-width:300px;box-shadow:0 8px 24px -8px #000}
</style></head>
<body><div class="app">
 <aside class="side">
   <div class="brand"><span class="c">&#128081;</span><div><b>CamiTrack</b><small>/ IMPERIO</small></div></div>
   <div class="sec">// OPERACION</div>
   <div class="nav on" data-v="inicio"><span class="i">&#127968;</span> Inicio</div>
   <div class="nav" data-v="skills"><span class="i">&#10024;</span> Skills</div>
   <div class="nav" data-v="memoria"><span class="i">&#129504;</span> Memoria</div>
   <div class="nav" data-v="actividad"><span class="i">&#128202;</span> Actividad</div>
   <div class="nav" data-v="runs"><span class="i">&#9889;</span> Sesiones</div>
   <div class="nav" data-v="sueno"><span class="i">&#127769;</span> Sueño</div>
   <div class="nav" data-v="conexiones"><span class="i">&#128268;</span> Conexiones</div>
   <div class="nav" data-v="graphify"><span class="i">&#128376;</span> Grafo del codigo</div>
   <div class="nav" data-v="config"><span class="i">&#9881;</span> Config</div>
   <div class="sec">// ASISTENTES</div>
   <div class="acard her">HERMES</div>
   <div class="acard claw">OpenClaw</div>
   <div class="sec">// IA PARA ANALISIS</div>
   <div class="seg" id="aiseg"><button data-ai="claude">Claude</button><button data-ai="hermes" class="on">Hermes</button></div>
   <div class="muted" style="font-size:10px;margin-top:5px;padding:0 4px">Quien hace los analisis inteligentes. Hermes = local (gratis).</div>
   <div class="foot">&#128293; <b id="streakFoot">0</b> dia(s) activo(s)<br><span id="liveFoot"></span></div>
 </aside>

 <main class="main">
   <div class="top">
     <h2 id="vtitle">Inicio</h2>
     <span class="mut" id="vmeta"></span>
     <div style="flex:1"></div>
     <button class="btn" id="reload">&#8635; Recargar</button>
   </div>

   <!-- INICIO -->
   <section class="view on" id="v-inicio">
     <div class="hero">
       <div class="ring" id="scoreRing"><i id="scoreVal">0</i></div>
       <div style="flex:1">
         <div class="greet" id="greet">Tu imperio, de un vistazo.</div>
         <div class="gm" id="herometa"></div>
       </div>
       <div style="text-align:center"><div class="lab">DIAS SEGUIDOS</div><div class="big" id="streakBig" style="color:var(--gold)">0</div><div class="sub">racha activa</div></div>
     </div>
     <div class="grid g4">
       <div class="card"><div class="lab">&#9889; Consumo IA · equiv. API</div><div class="big" id="spend">$0</div><div class="sub" id="spendSub">ultimos 28 dias</div><svg class="spark" id="sparkSvg" viewBox="0 0 300 46" preserveAspectRatio="none"></svg></div>
       <div class="card"><div class="lab">&#128176; Tiempo ahorrado</div><div class="big" id="saved" style="color:var(--green)">$0</div><div class="sub" id="savedSub">por tus skills</div></div>
       <div class="card"><div class="lab">&#128202; Actividad</div><div class="big" id="turns">0</div><div class="sub" id="turnsSub"></div></div>
       <div class="card"><div class="lab">&#128230; Proyectos / Sesiones</div><div class="big" id="ps">0</div><div class="sub" id="psSub"></div></div>
     </div>
     <div class="card" style="margin-top:14px">
       <div class="subtabs"><div class="subtab on" data-st="subs">Suscripciones</div><div class="subtab" data-st="equiv">Tokens · equiv. API</div></div>
       <div id="st-subs"></div>
       <div id="st-equiv" style="display:none"></div>
     </div>
     <div class="card" style="margin-top:14px">
       <div style="display:flex;align-items:center;gap:10px"><div class="lab" style="font-size:13px">&#10024; Analisis IA</div><div style="flex:1"></div>
         <span class="muted" style="font-size:12px" id="aiwho"></span>
         <button class="btn gold" id="analyzeBtn">Analizar mi actividad</button></div>
       <div class="aiout" id="aiout">Pulsa "Analizar" y la IA que elegiste (barra lateral) te dara un diagnostico y consejos para ahorrar. No gasta nada si usas Hermes.</div>
     </div>
     <div class="card" style="margin-top:14px">
       <div style="display:flex;align-items:center"><div class="lab" style="font-size:13px">&#128197; Tareas programadas</div><div style="flex:1"></div><span class="muted" style="font-size:12px" id="schMeta"></span></div>
       <div class="muted" style="font-size:12px;margin-top:4px">Leidas del Programador de tareas de Windows (tus automatizaciones).</div>
       <div id="schList" style="margin-top:10px"></div>
     </div>
   </section>

   <!-- SKILLS -->
   <section class="view" id="v-skills">
     <div class="note" style="margin-bottom:14px">Skills = comandos reutilizables que usas en Claude Code. Cuento cuantas veces los usaste (real, de tus logs) y estimo el tiempo/dinero que te ahorran segun tu tarifa por hora (editable en Config). <b id="skillsTotal"></b></div>
     <div class="skgrid" id="skgrid"></div>
   </section>

   <!-- MEMORIA -->
   <section class="view" id="v-memoria">
     <div class="note" style="margin-bottom:14px">Mapa de tu memoria de IA — archivos <code>CLAUDE.md</code>, <code>MEMORY.md</code> y <code>memory/*.md</code>. Los nodos brillantes son recientes; los <span style="color:var(--gold)">dorados</span> estan obsoletos. Las lineas son <code>[[enlaces]]</code> entre memorias.</div>
     <div id="memwrap">
       <canvas id="memcv"></canvas>
       <div class="leg" id="memleg"></div>
       <div class="sig"><div class="k">Ultimas senales</div><div id="memsig"></div></div>
     </div>
     <div class="counts" id="memcounts"></div>
   </section>

   <!-- ACTIVIDAD -->
   <section class="view" id="v-actividad">
     <div class="grid g2">
       <div class="card"><div class="lab">&#128197; Actividad por dia (turnos)</div><div id="actDays" style="margin-top:10px"></div></div>
       <div class="card"><div class="lab">&#129302; Por modelo</div><div id="actModel" style="margin-top:10px"></div></div>
     </div>
     <div class="grid g2" style="margin-top:14px">
       <div class="card"><div class="lab">&#128230; Por proyecto</div><div id="actProj" style="margin-top:10px"></div></div>
       <div class="card"><div class="lab">&#128340; Sesiones recientes</div><div id="actSess" style="margin-top:10px;max-height:300px;overflow:auto"></div></div>
     </div>
   </section>

   <!-- SESIONES / RUNS -->
   <section class="view" id="v-runs">
     <div class="note" style="margin-bottom:14px">Cada <b>sesion</b> (run) de Claude Code con sus tokens, costo equivalente-API, modelo dominante y duracion. Es la vista estrella del Motor Agentico / Hermes HUD. <b id="runsTotal"></b></div>
     <div class="card" style="overflow:auto;max-height:64vh">
       <table id="runsTable"><thead><tr><th>Cuando</th><th>Proyecto</th><th>Sesion</th><th>Modelo</th><th>Turnos</th><th>Tokens</th><th>Duracion</th><th style="text-align:right">Costo eq-API</th></tr></thead><tbody id="runsBody"></tbody></table>
     </div>
   </section>

   <!-- SUENO -->
   <section class="view" id="v-sueno">
     <div class="note" style="margin-bottom:14px">&#127769; <b>El Sueño</b> — cada día a las <b>7:00 AM</b> el Motor te deja <b>6 mejoras</b> nuevas para tu imperio. <span id="dreamMeta" class="muted"></span></div>
     <div class="skgrid" id="dreamGrid"></div>
     <div style="margin-top:16px;display:flex;align-items:center;gap:10px">
       <button class="btn gold" id="dreamBtn">&#129504; Soñar ahora con IA</button>
       <span class="muted" id="dreamAiOut" style="font-size:12px"></span>
     </div>
   </section>

   <!-- CONEXIONES -->
   <section class="view" id="v-conexiones">
     <div class="note" style="margin-bottom:14px">&#128268; <b>¿Qué tienes enchufado al stack?</b> — detecto por proyecto lo conectado (dependencias, Prisma/Firebase, .env, MCPs). <span class="muted">Los conectores de claude.ai (Gmail/Drive) no viven en Claude Code; aquí ves el stack técnico real de cada repo.</span></div>
     <div id="connWrap"></div>
   </section>

   <!-- GRAPHIFY -->
   <section class="view" id="v-graphify">
     <div class="card">
       <div class="lab" style="font-size:13px">&#128376;&#65039; Grafo del codigo (Certificaton) — el que ahorra tokens</div>
       <div class="muted" style="font-size:12px;margin:4px 0 10px">Arrastra para mover · rueda para zoom · clic en un nodo para ver vecinos · busca por nombre. El asistente consulta este grafo en vez de leer archivos enteros.</div>
       <div id="gwrap">
         <canvas id="gcv"></canvas>
         <div id="gtop" class="gui">
           <div class="gcard" style="display:flex;align-items:center;gap:6px">&#128269;<input id="gq" placeholder="Buscar nodo / archivo..." style="width:175px;border:none;background:transparent;color:#fff;outline:none"></div>
           <div class="gcard"><select id="gcom" style="border:none;background:transparent;color:#fff;max-width:210px"><option value="">Todas las carpetas</option></select></div>
           <div class="gcard gbtn" id="gzin" title="Acercar">+</div>
           <div class="gcard gbtn" id="gzout" title="Alejar">&#8722;</div>
           <div class="gcard gbtn" id="gfit" title="Reencuadrar">&#10530;</div>
           <div class="gcard gbtn" id="gspin" title="Girar 3D (on/off)">&#8635;</div>
           <div class="gcard"><label style="margin:0;color:#fff;font-size:12px;text-transform:none;cursor:pointer"><input type="checkbox" id="glbl"> etiquetas</label></div>
         </div>
         <div id="gstats" class="gui gcard"></div>
         <div id="gleg" class="gui gcard"></div>
         <div id="gside" class="gui gcard"></div>
         <div id="gtip"></div>
       </div>
     </div>
     <div class="card" style="margin-top:14px">
       <div class="lab" style="font-size:13px">&#9000;&#65039; Botones de ayuda (todos los comandos de graphify)</div>
       <div class="muted" style="font-size:12px;margin:4px 0 6px">Copialos a tu PowerShell (dentro de la carpeta del proyecto). Lo que <b>mas ahorra</b> es query/path/explain. Los <b>&#9654; Ejecutar</b> corren en tu maquina.</div>
       <div id="cmds"></div>
     </div>
   </section>

   <!-- CONFIG -->
   <section class="view" id="v-config">
     <div class="grid g2">
       <div class="card">
         <div class="lab" style="font-size:13px;margin-bottom:8px">&#9881; Ajustes generales</div>
         <div class="field"><label>Tu tarifa por hora (USD) — para el tiempo ahorrado</label><input class="inp" id="cfgRate" type="number"></div>
         <div class="field"><label>COP por USD</label><input class="inp" id="cfgCop" type="number"></div>
         <div class="field"><label>Minutos por uso de skill (por defecto)</label><input class="inp" id="cfgMin" type="number"></div>
         <button class="btn gold" id="saveGen">Guardar</button>
       </div>
       <div class="card">
         <div class="lab" style="font-size:13px;margin-bottom:8px">&#129302; IA para analisis</div>
         <div class="field"><label>Motor</label><select id="cfgAi"><option value="hermes">Hermes (Ollama local · gratis)</option><option value="claude">Claude (API · requiere key)</option></select></div>
         <div class="field"><label>Modelo de Ollama (Hermes)</label><select id="cfgModel"></select></div>
         <div class="field"><label>API key de Claude (opcional, se guarda local)</label><input class="inp" style="width:100%" id="cfgKey" type="password" placeholder="(deja vacio para usar solo Hermes)"></div>
         <button class="btn gold" id="saveAi">Guardar IA</button>
         <div class="note" style="margin-top:10px">El analisis es lo unico que llama a un modelo. Hermes corre en tu PC (cero costo). La API de Claude puede fallar en esta red por la inspeccion TLS.</div>
       </div>
     </div>
     <div class="card" style="margin-top:14px">
       <div class="lab" style="font-size:13px;margin-bottom:8px">&#128179; Suscripciones que pagas</div>
       <div id="subsEdit"></div>
       <button class="btn" id="addSub">+ Agregar</button> <button class="btn gold" id="saveSubs">Guardar suscripciones</button>
     </div>
     <div class="card" style="margin-top:14px">
       <div class="lab" style="font-size:13px;margin-bottom:8px">&#128178; Tarifas por modelo (USD por millon de tokens)</div>
       <div class="muted" style="font-size:12px;margin-bottom:8px">in / out / cache-crea / cache-lee. Editables.</div>
       <div id="ratesEdit"></div>
       <button class="btn gold" id="saveRates" style="margin-top:8px">Guardar tarifas</button>
     </div>
   </section>
 </main>
</div>

<script>
const KEYQ=(new URLSearchParams(location.search)).get('key');
const q=p=>p+(KEYQ?((p.includes('?')?'&':'?')+'key='+encodeURIComponent(KEYQ)):'');
const api=p=>fetch(q(p)).then(r=>r.json());
const apiPost=(p,b)=>fetch(q(p),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})}).then(r=>r.json());
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const usd=n=>'$'+(n||0).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
const cop=n=>'$'+Math.round(n||0).toLocaleString('es-CO');
const intf=n=>Math.round(n||0).toLocaleString('es-CO');
const MEMCOL={nucleo:'#3ec28a',workspace:'#e9dcbf',decision:'#a78bfa',archivo:'#9ca3af'};
let DASH=null, AI='hermes';

function setView(v){$$('.nav').forEach(n=>n.classList.toggle('on',n.dataset.v===v));
 $$('.view').forEach(s=>s.classList.toggle('on',s.id==='v-'+v));
 $('#vtitle').textContent={inicio:'Inicio',skills:'Skills',memoria:'Memoria',actividad:'Actividad',runs:'Sesiones',sueno:'Sueño',conexiones:'Conexiones',graphify:'Grafo del codigo',config:'Config'}[v];
 if(v==='memoria'&&DASH) requestAnimationFrame(()=>drawMem(DASH.memory));
 if(v==='graphify'){setTimeout(()=>{if(!GRAPH.loaded)loadGraph();else{gresize();gfit();GRAPH.alpha=1;GRAPH.run=true;gkick();}},60);}}
$$('.nav').forEach(n=>n.onclick=()=>setView(n.dataset.v));

$('#aiseg').onclick=e=>{const b=e.target.closest('button');if(!b)return;AI=b.dataset.ai;
 $$('#aiseg button').forEach(x=>x.classList.toggle('on',x===b));$('#aiwho').textContent='via '+(AI==='hermes'?'Hermes (local)':'Claude (API)');
 apiPost('/api/config',{aiBackend:AI});};

async function load(refresh){
 const d=await api(refresh?'/api/refresh':'/api/dash'); DASH=d;
 if(d.error){$('#herometa').textContent=d.error;}
 AI=(d.config&&d.config.aiBackend)||'hermes';
 $$('#aiseg button').forEach(x=>x.classList.toggle('on',x.dataset.ai===AI));
 $('#aiwho').textContent='via '+(AI==='hermes'?'Hermes (local)':'Claude (API)');
 renderInicio(d); renderSkills(d); renderActivity(d); renderRuns(d); renderDream(d); renderConn(d); renderConfig(d);
 if($('#v-memoria').classList.contains('on')) drawMem(d.memory);
 $('#vmeta').textContent=(d.projectsDir||'');
 const st=d.stack||{}; $('#liveFoot').innerHTML='Fuentes: <b>'+(st.live||0)+'/'+(st.total||0)+'</b> en vivo';
}

function renderInicio(d){
 const o=d.overview;
 const h=new Date().getHours();const g=h<12?'Buenos dias':h<19?'Buenas tardes':'Buenas noches';
 $('#greet').textContent=g+'. Tu imperio, de un vistazo.';
 $('#herometa').textContent=intf(o.turns)+' turnos · '+o.proyectos+' proyectos · '+o.sesiones+' sesiones (28d)';
 $('#streakBig').textContent=o.streak; $('#streakFoot').textContent=o.streak;
 const ring=$('#scoreRing');ring.style.setProperty('--p',o.score);$('#scoreVal').textContent=o.score;
 $('#spend').textContent=usd(o.spendWin);$('#spendSub').textContent='equiv. API en '+o.days+'d · tu pagas '+usd(o.subsTotal)+'/mes';
 $('#saved').textContent=usd(d.skills.totalSavedUsd);$('#savedSub').textContent=d.skills.count+' skills detectadas';
 $('#turns').textContent=intf(o.turns);$('#turnsSub').textContent=intf(o.turns7d)+' turnos ult. 7d';
 $('#ps').textContent=o.proyectos+' / '+o.sesiones;$('#psSub').textContent=intf(o.tokensWin)+' tokens (28d)';
 drawSpark(o.spark);
 // subs
 const subs=(d.config.subscriptions||[]);
 $('#st-subs').innerHTML=subs.map(s=>'<div class="subrow"><div><div class="nm">'+esc(s.name)+'</div><div class="muted" style="font-size:11px">'+esc(s.provider||'')+'</div></div><div class="pr">'+usd(s.price)+'<span class="muted" style="font-size:11px">/mes</span></div></div>').join('')||'<div class="muted">Sin suscripciones. Agregalas en Config.</div>';
 const eq=Math.max(o.apiEquiv,0);
 $('#st-equiv').innerHTML='<div style="font-size:14px;line-height:1.7">Pagas <b style="color:var(--gold)">'+usd(o.subsTotal)+'</b>/mes en suscripciones.<br>Tu uso de '+o.days+' dias equivale a <b style="color:var(--green)">'+usd(eq)+'</b> en tokens a precio de API.<br><span class="muted">Mientras tu uso-equivalente supere lo que pagas, las suscripciones te rinden.</span></div>';
 const sch=(d.scheduled&&d.scheduled.tasks)||[];
 $('#schMeta').textContent=sch.length?(sch.length+' detectadas'):'ninguna detectada';
 $('#schList').innerHTML=sch.length?sch.map(t=>{const ok=/ready|listo|running|en ejec/i.test(t.status||'');return '<div class="subrow"><span class="dotc" style="background:'+(ok?'var(--green)':'var(--mut)')+'"></span><div><div class="nm">'+esc(t.name)+'</div><div class="muted" style="font-size:11px">'+esc(t.status||'')+'</div></div><div class="pr" style="color:var(--mut);font-weight:600;font-size:12px">'+esc(t.next||'')+'</div></div>';}).join(''):'<div class="muted">No detecte tareas tuyas en el Programador de tareas de Windows. Cuando crees una (p.ej. reconstruir el grafo cada noche), aparecera aqui.</div>';
}
$$('.subtab').forEach(t=>t.onclick=()=>{$$('.subtab').forEach(x=>x.classList.remove('on'));t.classList.add('on');
 $('#st-subs').style.display=t.dataset.st==='subs'?'':'none';$('#st-equiv').style.display=t.dataset.st==='equiv'?'':'none';});

function drawSpark(arr){const w=300,h=46,n=arr.length;const mx=Math.max(...arr,0.0001);
 const pts=arr.map((v,i)=>(n>1?i/(n-1)*w:0).toFixed(1)+','+(h-4-v/mx*(h-8)).toFixed(1)).join(' ');
 $('#sparkSvg').innerHTML='<polyline points="'+pts+'" fill="none" stroke="url(#gg)" stroke-width="2"/>'+
  '<defs><linearGradient id="gg" x1="0" x2="1"><stop offset="0" stop-color="#b9831a"/><stop offset="1" stop-color="#f5b942"/></linearGradient></defs>';}

function renderSkills(d){
 const sk=d.skills; $('#skillsTotal').textContent='Total ahorrado estimado: '+usd(sk.totalSavedUsd)+' ('+cop(sk.totalSavedCop)+' COP).';
 if(!sk.skills.length){$('#skgrid').innerHTML='<div class="muted">Aun no detecto uso de skills/comandos en tus logs. Usa /comandos en Claude Code y apareceran aqui.</div>';return;}
 $('#skgrid').innerHTML=sk.skills.map(s=>'<div class="sk"><div class="dot"></div><div class="ic">'+s.icon+'</div>'+
  '<div class="nm">/'+esc(s.name)+'</div><div class="lu">ultimo uso '+(s.lastRel||'-')+'</div>'+
  '<div class="mny">'+usd(s.savedUsd)+'</div><div class="ms">ahorrado (estimado)</div>'+
  '<div class="ft"><span>USADO <b>'+s.uses+'x</b></span><span><b>'+s.minPerUse+'</b> min/uso</span></div></div>').join('');
}

function bars(el,items,labelKey,valKey,fmt){const mx=Math.max(...items.map(i=>i[valKey]),0.0001);
 el.innerHTML=items.map(i=>'<div class="brow"><div class="nm">'+esc(String(i[labelKey]))+'</div><div class="btr"><div class="bseg" style="width:'+(i[valKey]/mx*100)+'%;'+(i.color?'background:'+i.color:'')+'"></div></div><div class="bval">'+fmt(i[valKey])+'</div></div>').join('')||'<div class="muted">Sin datos</div>';}

function renderActivity(d){
 const a=d.activity;
 const days=a.series.filter(s=>s.msgs>0).slice(-14);
 bars($('#actDays'),days.map(s=>({d:s.date.slice(5),v:s.msgs})),'d','v',intf);
 bars($('#actModel'),a.byModel.map(m=>({n:m.family,v:m.spend,color:m.color})),'n','v',usd);
 bars($('#actProj'),a.byProject.slice(0,8).map(p=>({n:p.project,v:p.spend})),'n','v',usd);
 $('#actSess').innerHTML='<table><thead><tr><th>Fecha</th><th>Proyecto</th></tr></thead><tbody>'+
  a.recent.map(s=>'<tr><td>'+esc(s.date)+'</td><td>'+esc(s.project)+'</td></tr>').join('')+'</tbody></table>';
}

function renderRuns(d){
 const r=d.runs||{runs:[],count:0,totalCost:0,totalCop:0};
 $('#runsTotal').textContent=r.count+' sesiones · '+usd(r.totalCost)+' ('+cop(r.totalCop)+' COP) equivalente-API en total.';
 const fam={'Opus 4.8':'#f5b942','Opus 4.7':'#f0a500','Sonnet 4.6':'#38bdf8','Haiku 4.5':'#34d399','Fable 5':'#a78bfa'};
 $('#runsBody').innerHTML=r.runs.map(s=>'<tr>'+
   '<td><div>'+esc(s.date)+'</div><div class="muted" style="font-size:11px">'+esc(s.rel||'')+'</div></td>'+
   '<td>'+esc(s.project)+'</td>'+
   '<td><code style="font-size:11px">'+esc(s.session)+'</code></td>'+
   '<td><span class="dotc" style="background:'+(fam[s.family]||'#9ca3af')+'"></span>'+esc(s.family)+'</td>'+
   '<td>'+intf(s.messages)+'</td>'+
   '<td>'+intf(s.tokens)+'</td>'+
   '<td>'+esc(s.dur||'-')+'</td>'+
   '<td style="text-align:right;color:var(--green);font-weight:700">'+usd(s.cost)+'</td>'+
 '</tr>').join('')||'<tr><td colspan="8" class="muted">Sin sesiones con consumo aun.</td></tr>';
}

function renderDream(d){
 const dr=d.dream||{items:[]};
 $('#dreamMeta').textContent=(dr.items&&dr.items.length)?('· generado '+(dr.generatedAt||'')+' · próximas mejoras: '+(dr.nextAt||'mañana 7:00')):'';
 $('#dreamGrid').innerHTML=(dr.items||[]).map((it,i)=>'<div class="sk"><div class="dot"></div><div class="ic">'+(it.icon||'💡')+'</div><div class="nm">'+esc(it.title)+'</div><div class="lu" style="margin-top:6px;line-height:1.5">'+esc(it.detail)+'</div><div class="ft"><span>mejora #'+(i+1)+'</span></div></div>').join('')||'<div class="muted">Aún no hay sueño de hoy.</div>';
}

function renderConn(d){
 const c=d.connections||{projects:[]};
 $('#connWrap').innerHTML=(c.projects||[]).map(p=>'<div class="card" style="margin-bottom:14px"><div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap"><div class="lab" style="font-size:14px">'+esc(p.name)+'</div><span class="muted" style="font-size:12px">'+p.count+' conexiones'+(p.env?' · .env':'')+(p.mcpCount?(' · '+p.mcpCount+' MCP'):'')+'</span></div><div class="conngrid">'+(p.items.length?p.items.map(it=>'<div class="conn"><span class="ci">'+(it.icon||'🔌')+'</span><span>'+esc(it.label)+'</span></div>').join(''):'<div class="muted" style="font-size:12px">Sin stack detectado (sin package.json/requirements.txt).</div>')+'</div></div>').join('')||'<div class="muted">No detecté proyectos en ~/.claude.json.</div>';
}

/* ---- memory force graph ---- */
let memState=null;
function drawMem(mem){
 const cv=$('#memcv');if(!cv)return;const ctx=cv.getContext('2d');
 const wrap=$('#memwrap');const W=wrap.clientWidth,H=wrap.clientHeight;
 const dpr=window.devicePixelRatio||1;cv.width=W*dpr;cv.height=H*dpr;cv.style.width=W+'px';cv.style.height=H+'px';ctx.setTransform(dpr,0,0,dpr,0,0);
 const N=mem.nodes.map((n,i)=>({...n,x:W/2+Math.cos(i)*120+(Math.random()*40-20),y:H/2+Math.sin(i*1.7)*100+(Math.random()*40-20),vx:0,vy:0,deg:0}));
 const idx={};N.forEach((n,i)=>idx[n.id]=i);
 const E=mem.edges.filter(e=>idx[e.source]!=null&&idx[e.target]!=null);
 E.forEach(e=>{N[idx[e.source]].deg++;N[idx[e.target]].deg++;});
 // legend
 $('#memleg').innerHTML=[['nucleo','Nucleo'],['workspace','Proyecto'],['decision','Decision/feedback'],['archivo','Archivo']].map(t=>'<div><span class="dotc" style="background:'+MEMCOL[t[0]]+'"></span>'+t[1]+'</div>').join('')+'<div><span class="dotc" style="background:var(--gold)"></span>Obsoleto</div>';
 $('#memsig').innerHTML=(mem.signals||[]).map(s=>'<div class="it"><b>'+esc(s.name)+'</b><br><span>'+esc(s.rel)+'</span></div>').join('');
 const c=mem.counts||{};$('#memcounts').innerHTML='<span><b>'+(c.memorias||0)+'</b> memorias</span><span><b>'+(c.tipos||0)+'</b> tipos</span><span><b>'+(c.proyectos||0)+'</b> proyectos</span><span><b>'+(c.obsoletas||0)+'</b> obsoletas</span>';
 let tick=0,raf=null,sel=-1;
 const cx=W/2,cy=H/2;
 function step(){
  for(let i=0;i<N.length;i++){const a=N[i];a.vx+=(cx-a.x)*0.0012;a.vy+=(cy-a.y)*0.0012;
   for(let j=i+1;j<N.length;j++){const b=N[j];let dx=a.x-b.x,dy=a.y-b.y;let d2=dx*dx+dy*dy+0.01;
    if(d2<40000){const f=900/d2;const d=Math.sqrt(d2);dx/=d;dy/=d;a.vx+=dx*f;a.vy+=dy*f;b.vx-=dx*f;b.vy-=dy*f;}}}
  E.forEach(e=>{const a=N[idx[e.source]],b=N[idx[e.target]];let dx=b.x-a.x,dy=b.y-a.y;const d=Math.sqrt(dx*dx+dy*dy)||1;const f=(d-70)*0.02;dx/=d;dy/=d;a.vx+=dx*f;a.vy+=dy*f;b.vx-=dx*f;b.vy-=dy*f;});
  N.forEach(n=>{n.vx*=0.86;n.vy*=0.86;n.x+=n.vx;n.y+=n.vy;n.x=Math.max(16,Math.min(W-16,n.x));n.y=Math.max(16,Math.min(H-16,n.y));});
 }
 function draw(){
  ctx.clearRect(0,0,W,H);
  ctx.lineWidth=1;ctx.strokeStyle='rgba(180,150,90,.22)';
  E.forEach(e=>{const a=N[idx[e.source]],b=N[idx[e.target]];ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.stroke();});
  N.forEach((n,i)=>{const r=6+Math.min(10,n.deg*1.6)+(n.type==='nucleo'?4:0);
   const col=n.obsolete?'#f5b942':(MEMCOL[n.type]||'#9ca3af');
   ctx.beginPath();ctx.arc(n.x,n.y,r,0,7);ctx.fillStyle=col;ctx.globalAlpha=n.obsolete?0.65:1;ctx.fill();ctx.globalAlpha=1;
   if(i===sel||n.type==='nucleo'||n.deg>=3){ctx.fillStyle='#f3ead7';ctx.font='11px Segoe UI';ctx.fillText(n.label.slice(0,22),n.x+r+3,n.y+3);}});
 }
 function loop(){tick++;if(tick<240)step();draw();raf=requestAnimationFrame(loop);}
 if(memState&&memState.raf)cancelAnimationFrame(memState.raf);
 memState={raf:null};loop();memState.raf=raf;
 cv.onmousemove=ev=>{const rb=cv.getBoundingClientRect();const mx=ev.clientX-rb.left,my=ev.clientY-rb.top;sel=-1;
  for(let i=0;i<N.length;i++){const dx=N[i].x-mx,dy=N[i].y-my;if(dx*dx+dy*dy<170){sel=i;break;}}};
}

/* ---- config ---- */
function renderConfig(d){
 const c=d.config;
 $('#cfgRate').value=c.hourlyRate;$('#cfgCop').value=c.copPerUsd;$('#cfgMin').value=c.defaultSkillMinutes;
 $('#cfgAi').value=c.aiBackend;
 const ms=$('#cfgModel');ms.innerHTML='<option value="">(auto: primer modelo)</option>'+(d.ollamaModels||[]).map(m=>'<option'+(m===c.ollamaModel?' selected':'')+'>'+esc(m)+'</option>').join('');
 $('#cfgKey').placeholder=c.hasClaudeKey?'(key guardada — escribe para cambiar)':'(deja vacio para usar solo Hermes)';
 renderSubsEdit(c.subscriptions||[]); renderRatesEdit(c.rates||{});
}
let SUBS=[];
function renderSubsEdit(subs){SUBS=JSON.parse(JSON.stringify(subs));
 $('#subsEdit').innerHTML=SUBS.map((s,i)=>'<div class="subrow"><input data-i="'+i+'" data-k="name" value="'+esc(s.name)+'" style="width:200px"><input data-i="'+i+'" data-k="provider" value="'+esc(s.provider||'')+'" style="width:130px" placeholder="proveedor"><input data-i="'+i+'" data-k="price" type="number" value="'+(s.price||0)+'" style="width:90px"><button class="btn" data-del="'+i+'">x</button></div>').join('');
 $$('#subsEdit input').forEach(inp=>inp.oninput=()=>{const i=+inp.dataset.i,k=inp.dataset.k;SUBS[i][k]=k==='price'?(+inp.value||0):inp.value;});
 $$('#subsEdit [data-del]').forEach(b=>b.onclick=()=>{SUBS.splice(+b.dataset.del,1);renderSubsEdit(SUBS);});}
$('#addSub').onclick=()=>{SUBS.push({name:'Nuevo',provider:'',price:0});renderSubsEdit(SUBS);};
$('#saveSubs').onclick=async()=>{await apiPost('/api/config',{subscriptions:SUBS});toast('Suscripciones guardadas');load();};
let RATES={};
function renderRatesEdit(rates){RATES=JSON.parse(JSON.stringify(rates));
 const fams=['Opus 4.8','Opus 4.7','Sonnet 4.6','Haiku 4.5','Fable 5'];
 $('#ratesEdit').innerHTML=fams.map(f=>{const r=RATES[f]||{in:0,out:0,cc:0,cr:0};
  return '<div style="display:flex;align-items:center;gap:6px;margin:5px 0"><div style="width:90px;font-weight:700">'+f+'</div>'+
  ['in','out','cc','cr'].map(k=>'<input data-f="'+f+'" data-k="'+k+'" type="number" step="0.01" value="'+(r[k]||0)+'" style="width:80px">').join('')+'</div>';}).join('');
 $$('#ratesEdit input').forEach(inp=>inp.oninput=()=>{const f=inp.dataset.f,k=inp.dataset.k;RATES[f]=RATES[f]||{};RATES[f][k]=+inp.value||0;});}
$('#saveRates').onclick=async()=>{await apiPost('/api/config',{rates:RATES});toast('Tarifas guardadas');load();};
$('#saveGen').onclick=async()=>{await apiPost('/api/config',{hourlyRate:+$('#cfgRate').value||0,copPerUsd:+$('#cfgCop').value||0,defaultSkillMinutes:+$('#cfgMin').value||0});toast('Guardado');load();};
$('#saveAi').onclick=async()=>{const p={aiBackend:$('#cfgAi').value,ollamaModel:$('#cfgModel').value};const k=$('#cfgKey').value.trim();if(k)p.claudeApiKey=k;await apiPost('/api/config',p);toast('IA guardada');load();};

const _db=$('#dreamBtn');if(_db)_db.onclick=async()=>{const o=$('#dreamAiOut');o.textContent='Soñando con '+(AI==='hermes'?'Hermes (local)':'Claude (API)')+'...';try{const r=await apiPost('/api/analyze',{backend:AI});o.textContent='💭 '+((r.text||'(sin respuesta)').slice(0,500));}catch(e){o.textContent='Error: '+e;}};
$('#analyzeBtn').onclick=async()=>{const o=$('#aiout');o.textContent='Pensando con '+(AI==='hermes'?'Hermes (local)':'Claude (API)')+'...';
 try{const r=await apiPost('/api/analyze',{backend:AI});o.textContent=(r.text||'(sin respuesta)')+(r.backend?'\n\n— '+r.backend+(r.model?' · '+r.model:''):'');}catch(e){o.textContent='Error: '+e;}};

$('#reload').onclick=()=>{$('#reload').textContent='...';load(true).then(()=>$('#reload').innerHTML='&#8635; Recargar');};
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
let toastT=null;function toast(m){let t=$('#toast');if(!t){t=document.createElement('div');t.id='toast';t.style.cssText='position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:#1c1509;border:1px solid var(--gold2);color:var(--gold);padding:10px 18px;border-radius:10px;z-index:99;font-weight:700';document.body.appendChild(t);}t.textContent=m;t.style.display='block';clearTimeout(toastT);toastT=setTimeout(()=>t.style.display='none',1800);}
window.addEventListener('resize',()=>{if($('#v-memoria').classList.contains('on')&&DASH)drawMem(DASH.memory);});

/* ===== Grafo del codigo (graphify) ===== */
const CMDS=[
 ['⭐ Activar el ahorro (que el asistente use el grafo)',[
   ['graphify claude install','Instala la guia + hook para que Claude consulte el grafo ANTES de leer archivos. Esto activa el ahorro.','claudeinstall',0],
   ['graphify extract . --force','Re-extrae el grafo del codigo. Correlo cuando cambie el codigo.','extract',0],
 ]],
 ['Consultar (lo que MAS ahorra tokens)',[
   ['graphify query "tu pregunta"','Responde con un subgrafo compacto en vez de leer/grepear archivos.','query',1],
   ['graphify explain "NodoX"','Explica un nodo y sus relaciones.','explain',1],
   ['graphify path "A" "B"','Muestra el camino entre dos nodos.','path',2],
 ]],
 ['Construir y mantener el grafo',[
   ['graphify update ./src','Re-extrae solo los archivos que cambiaron.','update',0],
   ['graphify cluster-only . --no-label','Reagrupa comunidades sin re-extraer.','cluster',0],
   ['graphify hook install','Reconstruye el grafo en cada commit de git.','hook',0],
   ['graphify --version','Version instalada.','version',0],
 ]],
 ['Reportes y export',[
   ['graphify export callflow-html','Pagina de arquitectura con diagramas Mermaid.','callflow',0],
   ['graphify . --wiki','Wiki en markdown del grafo.',null,0],
   ['graphify . --svg','Exporta graph.svg.',null,0],
 ]],
 ['Servir / MCP',[
   ['python -m graphify.serve graphify-out/graph.json','Expone el grafo como servidor MCP (stdio).',null,0],
 ]],
 ['Pull Requests (bonus)',[
   ['graphify prs','Tablero de PRs: CI, revision, impacto en el grafo.','prs',0],
 ]],
 ['Instalacion',[
   ['uv tool install graphifyy','Instala graphify (paquete oficial: graphifyy, doble y).',null,0],
 ]],
];
async function runCmd(id,nargs,btn,out){
  const labels= id==='path'?['Nodo A','Nodo B']: id==='query'?['Tu pregunta para el grafo']: id==='explain'?['Nombre del nodo']:[];
  const args=[]; for(let i=0;i<nargs;i++){ const v=prompt(labels[i]||('Argumento '+(i+1))); if(v===null)return; args.push(v); }
  btn.disabled=true; const t0=btn.textContent; btn.textContent='...'; out.style.display='block'; out.textContent='Ejecutando en tu maquina...';
  try{ const r=await fetch(q('/api/run'),{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({id:id,args:args})}); const d=await r.json();
    out.textContent=(d.cmd?('$ '+d.cmd+'\n\n'):'')+((d.output||'(sin salida)')); }
  catch(e){ out.textContent='Error: '+e.message; }
  finally{ btn.disabled=false; btn.textContent=t0; }
}
function renderGraphCmds(){ const el=$('#cmds'); if(!el)return; el.innerHTML='';
  CMDS.forEach(([title,items])=>{ const h=document.createElement('div'); h.className='grp-title'; h.textContent=title; el.appendChild(h);
    items.forEach(([c,d,id,nargs])=>{ const row=document.createElement('div'); row.className='cmd';
      const left=document.createElement('div'); left.innerHTML='<code>'+c.replace(/</g,'&lt;')+'</code><div class="d">'+d+'</div>';
      const acts=document.createElement('div'); acts.style.cssText='display:flex;gap:6px;align-items:start';
      const out=document.createElement('pre'); out.style.cssText='grid-column:1/-1;display:none;background:#0a0703;border:1px solid var(--line);border-radius:8px;padding:10px;margin:8px 0 0;white-space:pre-wrap;font-size:12px;color:#e9dcbf;max-height:280px;overflow:auto';
      if(id){ const ex=document.createElement('button'); ex.textContent='▶ Ejecutar'; ex.onclick=()=>runCmd(id,nargs||0,ex,out); acts.appendChild(ex); }
      const cp=document.createElement('button'); cp.textContent='Copiar'; cp.style.cssText='background:#241a09;color:var(--gold)'; cp.onclick=()=>{navigator.clipboard.writeText(c);cp.textContent='✓';setTimeout(()=>cp.textContent='Copiar',1000);};
      acts.appendChild(cp);
      row.appendChild(left); row.appendChild(acts); row.appendChild(out); el.appendChild(row);
    }); }); }
const GRAPH={loaded:false,nodes:[],edges:[],byId:{},view:{x:0,y:0,k:1},alpha:1,run:false,hover:null,drag:null,sel:null,q:'',com:'',raf:0,rot:{x:-0.3,y:0.5},spin:true,rotDrag:false,phase:0};
const PAL=['#f5b942','#38bdf8','#a78bfa','#f59e0b','#f472b6','#34d399','#fb7185','#60a5fa','#facc15','#22d3ee','#c084fc','#4ade80','#fb923c','#e879f9','#2dd4bf','#93c5fd'];
const gcol=c=>PAL[((c||0)%PAL.length+PAL.length)%PAL.length];
const FCOL={'src/app':'#f5b942','src/components':'#38bdf8','src/lib':'#a78bfa','src/firebase':'#fb923c','src/ai':'#34d399','src/hooks':'#f472b6'};
const FLAB={'src/app':'app · páginas','src/components':'components · UI','src/lib':'lib · lógica','src/firebase':'firebase','src/ai':'ai','src/hooks':'hooks'};
function folderOf(f){if(!f)return'otros';const p=f.split('/').filter(Boolean);if(p.length>=2)return p[0]+'/'+p[1];return p[0]||'otros';}
const fcol=f=>FCOL[f]||'#94a3b8';
const ncol=n=>fcol(n.fold);
const flab=f=>FLAB[f]||f;
let GCV,GCTX,GW,GH,GDPR=Math.min(2,devicePixelRatio||1);
function gresize(){if(!GCV)return;const w=GCV.clientWidth,h=GCV.clientHeight;GW=w;GH=h;GCV.width=w*GDPR;GCV.height=h*GDPR;GCTX.setTransform(GDPR,0,0,GDPR,0,0);gdraw();}
function loadGraph(){ GCV=$('#gcv');if(!GCV)return;GCTX=GCV.getContext('2d');
  api('/graph.json').then(g=>{ const links=g.links||g.edges||[];
    const NN=(g.nodes||[]).length||1;
    GRAPH.nodes=(g.nodes||[]).map((n,i)=>{const t=Math.acos(1-2*(i+0.5)/NN),ph=Math.PI*(1+Math.sqrt(5))*i,R=240;return {id:n.id,label:n.label||n.id,file:n.source_file||'',loc:n.source_location||'',com:n.community||0,fold:folderOf(n.source_file||''),deg:0,x:R*Math.sin(t)*Math.cos(ph)+(Math.random()*16-8),y:R*Math.cos(t)+(Math.random()*16-8),z:R*Math.sin(t)*Math.sin(ph)+(Math.random()*16-8),vx:0,vy:0,vz:0,sx:0,sy:0,pp:1,zz:0};});
    GRAPH.byId={};GRAPH.nodes.forEach(n=>GRAPH.byId[n.id]=n);
    GRAPH.edges=links.map(e=>({s:GRAPH.byId[e.source],t:GRAPH.byId[e.target],rel:e.relation||''})).filter(e=>e.s&&e.t);
    GRAPH.edges.forEach(e=>{e.s.deg++;e.t.deg++;e.po=Math.random();});
    GRAPH.edges.forEach(e=>{e.c1=hexa(ncol(e.s),.10);e.c2=hexa(ncol(e.s),.17);});
    const fcnt={};GRAPH.nodes.forEach(n=>{fcnt[n.fold]=(fcnt[n.fold]||0)+1;});
    const folds=Object.keys(fcnt).sort((a,b)=>fcnt[b]-fcnt[a]);
    $('#gcom').innerHTML='<option value="">Todas las carpetas</option>'+folds.map(f=>'<option value="'+f+'">'+flab(f)+' ('+fcnt[f]+')</option>').join('');
    const gs=$('#gstats');if(gs){gs.style.display='block';gs.innerHTML='<b style="color:var(--gold)">'+GRAPH.nodes.length+'</b> nodos · <b style="color:var(--gold)">'+GRAPH.edges.length+'</b> conexiones · '+folds.length+' carpetas';}
    const gl=$('#gleg');if(gl){gl.innerHTML=folds.map(f=>'<span class="lc" data-c="'+f+'"><i style="background:'+fcol(f)+'"></i>'+flab(f)+' ('+fcnt[f]+')</span>').join('');gl.querySelectorAll('.lc').forEach(el=>el.onclick=()=>{GRAPH.com=(GRAPH.com===el.dataset.c)?'':el.dataset.c;const sel=$('#gcom');if(sel)sel.value=GRAPH.com;gdraw();});}
    GRAPH.loaded=true; gresize(); gfit(); GRAPH.run=true; GRAPH.alpha=1; gtick();
  }).catch(()=>{ if(GCTX){GCTX.fillStyle='#a99873';GCTX.font='14px Segoe UI';GCTX.fillText('No se pudo cargar el grafo. Corre "Iniciar Grafo" o graphify extract .',20,40);} });
}
function gvis(){const el=$('#v-graphify');return !!(el&&el.classList.contains('on')&&!document.hidden);}
function gtick(){ if(GRAPH.run){const N=GRAPH.nodes,E=GRAPH.edges,rep=1500,sp=0.012,L=46,ce=0.0022;
  for(let i=0;i<N.length;i++){const a=N[i];for(let j=i+1;j<N.length;j++){const b=N[j];let dx=a.x-b.x,dy=a.y-b.y,dz=a.z-b.z,d2=dx*dx+dy*dy+dz*dz+.01;if(d2>90000)continue;const f=rep/d2,d=Math.sqrt(d2),fx=f*dx/d,fy=f*dy/d,fz=f*dz/d;a.vx+=fx;a.vy+=fy;a.vz+=fz;b.vx-=fx;b.vy-=fy;b.vz-=fz;}a.vx-=a.x*ce;a.vy-=a.y*ce;a.vz-=a.z*ce;}
  E.forEach(e=>{const dx=e.t.x-e.s.x,dy=e.t.y-e.s.y,dz=e.t.z-e.s.z,d=Math.sqrt(dx*dx+dy*dy+dz*dz)+.01,f=sp*(d-L),fx=f*dx/d,fy=f*dy/d,fz=f*dz/d;e.s.vx+=fx;e.s.vy+=fy;e.s.vz+=fz;e.t.vx-=fx;e.t.vy-=fy;e.t.vz-=fz;});
  N.forEach(n=>{n.x+=n.vx*GRAPH.alpha;n.y+=n.vy*GRAPH.alpha;n.z+=n.vz*GRAPH.alpha;n.vx*=0.82;n.vy*=0.82;n.vz*=0.82;});
  GRAPH.alpha*=0.987;if(GRAPH.alpha<0.02)GRAPH.run=false;}
  if(GRAPH.spin&&!GRAPH.rotDrag&&!GRAPH.sel)GRAPH.rot.y+=0.0016;
  GRAPH.phase=(GRAPH.phase||0)+16; gdraw(); if(gvis()){GRAPH.raf=requestAnimationFrame(gtick);}else{GRAPH.raf=0;}}
function gkick(){if(!GRAPH.raf)gtick();}
function gfit(){let R=1;GRAPH.nodes.forEach(n=>{const d=Math.sqrt(n.x*n.x+n.y*n.y+n.z*n.z);if(d>R)R=d;});
  GRAPH.view.x=0;GRAPH.view.y=0;GRAPH.view.k=Math.min(GW,GH)/(2.5*R);GRAPH.rot={x:-0.3,y:0.5};}
function gdraw(){if(!GCTX)return;const v=GRAPH.view;const moving=GRAPH.run;
  GCTX.clearRect(0,0,GW,GH);GCTX.save();GCTX.translate(GW/2+v.x,GH/2+v.y);GCTX.scale(v.k,v.k);GCTX.lineCap='round';
  const qq=GRAPH.q.toLowerCase();const focus=GRAPH.sel||GRAPH.hover;
  let nb=null;if(focus){nb=new Set();GRAPH.edges.forEach(e=>{if(e.s===focus)nb.add(e.t.id);else if(e.t===focus)nb.add(e.s.id);});}
  const ry=GRAPH.rot.y,rx=GRAPH.rot.x,cyv=Math.cos(ry),syv=Math.sin(ry),cxv=Math.cos(rx),sxv=Math.sin(rx),FOV=900;
  let pmin=1e9,pmax=-1e9;
  for(const n of GRAPH.nodes){const X=n.x*cyv-n.z*syv,Z=n.x*syv+n.z*cyv,Y=n.y*cxv-Z*sxv,Z2=n.y*sxv+Z*cxv,pp=FOV/(FOV+Z2);n.sx=X*pp;n.sy=Y*pp;n.pp=pp;n.zz=Z2;if(pp<pmin)pmin=pp;if(pp>pmax)pmax=pp;}
  const prr=(pmax-pmin)||1,df=n=>(n.pp-pmin)/prr;
  const lbl=($('#glbl')&&$('#glbl').checked)||v.k>1.05;const ph=GRAPH.phase||0;
  // 1) telarana verde aditiva con profundidad
  GCTX.globalCompositeOperation='lighter';
  GRAPH.edges.forEach(e=>{if(focus&&(e.s===focus||e.t===focus))return;
    const match=(!GRAPH.com||e.s.fold===GRAPH.com||e.t.fold===GRAPH.com)&&(!qq||gm(e.s,qq)||gm(e.t,qq));
    const d=(df(e.s)+df(e.t))/2,a=(focus||!match)?0.018:(0.025+0.06*d);
    GCTX.strokeStyle='rgba(64,224,164,'+a.toFixed(3)+')';GCTX.lineWidth=(0.4+0.6*d)/v.k;
    GCTX.beginPath();GCTX.moveTo(e.s.sx,e.s.sy);GCTX.lineTo(e.t.sx,e.t.sy);GCTX.stroke();});
  // 2) pulsos viajando (efecto red neuronal) en aristas cercanas
  if(!focus){GRAPH.edges.forEach(e=>{const match=(!GRAPH.com||e.s.fold===GRAPH.com||e.t.fold===GRAPH.com)&&(!qq||gm(e.s,qq)||gm(e.t,qq));if(!match)return;const d=(df(e.s)+df(e.t))/2;if(d<0.4)return;const tt=((ph*0.0009)+e.po)%1,x=e.s.sx+(e.t.sx-e.s.sx)*tt,y=e.s.sy+(e.t.sy-e.s.sy)*tt;GCTX.globalAlpha=0.2+0.55*d;GCTX.fillStyle='#9cffd8';GCTX.beginPath();GCTX.arc(x,y,(1.0+1.2*d)/v.k,0,7);GCTX.fill();});GCTX.globalAlpha=1;}
  const order=GRAPH.nodes.slice().sort((a,b)=>b.zz-a.zz);
  // 3) bloom = soles (aditivo, solo en reposo)
  if(!moving){order.forEach(n=>{const match=(!GRAPH.com||n.fold===GRAPH.com)&&(!qq||gm(n,qq));const isF=n===focus;const isN=nb&&nb.has(n.id);const dim=(focus&&!isF&&!isN)||!match;if(dim&&!isF)return;
    const d=df(n),base=Math.max(2.2,Math.min(13,2.2+Math.sqrt(n.deg)*1.05))*n.pp,r=isF?base*1.5:base,hub=n.deg>=12,col=ncol(n),gr=isF?r*9:(hub?r*6.5:r*3.2);
    GCTX.globalAlpha=(isF?1:(hub?.8:.45))*(0.4+0.6*d);GCTX.drawImage(glowFor((hub||isF)?'#ffffff':col),n.sx-gr,n.sy-gr,gr*2,gr*2);
    if(hub||isF){GCTX.globalAlpha=.5*(0.4+0.6*d);const gc=gr*1.25;GCTX.drawImage(glowFor(col),n.sx-gc,n.sy-gc,gc*2,gc*2);}});}
  GCTX.globalAlpha=1;
  // 4) aristas del foco con flujo + pulso brillante
  if(focus){const fc=ncol(focus);GRAPH.edges.forEach(e=>{if(e.s!==focus&&e.t!==focus)return;const o=(e.s===focus)?e.t:e.s;
     GCTX.setLineDash([]);GCTX.strokeStyle=hexa(fc,.22);GCTX.lineWidth=2.4/v.k;GCTX.beginPath();GCTX.moveTo(focus.sx,focus.sy);GCTX.lineTo(o.sx,o.sy);GCTX.stroke();
     GCTX.setLineDash([7/v.k,9/v.k]);GCTX.lineDashOffset=-(ph*0.03)/v.k;GCTX.strokeStyle=hexa(fc,.9);GCTX.lineWidth=1.7/v.k;GCTX.beginPath();GCTX.moveTo(focus.sx,focus.sy);GCTX.lineTo(o.sx,o.sy);GCTX.stroke();GCTX.setLineDash([]);
     const tt=((ph*0.0016)+e.po)%1,x=focus.sx+(o.sx-focus.sx)*tt,y=focus.sy+(o.sy-focus.sy)*tt;GCTX.fillStyle='#fff';GCTX.beginPath();GCTX.arc(x,y,2.3/v.k,0,7);GCTX.fill();});}
  GCTX.globalCompositeOperation='source-over';
  // 5) nucleos
  order.forEach(n=>{const match=(!GRAPH.com||n.fold===GRAPH.com)&&(!qq||gm(n,qq));const isF=n===focus;const isN=nb&&nb.has(n.id);const dim=(focus&&!isF&&!isN)||!match;const d=df(n),hub=n.deg>=12,col=ncol(n),base=Math.max(2.2,Math.min(13,2.2+Math.sqrt(n.deg)*1.05))*n.pp,r=isF?base*1.5:base;
    GCTX.globalAlpha=(dim?.1:1)*(0.45+0.55*d);
    GCTX.fillStyle=(hub||isF)?'#fff6e8':col;GCTX.beginPath();GCTX.arc(n.sx,n.sy,r,0,7);GCTX.fill();
    if(!dim){GCTX.globalAlpha=.5*(0.45+0.55*d);GCTX.fillStyle='#fff';GCTX.beginPath();GCTX.arc(n.sx-r*0.3,n.sy-r*0.3,r*0.4,0,7);GCTX.fill();GCTX.globalAlpha=1;}
    if(isF){GCTX.strokeStyle='#fff';GCTX.lineWidth=2/v.k;GCTX.beginPath();GCTX.arc(n.sx,n.sy,r+5/v.k,0,7);GCTX.stroke();}
    else if(isN){GCTX.strokeStyle=hexa(col,.95);GCTX.lineWidth=1.5/v.k;GCTX.beginPath();GCTX.arc(n.sx,n.sy,r+2.5/v.k,0,7);GCTX.stroke();}
    if(!dim&&lbl&&(n.deg>3||isF||isN||v.k>1.3)){glabel(n,r,v.k);}});
  GCTX.restore();GCTX.globalAlpha=1;GCTX.shadowBlur=0;GCTX.globalCompositeOperation='source-over';}
function hexa(h,a){h=(h||'#888888').replace('#','');if(h.length===3)h=h.split('').map(x=>x+x).join('');const n=parseInt(h,16);return'rgba('+((n>>16)&255)+','+((n>>8)&255)+','+(n&255)+','+a+')';}
function makeGlow(c){const s=64,cv=document.createElement('canvas');cv.width=cv.height=s;const x=cv.getContext('2d');const g=x.createRadialGradient(s/2,s/2,0,s/2,s/2,s/2);g.addColorStop(0,hexa(c,.95));g.addColorStop(.2,hexa(c,.5));g.addColorStop(.5,hexa(c,.15));g.addColorStop(1,hexa(c,0));x.fillStyle=g;x.fillRect(0,0,s,s);return cv;}
function glowFor(c){GRAPH._glow=GRAPH._glow||{};return GRAPH._glow[c]||(GRAPH._glow[c]=makeGlow(c));}
function grr(x,y,w,h,r){GCTX.beginPath();if(GCTX.roundRect){GCTX.roundRect(x,y,w,h,r);}else{GCTX.moveTo(x+r,y);GCTX.arcTo(x+w,y,x+w,y+h,r);GCTX.arcTo(x+w,y+h,x,y+h,r);GCTX.arcTo(x,y+h,x,y,r);GCTX.arcTo(x,y,x+w,y,r);GCTX.closePath();}}
function glabel(n,r,k){const fs=Math.max(8.5,11/k);GCTX.font='600 '+fs+'px Segoe UI';const t=n.label.length>26?n.label.slice(0,24)+'…':n.label;const w=GCTX.measureText(t).width;const px=n.sx+r+5/k,py=n.sy;
  GCTX.globalAlpha=.82;GCTX.fillStyle='rgba(9,6,2,.9)';grr(px-4/k,py-fs*0.8,w+8/k,fs*1.55,4/k);GCTX.fill();
  GCTX.globalAlpha=1;GCTX.fillStyle='#f3ead7';GCTX.fillText(t,px,py+fs*0.33);}
function gm(n,qq){return n.label.toLowerCase().includes(qq)||(n.file||'').toLowerCase().includes(qq);}
function gw2(px,py){const r=GCV.getBoundingClientRect();return{x:(px-r.left-GW/2-GRAPH.view.x)/GRAPH.view.k,y:(py-r.top-GH/2-GRAPH.view.y)/GRAPH.view.k};}
function gpick(px,py){const w=gw2(px,py);let best=null,bd=1e9;GRAPH.nodes.forEach(n=>{const r=Math.max(3,(2.4+Math.sqrt(n.deg))*n.pp),dx=n.sx-w.x,dy=n.sy-w.y,d=dx*dx+dy*dy;if(d<(r+6)*(r+6)&&d<bd){bd=d;best=n;}});return best;}
function gselect(n){GRAPH.sel=n;const s=$('#gside');s.style.display='block';const nb=GRAPH.edges.filter(e=>e.s===n||e.t===n).map(e=>({o:e.s===n?e.t:e.s,rel:e.rel})).slice(0,30);
  s.innerHTML='<div style="font-weight:700;color:'+ncol(n)+'">'+esc(n.label)+'</div><div class="k">Carpeta</div><div><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:'+ncol(n)+';margin-right:5px"></span>'+esc(flab(n.fold))+'</div><div class="k">Archivo</div><div>'+esc(n.file||'-')+' '+esc(n.loc||'')+'</div><div class="k">Conexiones</div><div>'+n.deg+'</div><div class="k">Vecinos</div>'+nb.map(x=>'<div class="nb" data-id="'+esc(x.o.id)+'">&#8596; '+esc(x.o.label)+'</div>').join('');
  s.querySelectorAll('.nb').forEach(el=>el.onclick=()=>{const t=GRAPH.byId[el.dataset.id];if(t){gselect(t);}});gkick();gdraw();}
function gdeselect(){GRAPH.sel=null;const s=$('#gside');if(s)s.style.display='none';gdraw();}
let gpan=false,glast={x:0,y:0};
document.addEventListener('mousedown',ev=>{if(!GCV||ev.target!==GCV)return;const n=gpick(ev.clientX,ev.clientY);GRAPH.downNode=n;GRAPH.moved=false;GRAPH.downX=ev.clientX;GRAPH.downY=ev.clientY;if(n){GRAPH.wasSel=(GRAPH.sel===n);if(!GRAPH.wasSel)gselect(n);}else{GRAPH.rotDrag=true;}glast={x:ev.clientX,y:ev.clientY};gkick();});
document.addEventListener('mousemove',ev=>{if(!GCV)return;const dx=ev.clientX-glast.x,dy=ev.clientY-glast.y;glast={x:ev.clientX,y:ev.clientY};const tip=$('#gtip');
  if(GRAPH.rotDrag&&(Math.abs(ev.clientX-GRAPH.downX)>3||Math.abs(ev.clientY-GRAPH.downY)>3))GRAPH.moved=true;
  if(GRAPH.rotDrag){GRAPH.rot.y+=dx*0.006;GRAPH.rot.x+=dy*0.006;GRAPH.rot.x=Math.max(-1.45,Math.min(1.45,GRAPH.rot.x));if(tip)tip.style.display='none';GCV.style.cursor='grabbing';}
  else if(ev.target===GCV){const n=gpick(ev.clientX,ev.clientY);if(n!==GRAPH.hover){GRAPH.hover=n;gkick();gdraw();}GCV.style.cursor=n?'pointer':'grab';
    if(tip){if(n){tip.style.display='block';tip.style.left=(ev.clientX+14)+'px';tip.style.top=(ev.clientY+14)+'px';tip.innerHTML='<b>'+esc(n.label)+'</b>'+(n.file?'<br><span style="color:var(--mut)">'+esc(n.file)+'</span>':'');}else tip.style.display='none';}}
  else if(tip){tip.style.display='none';}});
document.addEventListener('mouseup',()=>{if(!GRAPH.moved){if(GRAPH.downNode){if(GRAPH.wasSel)gdeselect();}else gdeselect();}GRAPH.rotDrag=false;GRAPH.downNode=undefined;});
document.addEventListener('keydown',ev=>{if(ev.key==='Escape'&&GRAPH.sel)gdeselect();});
document.addEventListener('wheel',ev=>{if(!GCV||ev.target!==GCV)return;ev.preventDefault();const f=ev.deltaY<0?1.12:0.9;GRAPH.view.k*=f;gdraw();gkick();},{passive:false});
function gzoom(f){GRAPH.view.k*=f;gdraw();gkick();}
(function(){const a=$('#gq');if(a)a.addEventListener('input',e=>{GRAPH.q=e.target.value.trim();gdraw();});
 const b=$('#gcom');if(b)b.addEventListener('change',e=>{GRAPH.com=e.target.value;gdraw();});
 const c=$('#glbl');if(c)c.addEventListener('change',gdraw);
 const dd=$('#gfit');if(dd)dd.addEventListener('click',()=>{gfit();gdraw();});
 const zi=$('#gzin');if(zi)zi.addEventListener('click',()=>gzoom(1.25));
 const zo=$('#gzout');if(zo)zo.addEventListener('click',()=>gzoom(0.8));
 const sp=$('#gspin');if(sp){sp.style.opacity=GRAPH.spin?1:.45;sp.addEventListener('click',()=>{GRAPH.spin=!GRAPH.spin;sp.style.opacity=GRAPH.spin?1:.45;gkick();});}})();
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&gvis())gkick();});
window.addEventListener('resize',()=>{if(GCV&&$('#v-graphify').classList.contains('on'))gresize();});
renderGraphCmds();
load();
</script></body></html>'''


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    host = sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"
    global APIKEY
    if len(sys.argv) > 3:
        APIKEY = sys.argv[3]
    srv = ThreadingHTTPServer((host, port), Handler)
    shown = host if host != "0.0.0.0" else "localhost"
    print("CamiTrack — Motor en  http://%s:%d/%s" % (shown, port, ("?key=" + APIKEY) if APIKEY else ""))
    print("Proyectos:", PROJECTS_DIR)
    print("Config:", CONFIG_PATH)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
