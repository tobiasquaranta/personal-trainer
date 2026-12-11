#!/usr/bin/env python3
"""Lee rutinas/bloque-actual.md, genera la planilla web interactiva (site/index.html)
y envia una notificacion por Gmail con un boton directo para abrirla en Chrome/Safari.

Sin dependencias externas (solo biblioteca estandar de Python).
Variables de entorno requeridas para enviar mail:
  - GMAIL_USER
  - GMAIL_APP_PASSWORD
Opcionales:
  - GMAIL_TO        (destinatario; por defecto GMAIL_USER)
  - PAGES_URL       (URL de GitHub Pages, por defecto https://tobiasquaranta.github.io/personal-trainer/)
  - DIA             ("Día 1", "Día 2", "Día 3", "Día 4" para sobrescribir el dia actual)
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import smtplib
import ssl
import sys
import unicodedata
import urllib.parse
from email.message import EmailMessage
from pathlib import Path

ARG_TZ = dt.timezone(dt.timedelta(hours=-3))
DEFAULT_PAGES_URL = "https://tobiasquaranta.github.io/personal-trainer/"

WEEKDAY_TO_DAY = {
    0: "Día 1",  # Lunes
    1: "Día 2",  # Martes
    3: "Día 3",  # Jueves
    4: "Día 4",  # Viernes
}

ROOT_DIR = Path(__file__).resolve().parent.parent
RUTINA_PATH = ROOT_DIR / "rutinas" / "bloque-actual.md"
STICKMEN_DIR = ROOT_DIR / "assets" / "stickmen"
STICKMEN_MANIFEST_PATH = STICKMEN_DIR / "manifest.json"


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


def normalize_exercise_name(name: str) -> str:
    """Minusculas, sin tildes y espacios colapsados para matcheo deterministico."""
    decomposed = unicodedata.normalize("NFKD", name)
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", no_accents).strip().lower()


def load_stickmen_manifest() -> dict:
    if not STICKMEN_MANIFEST_PATH.is_file():
        raise FileNotFoundError(
            f"No se encontro el manifiesto de stickmen en {STICKMEN_MANIFEST_PATH}"
        )
    return json.loads(STICKMEN_MANIFEST_PATH.read_text(encoding="utf-8"))


def classify_icon(exercise_name: str, manifest: dict | None = None) -> str:
    """Resuelve el slug del stickman desde assets/stickmen/manifest.json.

    Primero busca coincidencia exacta por nombre normalizado y luego reglas ordenadas.
    Si un ejercicio no tiene icono asignado, falla explicitamente en lugar de mostrar
    un dibujo equivocado.
    """
    data = manifest if manifest is not None else load_stickmen_manifest()
    norm = normalize_exercise_name(exercise_name)

    exact = data.get("exact", {})
    if norm in exact:
        return exact[norm]

    for rule in data.get("rules", []):
        match_all = rule.get("match_all")
        match_any = rule.get("match_any")
        if match_all and all(k in norm for k in match_all):
            return rule["icon"]
        if match_any and any(k in norm for k in match_any):
            return rule["icon"]

    raise ValueError(
        f"Sin stickman asignado para '{exercise_name}' (normalizado: '{norm}'). "
        f"Agregalo en {STICKMEN_MANIFEST_PATH} y su SVG en {STICKMEN_DIR}."
    )


def svg_icon_html(slug: str) -> str:
    svg_path = STICKMEN_DIR / f"{slug}.svg"
    if not svg_path.is_file():
        raise FileNotFoundError(f"Falta el archivo SVG del stickman: {svg_path}")
    return svg_path.read_text(encoding="utf-8").strip()


def validate_all_routine_icons(markdown_text: str) -> list[tuple[str, str, str]]:
    """Valida que todos los ejercicios de todos los dias tengan stickman y archivo SVG."""
    manifest = load_stickmen_manifest()
    results: list[tuple[str, str, str]] = []
    for day_label in WEEKDAY_TO_DAY.values():
        _, exercises = extract_day_section(markdown_text, day_label)
        for ex in exercises:
            slug = classify_icon(ex["ejercicio"], manifest)
            svg_icon_html(slug)  # Verifica que el .svg exista en disco
            results.append((day_label, ex["ejercicio"], slug))
    return results


def build_interactive_html(title: str, exercises: list[dict[str, str]], today_str: str) -> str:
    """Genera la web interactiva de la rutina del dia (Carbon + Rojo + Stickman + % 1RM por serie + autoguardado)."""
    manifest = load_stickmen_manifest()
    ex_payload = []
    cards_html_parts: list[str] = []

    for idx, ex in enumerate(exercises):
        num_sets = parse_series_count(ex["series"])
        set_pcts = compute_set_percentages(ex["pct"], num_sets)
        yt_query = urllib.parse.quote_plus(f"{ex['ejercicio']} tecnica gym")
        yt_url = f"https://www.youtube.com/results?search_query={yt_query}"
        icon_slug = classify_icon(ex["ejercicio"], manifest)

        ex_payload.append(
            {
                "orden": ex["orden"],
                "ejercicio": ex["ejercicio"],
                "series": num_sets,
                "reps": ex["reps"],
                "set_pcts": set_pcts,
            }
        )

        set_rows = []
        for s in range(num_sets):
            target_pct = html.escape(set_pcts[s])
            reps_ph = html.escape(f"reps ({ex['reps']})")
            set_rows.append(
                f"""          <div class="set-row">
            <span class="set-label">Serie {s + 1}</span>
            <span class="pct-pill">{target_pct}</span>
            <input data-key="ex-{idx}-s-{s}-kg" data-ex="{idx}" data-set="{s}" data-f="kg" type="text" inputmode="decimal" placeholder="kg" />
            <input data-key="ex-{idx}-s-{s}-reps" data-ex="{idx}" data-set="{s}" data-f="reps" type="text" inputmode="numeric" placeholder="{reps_ph}" />
          </div>"""
            )

        notas_part = f'<div class="note">{html.escape(ex["notas"])}</div>' if ex["notas"] else ""
        cards_html_parts.append(
            f"""      <div class="card">
        <div class="ex-top">
          <div class="icon-box" title="{html.escape(icon_slug)}">{svg_icon_html(icon_slug)}</div>
          <div class="ex-info">
            <div class="ex-head">
              <div class="ex-title"><span>{html.escape(ex['orden'])}.</span> {html.escape(ex['ejercicio'])}</div>
              <a class="yt" href="{yt_url}" target="_blank" rel="noopener">YouTube ↗</a>
            </div>
            <div class="pills">
              <span class="pill">{num_sets} x {html.escape(ex['reps'])}</span>
              <span class="pill pill-red">% 1RM: {html.escape(ex['pct'])}</span>
              <span class="pill pill-muted">Desc: {html.escape(ex['descanso'])}</span>
            </div>
            {notas_part}
          </div>
        </div>
{chr(10).join(set_rows)}
      </div>"""
        )

    ex_json = json.dumps(ex_payload, ensure_ascii=False)
    safe_title = html.escape(title)
    safe_date = html.escape(today_str)
    static_cards_html = "\n".join(cards_html_parts)
    storage_key = f"rutina-{today_str}"

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} — {safe_date}</title>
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
    .wrap {{ max-width: 720px; margin: 0 auto; padding-bottom: 32px; }}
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
    h1 {{ font-size: 20px; margin: 0 0 6px; }}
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
      font-size: 15px;
    }}
    input:focus {{ outline: none; border-color: var(--accent); }}
    .ex-top {{ display: flex; gap: 12px; align-items: flex-start; margin-bottom: 12px; }}
    .icon-box {{ background: var(--card2); border-radius: 10px; padding: 4px; flex-shrink: 0; }}
    .ex-info {{ flex: 1; min-width: 0; }}
    .ex-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 6px; }}
    .ex-title {{ font-size: 15px; font-weight: 700; }}
    .ex-title span {{ color: var(--accent); }}
    .yt {{ color: var(--red-light); font-size: 12px; text-decoration: none; white-space: nowrap; }}
    .pills {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }}
    .pill {{ font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 6px; background: var(--card2); color: var(--text); }}
    .pill-red {{ background: var(--accent-soft); color: var(--red-light); }}
    .pill-muted {{ color: var(--muted); }}
    .note {{ font-size: 12px; color: var(--muted); }}
    .set-row {{
      display: grid;
      grid-template-columns: 58px 56px 1fr 1fr;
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
      padding: 6px 4px;
      border-radius: 6px;
    }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }}
    button {{
      border: none;
      border-radius: 10px;
      padding: 13px 16px;
      font-size: 15px;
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
    <div class="badge">BLOQUE 1 · {safe_date}</div>
    <h1>{safe_title}</h1>
    <p class="sub">Calentamiento: 8-10 min (bici/remo + movilidad + aproximación). Tus datos se guardan solos en el celu mientras entrenás.</p>

    <div class="card">
      <div class="grid2">
        <div>
          <label for="peso">Peso corporal en ayunas (kg)</label>
          <input id="peso" data-key="peso" type="text" inputmode="decimal" placeholder="Ej: 93.5" />
        </div>
        <div>
          <label for="rodilla">Molestia rodilla derecha (0-10)</label>
          <input id="rodilla" data-key="rodilla" type="number" inputmode="numeric" min="0" max="10" placeholder="0" />
        </div>
      </div>
    </div>

    <div id="exercises">
{static_cards_html}
    </div>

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
    const STORAGE_KEY = {json.dumps(storage_key, ensure_ascii=False)};

    // Restaurar y autoguardar en localStorage
    (function initStorage() {{
      try {{
        const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{{}}");
        document.querySelectorAll("input[data-key]").forEach(inp => {{
          if (saved[inp.dataset.key] !== undefined) inp.value = saved[inp.dataset.key];
          inp.addEventListener("input", () => {{
            saved[inp.dataset.key] = inp.value;
            localStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
          }});
        }});
      }} catch (e) {{}}
    }})();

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
          const pct = ex.set_pcts[s] || "";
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


def send_gmail_notification(
    gmail_user: str,
    gmail_app_password: str,
    to_email: str,
    title: str,
    today_str: str,
    pages_url: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = f"🏋️ {title} ({today_str})"
    msg["From"] = gmail_user
    msg["To"] = to_email

    msg.set_content(f"{title} ({today_str})\n\nAbrí tu rutina interactiva acá: {pages_url}")

    msg.add_alternative(
        f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#121010;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#121010;padding:24px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:480px;background:#1d1818;border:1px solid #382b2b;border-left:4px solid #ef4444;border-radius:14px;padding:24px;">
          <tr>
            <td>
              <div style="display:inline-block;background:#451a1a;color:#ef4444;font-size:11px;font-weight:700;letter-spacing:0.06em;padding:4px 10px;border-radius:999px;margin-bottom:10px;">
                RUTINA DE HOY · {html.escape(today_str)}
              </div>
              <h1 style="margin:0 0 10px;font-size:20px;color:#fafaf9;line-height:1.3;">
                {html.escape(title)}
              </h1>
              <p style="margin:0 0 22px;font-size:14px;color:#a8a29e;line-height:1.5;">
                Tocá el botón para abrir la planilla en tu navegador, ver los ejercicios con % 1RM por serie y anotar tus pesos.
              </p>
              <a href="{html.escape(pages_url)}" style="display:block;text-align:center;background:#ef4444;color:#ffffff;text-decoration:none;font-weight:700;font-size:15px;padding:14px 20px;border-radius:10px;">
                Abrir planilla de hoy →
              </a>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>""",
        subtype="html",
    )

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=30) as server:
        server.login(gmail_user, gmail_app_password)
        server.send_message(msg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera planilla web de rutina y envia notificacion por Gmail.")
    parser.add_argument("--dia", default=os.environ.get("DIA", "").strip(), help='Ej: "Día 1"')
    parser.add_argument("--output", default="site/index.html", help="Ruta de salida del HTML generado.")
    parser.add_argument("--only-build", action="store_true", help="Solo genera el HTML sin enviar mail.")
    parser.add_argument("--only-email", action="store_true", help="Solo envia el mail sin regenerar HTML.")
    parser.add_argument("--validate-icons", action="store_true", help="Valida que todos los ejercicios tengan stickman SVG.")
    args = parser.parse_args()

    markdown_text = RUTINA_PATH.read_text(encoding="utf-8")
    if args.validate_icons:
        mappings = validate_all_routine_icons(markdown_text)
        for day_lbl, ex_name, slug in mappings:
            print(f"[{day_lbl}] {ex_name} -> {slug}.svg")
        print(f"OK: {len(mappings)} ejercicios validados con stickman SVG.")
        return 0

    now_arg = dt.datetime.now(ARG_TZ)
    day_label = args.dia or WEEKDAY_TO_DAY.get(now_arg.weekday())
    if not day_label:
        print(f"Hoy ({now_arg.strftime('%A %Y-%m-%d')}) es dia de descanso. No se envia mail.")
        return 0

    title, exercises = extract_day_section(markdown_text, day_label)
    today_str = now_arg.strftime("%d/%m/%Y")

    if not args.only_email:
        html_page = build_interactive_html(title, exercises, today_str)
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html_page, encoding="utf-8")
        print(f"Planilla generada en {out_path}")

    if args.only_build:
        return 0

    gmail_user = os.environ.get("GMAIL_USER", "").strip()
    gmail_app_password = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    gmail_to = os.environ.get("GMAIL_TO", "").strip() or gmail_user
    base_url = os.environ.get("PAGES_URL", "").strip() or DEFAULT_PAGES_URL
    cache_bust = now_arg.strftime("%Y%m%d%H%M")
    pages_url = f"{base_url.rstrip('/')}/?v={cache_bust}"

    if not gmail_user or not gmail_app_password:
        print("Error: faltan GMAIL_USER o GMAIL_APP_PASSWORD.", file=sys.stderr)
        return 1

    send_gmail_notification(
        gmail_user=gmail_user,
        gmail_app_password=gmail_app_password,
        to_email=gmail_to,
        title=title,
        today_str=today_str,
        pages_url=pages_url,
    )
    print(f"Notificacion enviada por Gmail a {gmail_to}: {title} -> {pages_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
