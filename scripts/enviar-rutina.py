#!/usr/bin/env python3
"""Lee rutinas/bloque-actual.md y envia la sesion del dia por Telegram.

Sin dependencias externas (solo biblioteca estandar de Python 3).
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
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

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
        if len(cols) < 7:
            continue
        exercises.append(
            {
                "orden": cols[0],
                "ejercicio": re.sub(r"\*\*(.*?)\*\*", r"\1", cols[1]),
                "series": cols[2],
                "reps": cols[3],
                "rir": cols[4],
                "descanso": cols[5],
                "notas": cols[6],
            }
        )

    if not exercises:
        raise ValueError(f"No se encontraron ejercicios en '{title}'")
    return title, exercises


def format_telegram_message(title: str, exercises: list[dict[str, str]], today_str: str) -> str:
    lines = [
        f"<b>{html.escape(title)}</b>",
        f"<i>{html.escape(today_str)}</i>",
        "",
        "<b>Calentamiento (8-10 min):</b> 3-4 min bici/remo + movilidad + aproximacion.",
        "",
    ]
    for ex in exercises:
        lines.append(
            f"<b>{html.escape(ex['orden'])}. {html.escape(ex['ejercicio'])}</b>\n"
            f"   {html.escape(ex['series'])} x {html.escape(ex['reps'])} | "
            f"{html.escape(ex['rir'])} | Desc: {html.escape(ex['descanso'])}\n"
            f"   <i>{html.escape(ex['notas'])}</i>"
        )
    return "\n".join(lines)


def send_telegram(token: str, chat_id: str, text: str) -> None:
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
                raise RuntimeError(f"Telegram API error: {body}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="Envia la rutina del dia por Telegram.")
    parser.add_argument("--dia", default=os.environ.get("DIA", "").strip(), help='Ej: "Día 1"')
    parser.add_argument("--dry-run", action="store_true", help="Imprime el mensaje sin enviarlo.")
    args = parser.parse_args()

    now_arg = dt.datetime.now(ARG_TZ)
    day_label = args.dia or WEEKDAY_TO_DAY.get(now_arg.weekday())
    if not day_label:
        print(f"Hoy ({now_arg.strftime('%A %Y-%m-%d')}) es dia de descanso. No se envia mensaje.")
        return 0

    markdown_text = RUTINA_PATH.read_text(encoding="utf-8")
    title, exercises = extract_day_section(markdown_text, day_label)
    message = format_telegram_message(title, exercises, now_arg.strftime("%d/%m/%Y"))

    if args.dry_run:
        print(message)
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("Error: faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID.", file=sys.stderr)
        return 1

    send_telegram(token, chat_id, message)
    print(f"Rutina enviada correctamente: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
