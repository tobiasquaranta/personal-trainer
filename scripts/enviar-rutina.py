#!/usr/bin/env python3
"""Lee rutinas/bloque-actual.md, genera una tarjeta PNG tipo tabla y la envia por Telegram.
Tambien envia un segundo mensaje con una planilla copiable para anotar los pesos.

Dependencia externa unica: Pillow (instalada en GitHub Actions).
Variables de entorno requeridas:
  - TELEGRAM_BOT_TOKEN
  - TELEGRAM_CHAT_ID
Opcionales:
  - DIA: "Día 1", "Día 2", "Día 3", "Día 4" (sobrescribe el dia actual)
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import io
import json
import os
import re
import sys
import textwrap
import urllib.error
import urllib.request
import uuid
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
                "rir": cols[5],
                "descanso": cols[6],
                "notas": cols[7],
            }
        )

    if not exercises:
        raise ValueError(f"No se encontraron ejercicios en '{title}'")
    return title, exercises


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


def render_routine_png(title: str, exercises: list[dict[str, str]], today_str: str) -> bytes:
    # Canvas config (crisp mobile-friendly dark table)
    width = 1280
    pad = 40
    bg_color = (15, 23, 42)         # slate-900
    card_color = (30, 41, 59)       # slate-800
    header_bg = (51, 65, 85)        # slate-700
    row_alt = (23, 33, 52)
    border_color = (71, 85, 105)    # slate-600
    accent = (56, 189, 248)         # sky-400
    text_main = (248, 250, 252)     # slate-50
    text_muted = (148, 163, 184)    # slate-400
    pct_color = (74, 222, 128)      # green-400

    f_title = load_font(34, bold=True)
    f_sub = load_font(20, bold=False)
    f_th = load_font(20, bold=True)
    f_cell_b = load_font(21, bold=True)
    f_cell = load_font(20, bold=False)
    f_note = load_font(18, bold=False)

    # Column widths inside (width - 2*pad = 1200)
    col_x = [pad, pad + 55, pad + 545, pad + 690, pad + 835, pad + 1020, width - pad]
    headers = ["#", "Ejercicio", "Ser x Rep", "% 1RM", "RIR / Int.", "Desc."]

    # Pre-wrap exercises and notes to calculate exact height
    wrapped_rows = []
    for ex in exercises:
        ex_lines = textwrap.wrap(ex["ejercicio"], width=34) or [ex["ejercicio"]]
        row_h = max(62, 24 + len(ex_lines) * 28)
        wrapped_rows.append((ex, ex_lines, row_h))

    wrapped_notes = []
    for ex in exercises:
        note_text = f"{ex['orden']}. {ex['notas']}"
        n_lines = textwrap.wrap(note_text, width=96)
        wrapped_notes.extend(n_lines)

    header_block_h = 120
    table_header_h = 54
    table_body_h = sum(r[2] for r in wrapped_rows)
    notes_block_h = 52 + len(wrapped_notes) * 26 + 24
    total_h = pad + header_block_h + table_header_h + table_body_h + 28 + notes_block_h + pad

    img = Image.new("RGB", (width, total_h), bg_color)
    draw = ImageDraw.Draw(img)

    # Title block
    y = pad
    draw.text((pad, y), title, font=f_title, fill=accent)
    draw.text((pad, y + 48), f"Fecha: {today_str}   |   Calentamiento: 8-10 min (bici/remo + movilidad + aproximacion)", font=f_sub, fill=text_muted)
    y += header_block_h

    # Table container
    table_top = y
    table_bottom = y + table_header_h + table_body_h
    draw.rounded_rectangle([pad, table_top, width - pad, table_bottom], radius=12, fill=card_color, outline=border_color, width=2)

    # Table header row
    draw.rectangle([pad + 2, table_top + 2, width - pad - 2, table_top + table_header_h], fill=header_bg)
    for i, h_text in enumerate(headers):
        draw.text((col_x[i] + 12, table_top + 15), h_text, font=f_th, fill=text_main)
    y += table_header_h

    # Table rows
    for idx, (ex, ex_lines, row_h) in enumerate(wrapped_rows):
        if idx % 2 == 1:
            draw.rectangle([pad + 2, y, width - pad - 2, y + row_h], fill=row_alt)
        draw.line([pad, y, width - pad, y], fill=border_color, width=1)

        mid_y = y + (row_h - 24) // 2
        draw.text((col_x[0] + 16, mid_y), ex["orden"], font=f_cell_b, fill=accent)

        ex_y = y + (row_h - len(ex_lines) * 28) // 2
        for line in ex_lines:
            draw.text((col_x[1] + 12, ex_y), line, font=f_cell_b, fill=text_main)
            ex_y += 28

        draw.text((col_x[2] + 12, mid_y), f"{ex['series']} x {ex['reps']}", font=f_cell, fill=text_main)
        draw.text((col_x[3] + 12, mid_y), ex["pct"], font=f_cell_b, fill=pct_color)
        draw.text((col_x[4] + 12, mid_y), ex["rir"], font=f_cell, fill=text_main)
        draw.text((col_x[5] + 12, mid_y), ex["descanso"], font=f_cell, fill=text_muted)
        y += row_h

    # Notes block
    y += 28
    draw.rounded_rectangle([pad, y, width - pad, y + notes_block_h], radius=12, fill=card_color, outline=border_color, width=1)
    draw.text((pad + 18, y + 14), "Notas tecnicas clave:", font=f_th, fill=accent)
    ny = y + 48
    for n_line in wrapped_notes:
        draw.text((pad + 18, ny), n_line, font=f_note, fill=text_muted)
        ny += 26

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def format_log_template(title: str, exercises: list[dict[str, str]], today_str: str) -> str:
    lines = [
        f"<b>Planilla de registro ({html.escape(today_str)})</b>",
        "Copia, completa tus pesos y pegamelo despues de entrenar:",
        "",
        "<pre>",
        f"Sesion: {title} ({today_str})",
        "Peso corporal (ayunas): __ kg",
        "Rodilla derecha (0-10 molestia): __",
        "",
    ]
    for ex in exercises:
        lines.append(f"{ex['orden']}. {ex['ejercicio']} ({ex['series']}x{ex['reps']} | {ex['pct']})")
        lines.append("   -> __ kg x __ reps | RIR __")
    lines.append("</pre>")
    return "\n".join(lines)


def send_telegram_photo(token: str, chat_id: str, png_bytes: bytes, caption: str) -> None:
    boundary = f"----TelegramBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []

    def add_field(name: str, value: str) -> None:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )

    add_field("chat_id", chat_id)
    add_field("caption", caption[:1024])
    add_field("parse_mode", "HTML")

    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="photo"; filename="rutina.png"\r\n'
        f"Content-Type: image/png\r\n\r\n".encode("utf-8")
        + png_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body_bytes = b"".join(parts)

    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    req = urllib.request.Request(
        url,
        data=body_bytes,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if not body.get("ok"):
                raise RuntimeError(f"Telegram sendPhoto error: {body}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text[:4096],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if not body.get("ok"):
                raise RuntimeError(f"Telegram sendMessage error: {body}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="Envia tarjeta PNG de rutina y planilla por Telegram.")
    parser.add_argument("--dia", default=os.environ.get("DIA", "").strip(), help='Ej: "Día 1"')
    parser.add_argument("--dry-run", action="store_true", help="Guarda rutina-preview.png e imprime planilla.")
    args = parser.parse_args()

    now_arg = dt.datetime.now(ARG_TZ)
    day_label = args.dia or WEEKDAY_TO_DAY.get(now_arg.weekday())
    if not day_label:
        print(f"Hoy ({now_arg.strftime('%A %Y-%m-%d')}) es dia de descanso. No se envia mensaje.")
        return 0

    markdown_text = RUTINA_PATH.read_text(encoding="utf-8")
    title, exercises = extract_day_section(markdown_text, day_label)
    today_str = now_arg.strftime("%d/%m/%Y")

    png_bytes = render_routine_png(title, exercises, today_str)
    log_msg = format_log_template(title, exercises, today_str)

    if args.dry_run:
        Path("rutina-preview.png").write_bytes(png_bytes)
        print("Guardado rutina-preview.png")
        print(log_msg)
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("Error: faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID.", file=sys.stderr)
        return 1

    caption = f"<b>{html.escape(title)}</b> ({html.escape(today_str)})"
    send_telegram_photo(token, chat_id, png_bytes, caption)
    send_telegram_message(token, chat_id, log_msg)
    print(f"Rutina PNG y planilla enviadas correctamente: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
