#!/usr/bin/env python3
"""Lee rutinas/bloque-actual.md, genera:
  1) Una tarjeta PNG en tema carbon + rojo (sin RIR)
  2) Una planilla interactiva HTML por serie (con % 1RM progresivo por serie y link a YouTube)
y envia ambos por Gmail SMTP.

Dependencia externa unica: Pillow (instalada en GitHub Actions).
Variables de entorno requeridas:
  - GMAIL_USER         (tu cuenta de Gmail, ej: tobias.quaranta0@gmail.com)
  - GMAIL_APP_PASSWORD (contrasena de aplicacion de 16 caracteres de Google)
Opcionales:
  - GMAIL_TO           (destinatario; si se omite se envia al mismo GMAIL_USER)
  - DIA                ("Día 1", "Día 2", "Día 3", "Día 4" para sobrescribir el dia actual)
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import io
import json
import os
import re
import smtplib
import ssl
import sys
import textwrap
import urllib.parse
from email.message import EmailMessage
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ARG_TZ = dt.timezone(dt.timedelta(hours=-3))

WEEKDAY_TO_DAY = {
    0: "Día 1",  # Lunes
    1: "Día 2",  # Martes
    3: "Día 3",  # Jueves
    4: "Día 4",  # Viernes
}

RUTINA_PATH = Path(__file__).resolve().parent.parent / "rutinas" / "bloque-actual.md"


def extract_day_section(markdown_text: str, day_label: str) -> tuple[str, list[dict[str, str]]]:
    pattern = rf"^## ({re.escape(day_label)}[^\n]*)\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, markdown_text, flags=re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError(f"No se encontro la seccion '{day_label}' en {RUTINA_PATH.name}")

    title = match.group(1).strip()
    body = match.group(2)

    exercises: list[dict[str, str]] = []
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("|") or line.startswith("| Orden") or line.startswith("| :---"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 8:
            continue
        exercises.append(
            {
                "orden": cols[0],
                "ejercicio": re.sub(r"\*\*(.*?)\*\*", r"\1", cols[1]),
                "series": cols[2],
                "reps": cols[3],
                "pct": cols[4],
                "descanso": cols[6],
                "notas": cols[7],
            }
        )

    if not exercises:
        raise ValueError(f"No se encontraron ejercicios en '{title}'")
    return title, exercises


def parse_series_count(series_str: str) -> int:
    m = re.search(r"\d+", series_str)
    return max(1, int(m.group(0))) if m else 3


def compute_set_percentages(pct_str: str, num_sets: int) -> list[str]:
    """Distribuye un rango como '73-80%' de forma progresiva entre las series."""
    m = re.match(r"^\s*(\d+)\s*-\s*(\d+)\s*%\s*$", pct_str)
    if not m or num_sets <= 1:
        return [pct_str] * num_sets
    low, high = int(m.group(1)), int(m.group(2))
    step = (high - low) / (num_sets - 1)
    return [f"{round(low + step * i)}%" for i in range(num_sets)]


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def classify_icon(exercise_name: str) -> str:
    n = exercise_name.lower()
    if any(k in n for k in ("salto", "jump", "swing")):
        return "boxjump"
    if any(k in n for k in ("búlgara", "bulgara", "zancada", "step-up")):
        return "bulgarian"
    if "prensa" in n:
        return "legpress"
    if any(k in n for k in ("femoral", "rdl", "peso muerto")):
        return "legcurl"
    if any(k in n for k in ("talones", "gemelo")):
        return "calf"
    if any(k in n for k in ("press", "banca", "balón", "balon")):
        return "press"
    if any(k in n for k in ("remo", "dominada", "jalón", "jalon")):
        return "pull"
    return "squat"


def draw_stickman(draw: ImageDraw.ImageDraw, kind: str, x: int, y: int, accent: tuple[int, int, int], fg: tuple[int, int, int]) -> None:
    """Dibuja un stickman minimalista de 84x84 px en la tarjeta PNG."""
    draw.rounded_rectangle([x, y, x + 84, y + 84], radius=12, fill=(38, 30, 30))
    if kind == "boxjump":
        draw.rectangle([x + 48, y + 46, x + 74, y + 74], outline=accent, width=3)
        draw.ellipse([x + 22, y + 14, x + 34, y + 26], fill=fg)
        draw.line([x + 28, y + 26, x + 32, y + 42, x + 20, y + 56], fill=fg, width=4)
        draw.line([x + 32, y + 42, x + 44, y + 50], fill=fg, width=4)
        draw.line([x + 28, y + 32, x + 42, y + 24], fill=fg, width=3)
    elif kind == "legpress":
        draw.line([x + 14, y + 66, x + 44, y + 66], fill=accent, width=4)
        draw.line([x + 58, y + 18, x + 72, y + 36], fill=accent, width=5)
        draw.ellipse([x + 18, y + 44, x + 29, y + 55], fill=fg)
        draw.line([x + 28, y + 54, x + 42, y + 58, x + 50, y + 42, x + 64, y + 28], fill=fg, width=4)
    elif kind == "bulgarian":
        draw.rectangle([x + 10, y + 54, x + 28, y + 72], outline=accent, width=3)
        draw.ellipse([x + 42, y + 14, x + 54, y + 26], fill=fg)
        draw.line([x + 48, y + 26, x + 48, y + 48, x + 62, y + 58, x + 62, y + 72], fill=fg, width=4)
        draw.line([x + 48, y + 48, x + 30, y + 54, x + 22, y + 54], fill=fg, width=4)
    elif kind == "legcurl":
        draw.line([x + 16, y + 50, x + 52, y + 50], fill=accent, width=4)
        draw.line([x + 20, y + 26, x + 20, y + 50], fill=accent, width=4)
        draw.ellipse([x + 24, y + 18, x + 35, y + 29], fill=fg)
        draw.line([x + 29, y + 29, x + 29, y + 46, x + 52, y + 46, x + 46, y + 68], fill=fg, width=4)
    elif kind == "calf":
        draw.rectangle([x + 26, y + 66, x + 58, y + 74], outline=accent, width=3)
        draw.ellipse([x + 36, y + 12, x + 48, y + 24], fill=fg)
        draw.line([x + 42, y + 24, x + 42, y + 46, x + 38, y + 64], fill=fg, width=4)
        draw.line([x + 42, y + 46, x + 46, y + 64], fill=fg, width=4)
    elif kind == "press":
        draw.line([x + 14, y + 56, x + 70, y + 56], fill=accent, width=4)
        draw.ellipse([x + 18, y + 42, x + 28, y + 52], fill=fg)
        draw.line([x + 28, y + 50, x + 56, y + 50], fill=fg, width=4)
        draw.line([x + 38, y + 50, x + 38, y + 24], fill=fg, width=4)
        draw.line([x + 24, y + 24, x + 52, y + 24], fill=accent, width=4)
    elif kind == "pull":
        draw.line([x + 16, y + 18, x + 68, y + 18], fill=accent, width=4)
        draw.ellipse([x + 36, y + 26, x + 48, y + 38], fill=fg)
        draw.line([x + 42, y + 38, x + 42, y + 60, x + 34, y + 74], fill=fg, width=4)
        draw.line([x + 42, y + 60, x + 50, y + 74], fill=fg, width=4)
        draw.line([x + 42, y + 42, x + 26, y + 18], fill=fg, width=3)
        draw.line([x + 42, y + 42, x + 58, y + 18], fill=fg, width=3)
    else:  # squat
        draw.line([x + 12, y + 28, x + 72, y + 28], fill=accent, width=4)
        draw.ellipse([x + 36, y + 14, x + 48, y + 26], fill=fg)
        draw.line([x + 42, y + 26, x + 42, y + 46, x + 30, y + 58, x + 32, y + 72], fill=fg, width=4)
        draw.line([x + 42, y + 46, x + 54, y + 58, x + 52, y + 72], fill=fg, width=4)


def render_routine_png(title: str, exercises: list[dict[str, str]], today_str: str) -> bytes:
    """Genera tarjeta PNG en tema carbon oscuro + rojo deportivo con stickman (sin RIR)."""
    width = 1200
    pad = 40
    bg_color = (18, 16, 16)          # #121010 carbon
    card_color = (29, 24, 24)        # #1d1818
    border_color = (51, 40, 40)      # #332828
    accent = (239, 68, 68)           # #ef4444 rojo
    pill_bg = (41, 32, 32)           # #292020
    pill_red_bg = (69, 26, 26)       # rojo oscuro sutil
    pill_red_fg = (252, 165, 165)    # rojo claro legible
    text_main = (250, 250, 249)      # #fafaf9
    text_muted = (168, 162, 158)     # #a8a29e

    f_badge = load_font(17, bold=True)
    f_title = load_font(34, bold=True)
    f_sub = load_font(20, bold=False)
    f_ex = load_font(23, bold=True)
    f_pill = load_font(19, bold=True)
    f_note = load_font(18, bold=False)

    card_specs = []
    for ex in exercises:
        num_sets = parse_series_count(ex["series"])
        set_pcts = compute_set_percentages(ex["pct"], num_sets)
        pct_prog = " -> ".join(set_pcts) if len(set(set_pcts)) > 1 else ex["pct"]
        title_lines = textwrap.wrap(f"{ex['orden']}. {ex['ejercicio']}", width=58) or [ex["ejercicio"]]
        note_lines = textwrap.wrap(ex["notas"], width=74) if ex["notas"] else []
        text_h = 22 + len(title_lines) * 30 + 46 + (len(note_lines) * 24 + 8 if note_lines else 0) + 18
        card_h = max(124, text_h)
        card_specs.append((ex, title_lines, note_lines, pct_prog, card_h))

    header_h = 132
    gap = 18
    body_h = sum(c[4] for c in card_specs) + gap * max(0, len(card_specs) - 1)
    total_h = pad + header_h + body_h + pad

    img = Image.new("RGB", (width, total_h), bg_color)
    draw = ImageDraw.Draw(img)

    # Header
    y = pad
    draw.rounded_rectangle([pad, y, pad + 355, y + 30], radius=15, fill=pill_red_bg)
    draw.text((pad + 14, y + 5), "BLOQUE 1 · HIPERTROFIA + POTENCIA", font=f_badge, fill=accent)
    y += 42
    draw.text((pad, y), title, font=f_title, fill=text_main)
    y += 48
    draw.text(
        (pad, y),
        f"Fecha: {today_str}   |   Calentamiento: 8-10 min (bici/remo + movilidad + aproximacion)",
        font=f_sub,
        fill=text_muted,
    )
    y = pad + header_h

    # Exercise cards
    for ex, title_lines, note_lines, pct_prog, card_h in card_specs:
        draw.rounded_rectangle(
            [pad, y, width - pad, y + card_h],
            radius=16,
            fill=card_color,
            outline=border_color,
            width=2,
        )
        draw.rounded_rectangle([pad, y + 14, pad + 6, y + card_h - 14], radius=3, fill=accent)

        # Stickman icon on the left
        draw_stickman(draw, classify_icon(ex["ejercicio"]), pad + 24, y + 20, accent, text_main)

        tx = pad + 128
        cy = y + 20
        for line in title_lines:
            draw.text((tx, cy), line, font=f_ex, fill=text_main)
            cy += 30

        cy += 8
        pills = [
            (f"{ex['series']} x {ex['reps']}", pill_bg, text_main),
            (f"% 1RM: {pct_prog}", pill_red_bg, pill_red_fg),
            (f"Desc: {ex['descanso']}", pill_bg, text_muted),
        ]
        px = tx
        for label, bg_p, fg_p in pills:
            bbox = draw.textbbox((0, 0), label, font=f_pill)
            pw = (bbox[2] - bbox[0]) + 26
            draw.rounded_rectangle([px, cy, px + pw, cy + 34], radius=8, fill=bg_p)
            draw.text((px + 13, cy + 6), label, font=f_pill, fill=fg_p)
            px += pw + 12

        cy += 46
        for n_line in note_lines:
            draw.text((tx, cy), n_line, font=f_note, fill=text_muted)
            cy += 24

        y += card_h + gap

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_interactive_html(title: str, exercises: list[dict[str, str]], today_str: str) -> str:
    """Genera un archivo HTML autocontenido (offline) en tema carbon + rojo para registrar cada serie."""
    ex_payload = []
    for ex in exercises:
        num_sets = parse_series_count(ex["series"])
        set_pcts = compute_set_percentages(ex["pct"], num_sets)
        yt_query = urllib.parse.quote_plus(f"{ex['ejercicio']} tecnica gym")
        ex_payload.append(
            {
                "orden": ex["orden"],
                "icon": classify_icon(ex["ejercicio"]),
                "ejercicio": ex["ejercicio"],
                "series": num_sets,
                "reps": ex["reps"],
                "pct": ex["pct"],
                "set_pcts": set_pcts,
                "descanso": ex["descanso"],
                "notas": ex["notas"],
                "yt": f"https://www.youtube.com/results?search_query={yt_query}",
            }
        )

    ex_json = json.dumps(ex_payload, ensure_ascii=False)
    safe_title = html.escape(title)
    safe_date = html.escape(today_str)

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Registro — {safe_title}</title>
  <style>
    :root {{
      --bg: #121010;
      --card: #1d1818;
      --card2: #261e1e;
      --border: #382b2b;
      --accent: #ef4444;
      --accent-soft: rgba(239, 68, 68, 0.16);
      --text: #fafaf9;
      --muted: #a8a29e;
      --red-light: #fca5a5;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 16px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.4;
    }}
    .wrap {{ max-width: 720px; margin: 0 auto; }}
    .badge {{
      display: inline-block;
      background: var(--accent-soft);
      color: var(--accent);
      font-size: 11px;
      font-weight: 700;
      letter-spacing: .06em;
      padding: 4px 10px;
      border-radius: 999px;
      margin-bottom: 8px;
    }}
    h1 {{ font-size: 20px; margin: 0 0 4px; }}
    .sub {{ font-size: 13px; color: var(--muted); margin: 0 0 16px; }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-left: 4px solid var(--accent);
      border-radius: 14px;
      padding: 14px;
      margin-bottom: 14px;
    }}
    .grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
    label {{ display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }}
    input {{
      width: 100%;
      background: var(--bg);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 10px;
      font-size: 14px;
    }}
    input:focus {{ outline: none; border-color: var(--accent); }}
    .ex-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 6px; }}
    .ex-title {{ font-size: 15px; font-weight: 700; }}
    .ex-title span {{ color: var(--accent); }}
    .yt {{ color: var(--red-light); font-size: 12px; text-decoration: none; white-space: nowrap; }}
    .meta {{ font-size: 12px; color: var(--muted); margin-bottom: 10px; }}
    .set-row {{
      display: grid;
      grid-template-columns: 62px 58px 1fr 1fr;
      gap: 8px;
      align-items: center;
      margin-bottom: 8px;
    }}
    .set-label {{ font-size: 12px; font-weight: 700; color: var(--muted); }}
    .pct-pill {{
      font-size: 11px;
      font-weight: 700;
      text-align: center;
      background: var(--accent-soft);
      color: var(--red-light);
      padding: 5px 4px;
      border-radius: 6px;
    }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }}
    button {{
      border: none;
      border-radius: 10px;
      padding: 12px 16px;
      font-size: 14px;
      font-weight: 700;
      cursor: pointer;
    }}
    .btn-primary {{ background: var(--accent); color: #fff; flex: 1; }}
    .btn-sec {{ background: var(--card2); color: var(--text); border: 1px solid var(--border); }}
    pre {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px;
      font-size: 12px;
      white-space: pre-wrap;
      margin-top: 12px;
      display: none;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="badge">PLANILLA INTERACTIVA · {safe_date}</div>
    <h1>{safe_title}</h1>
    <p class="sub">Completá cada serie en el gym (funciona sin internet) y al terminar tocá <b>Copiar registro</b>.</p>

    <div class="card">
      <div class="grid2">
        <div>
          <label for="peso">Peso corporal en ayunas (kg)</label>
          <input id="peso" type="text" placeholder="Ej: 78.5" />
        </div>
        <div>
          <label for="rodilla">Molestia rodilla derecha (0-10)</label>
          <input id="rodilla" type="number" min="0" max="10" placeholder="0" />
        </div>
      </div>
    </div>

    <div id="exercises"></div>

    <div class="actions">
      <button class="btn-primary" onclick="copiarResumen()">Copiar registro</button>
      <button class="btn-sec" onclick="descargarMd()">Descargar .md</button>
    </div>
    <p id="status" class="sub" style="margin-top:8px;"></p>
    <pre id="preview"></pre>
  </div>

  <script>
    const TITLE = {json.dumps(title, ensure_ascii=False)};
    const DATE = {json.dumps(today_str, ensure_ascii=False)};
    const EXERCISES = {ex_json};

    function svgIcon(type) {{
      const a = "#ef4444", t = "#fafaf9";
      const icons = {{
        boxjump: `<svg viewBox="0 0 80 80" width="56" height="56"><rect x="44" y="42" width="26" height="28" rx="3" fill="none" stroke="${{a}}" stroke-width="3"/><circle cx="26" cy="20" r="6" fill="${{t}}"/><path d="M26 27 L30 40 L18 52 M30 40 L40 48 M26 30 L38 24" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`,
        squat: `<svg viewBox="0 0 80 80" width="56" height="56"><line x1="12" y1="26" x2="68" y2="26" stroke="${{a}}" stroke-width="3.5" stroke-linecap="round"/><rect x="14" y="19" width="5" height="14" rx="1.5" fill="${{a}}"/><rect x="61" y="19" width="5" height="14" rx="1.5" fill="${{a}}"/><circle cx="40" cy="18" r="6" fill="${{t}}"/><path d="M40 26 L40 44 L28 54 L30 68 M40 44 L52 54 L50 68" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`,
        legpress: `<svg viewBox="0 0 80 80" width="56" height="56"><line x1="14" y1="62" x2="40" y2="62" stroke="${{a}}" stroke-width="3.5" stroke-linecap="round"/><line x1="56" y1="18" x2="68" y2="34" stroke="${{a}}" stroke-width="4" stroke-linecap="round"/><circle cx="22" cy="48" r="5.5" fill="${{t}}"/><path d="M27 52 L40 56 L48 40 L60 28" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`,
        bulgarian: `<svg viewBox="0 0 80 80" width="56" height="56"><rect x="10" y="50" width="18" height="18" rx="3" fill="none" stroke="${{a}}" stroke-width="3"/><circle cx="44" cy="18" r="5.5" fill="${{t}}"/><path d="M44 25 L44 44 L56 54 L56 68 M44 44 L28 50 L20 50" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`,
        legcurl: `<svg viewBox="0 0 80 80" width="56" height="56"><path d="M16 48 L48 48 M20 26 L20 48" stroke="${{a}}" stroke-width="3.5" stroke-linecap="round"/><circle cx="26" cy="24" r="5.5" fill="${{t}}"/><path d="M26 30 L26 44 L48 44 L44 64" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`,
        calf: `<svg viewBox="0 0 80 80" width="56" height="56"><rect x="26" y="62" width="28" height="8" rx="2" fill="none" stroke="${{a}}" stroke-width="3"/><circle cx="40" cy="16" r="5.5" fill="${{t}}"/><path d="M40 23 L40 44 L36 60 M40 44 L44 60" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`,
        press: `<svg viewBox="0 0 80 80" width="56" height="56"><line x1="14" y1="56" x2="66" y2="56" stroke="${{a}}" stroke-width="3.5" stroke-linecap="round"/><line x1="24" y1="24" x2="52" y2="24" stroke="${{a}}" stroke-width="3.5" stroke-linecap="round"/><circle cx="22" cy="46" r="5" fill="${{t}}"/><path d="M28 50 L56 50 M38 50 L38 24" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" fill="none"/></svg>`,
        pull: `<svg viewBox="0 0 80 80" width="56" height="56"><line x1="16" y1="18" x2="64" y2="18" stroke="${{a}}" stroke-width="3.5" stroke-linecap="round"/><circle cx="40" cy="30" r="5.5" fill="${{t}}"/><path d="M40 36 L40 58 L32 72 M40 58 L48 72 M40 40 L24 18 M40 40 L56 18" stroke="${{t}}" stroke-width="3.5" stroke-linecap="round" fill="none"/></svg>`
      }};
      return icons[type] || icons.squat;
    }}

    const container = document.getElementById("exercises");
    EXERCISES.forEach((ex, idx) => {{
      const card = document.createElement("div");
      card.className = "card";
      let setsHtml = "";
      for (let s = 0; s < ex.series; s++) {{
        const targetPct = ex.set_pcts[s] || ex.pct;
        setsHtml += `
          <div class="set-row">
            <span class="set-label">Serie ${{s + 1}}</span>
            <span class="pct-pill">${{targetPct}}</span>
            <input data-ex="${{idx}}" data-set="${{s}}" data-f="kg" type="text" placeholder="kg" />
            <input data-ex="${{idx}}" data-set="${{s}}" data-f="reps" type="text" placeholder="reps (${{ex.reps}})" />
          </div>`;
      }}
      card.innerHTML = `
        <div style="display:flex;gap:12px;align-items:center;margin-bottom:10px;">
          <div style="background:#261e1e;border-radius:10px;padding:4px;flex-shrink:0;">${{svgIcon(ex.icon)}}</div>
          <div style="flex:1;min-width:0;">
            <div class="ex-head" style="margin-bottom:2px;">
              <div class="ex-title"><span>${{ex.orden}}.</span> ${{ex.ejercicio}}</div>
              <a class="yt" href="${{ex.yt}}" target="_blank">YouTube ↗</a>
            </div>
            <div class="meta" style="margin-bottom:0;">${{ex.series}} x ${{ex.reps}} · Desc: ${{ex.descanso}}${{ex.notas ? " · " + ex.notas : ""}}</div>
          </div>
        </div>
        ${{setsHtml}}
      `;
      container.appendChild(card);
    }});

    function buildText() {{
      const peso = document.getElementById("peso").value.trim() || "__";
      const rod = document.getElementById("rodilla").value.trim() || "__";
      const lines = [
        `Sesión: ${{TITLE}} (${{DATE}})`,
        `Peso corporal: ${{peso}} kg | Rodilla derecha: ${{rod}}/10`,
        ""
      ];
      EXERCISES.forEach((ex, idx) => {{
        lines.push(`${{ex.orden}}. ${{ex.ejercicio}}`);
        for (let s = 0; s < ex.series; s++) {{
          const kg = document.querySelector(`[data-ex="${{idx}}"][data-set="${{s}}"][data-f="kg"]`).value.trim() || "__";
          const reps = document.querySelector(`[data-ex="${{idx}}"][data-set="${{s}}"][data-f="reps"]`).value.trim() || "__";
          const pct = ex.set_pcts[s] || ex.pct;
          lines.push(`   - Serie ${{s + 1}} (${{pct}}): ${{kg}} kg x ${{reps}} reps`);
        }}
      }});
      return lines.join("\\n");
    }}

    function copiarResumen() {{
      const text = buildText();
      const pre = document.getElementById("preview");
      pre.textContent = text;
      pre.style.display = "block";
      if (navigator.clipboard) {{
        navigator.clipboard.writeText(text).then(() => {{
          document.getElementById("status").textContent = "Copiado al portapapeles. Pegámelo en el chat cuando termines.";
        }}).catch(() => {{
          document.getElementById("status").textContent = "Resumen generado abajo (copialo manualmente).";
        }});
      }} else {{
        document.getElementById("status").textContent = "Resumen generado abajo (copialo manualmente).";
      }}
    }}

    function descargarMd() {{
      const text = buildText();
      const blob = new Blob([text], {{ type: "text/markdown;charset=utf-8" }});
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `registro-${{DATE.replaceAll("/", "-")}}.md`;
      a.click();
    }}
  </script>
</body>
</html>
"""


def send_gmail(
    gmail_user: str,
    gmail_app_password: str,
    to_email: str,
    title: str,
    today_str: str,
    png_bytes: bytes,
    html_log: str,
    day_slug: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = f"🏋️ {title} ({today_str})"
    msg["From"] = gmail_user
    msg["To"] = to_email

    msg.set_content(
        f"{title} ({today_str})\n\n"
        "Adjunto encontras la imagen de la rutina y el archivo HTML interactivo para anotar tus pesos por serie."
    )

    msg.add_alternative(
        f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:16px;background:#121010;color:#fafaf9;font-family:Arial,sans-serif;">
  <div style="max-width:720px;margin:0 auto;">
    <p style="margin:0 0 12px;font-size:14px;color:#a8a29e;">
      Abrí el adjunto <strong style="color:#fca5a5;">registro-{html.escape(day_slug)}.html</strong> en tu celular para anotar cada serie.
    </p>
    <img src="cid:rutina_png" alt="{html.escape(title)}" style="width:100%;height:auto;border-radius:12px;display:block;" />
  </div>
</body>
</html>""",
        subtype="html",
    )

    # Embeber PNG inline en el cuerpo HTML
    html_part = msg.get_payload()[1]
    html_part.add_related(png_bytes, maintype="image", subtype="png", cid="rutina_png")

    # Adjuntar tambien PNG + HTML interactivo
    msg.add_attachment(png_bytes, maintype="image", subtype="png", filename=f"rutina-{day_slug}.png")
    msg.add_attachment(
        html_log.encode("utf-8"),
        maintype="text",
        subtype="html",
        filename=f"registro-{day_slug}.html",
    )

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=30) as server:
        server.login(gmail_user, gmail_app_password)
        server.send_message(msg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Envia tarjeta PNG y planilla HTML interactiva por Gmail.")
    parser.add_argument("--dia", default=os.environ.get("DIA", "").strip(), help='Ej: "Día 1"')
    parser.add_argument("--dry-run", action="store_true", help="Guarda preview local sin enviar correo.")
    args = parser.parse_args()

    now_arg = dt.datetime.now(ARG_TZ)
    day_label = args.dia or WEEKDAY_TO_DAY.get(now_arg.weekday())
    if not day_label:
        print(f"Hoy ({now_arg.strftime('%A %Y-%m-%d')}) es dia de descanso. No se envia mail.")
        return 0

    markdown_text = RUTINA_PATH.read_text(encoding="utf-8")
    title, exercises = extract_day_section(markdown_text, day_label)
    today_str = now_arg.strftime("%d/%m/%Y")
    day_slug = re.sub(r"[^a-z0-9]+", "-", day_label.lower()).strip("-")

    png_bytes = render_routine_png(title, exercises, today_str)
    html_log = build_interactive_html(title, exercises, today_str)

    if args.dry_run:
        Path(f"rutina-{day_slug}.png").write_bytes(png_bytes)
        Path(f"registro-{day_slug}.html").write_text(html_log, encoding="utf-8")
        print(f"Guardados rutina-{day_slug}.png y registro-{day_slug}.html")
        return 0

    gmail_user = os.environ.get("GMAIL_USER", "").strip()
    gmail_app_password = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    gmail_to = os.environ.get("GMAIL_TO", "").strip() or gmail_user

    if not gmail_user or not gmail_app_password:
        print("Error: faltan GMAIL_USER o GMAIL_APP_PASSWORD.", file=sys.stderr)
        return 1

    send_gmail(
        gmail_user=gmail_user,
        gmail_app_password=gmail_app_password,
        to_email=gmail_to,
        title=title,
        today_str=today_str,
        png_bytes=png_bytes,
        html_log=html_log,
        day_slug=day_slug,
    )
    print(f"Rutina enviada por Gmail a {gmail_to}: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
