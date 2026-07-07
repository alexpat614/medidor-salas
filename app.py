"""
Servidor de Salas - Medidor de Raton
--------------------------------------
API minima para que un grupo de gente comparta ranking semanal de sus
estadisticas (movimiento, scroll, clics). Pensado para desplegar gratis
en Render (u otro servicio compatible con Flask + gunicorn).

Almacenamiento: un unico archivo data.json junto al script. Sencillo
a proposito para un grupo pequeño (no es una base de datos de verdad).

Endpoints:
  POST /api/salas                     Crear una sala nueva
  GET  /api/salas/<codigo>            Info basica de la sala
  POST /api/salas/<codigo>/sync       Enviar tus totales de la semana
  GET  /api/salas/<codigo>/ranking    Ranking de una semana (por defecto: actual)
  GET  /api/salas/<codigo>/historial  Campeones de semanas anteriores
  GET  /api/export?token=...          Backup completo (proteger con token)
  POST /api/import?token=...          Restaurar backup (proteger con token)
"""

import json
import os
import random
import string
import threading
from datetime import date, datetime, timedelta

from flask import Flask, request, jsonify

app = Flask(__name__)

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data.json")
LOCK = threading.Lock()

# Token para /export y /import. Configuralo como variable de entorno
# BACKUP_TOKEN en Render; si no se configura, esos endpoints quedan
# deshabilitados por seguridad.
BACKUP_TOKEN = os.environ.get("BACKUP_TOKEN", "")

# Caracteres para el codigo de sala, evitando confusiones visuales
# (sin O/0, sin I/1/L)
ALFABETO_CODIGO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _cargar():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"salas": {}}
    return {"salas": {}}


def _guardar(data):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def semana_de(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def semana_actual() -> str:
    return semana_de(date.today())


def generar_codigo(data, longitud=6):
    while True:
        codigo = "".join(random.choices(ALFABETO_CODIGO, k=longitud))
        if codigo not in data["salas"]:
            return codigo


def semanas_ordenadas_anteriores(sala):
    """Todas las semanas con datos, excluyendo la semana en curso, mas reciente primero."""
    actual = semana_actual()
    semanas = set()
    for usuario in sala.get("usuarios", {}).values():
        semanas.update(usuario.get("semanas", {}).keys())
    semanas.discard(actual)
    return sorted(semanas, reverse=True)


@app.route("/api/salas", methods=["POST"])
def crear_sala():
    body = request.get_json(force=True, silent=True) or {}
    nombre = (body.get("nombre") or "Sala sin nombre").strip()[:60]
    if not nombre:
        nombre = "Sala sin nombre"
    with LOCK:
        data = _cargar()
        codigo = generar_codigo(data)
        data["salas"][codigo] = {
            "nombre": nombre,
            "creada": datetime.utcnow().isoformat(),
            "usuarios": {},
        }
        _guardar(data)
    return jsonify({"codigo": codigo, "nombre": nombre})


@app.route("/api/salas/<codigo>", methods=["GET"])
def info_sala(codigo):
    codigo = codigo.upper()
    data = _cargar()
    sala = data["salas"].get(codigo)
    if not sala:
        return jsonify({"error": "sala no encontrada"}), 404
    return jsonify({
        "codigo": codigo,
        "nombre": sala["nombre"],
        "num_usuarios": len(sala.get("usuarios", {})),
        "semana_actual": semana_actual(),
    })


@app.route("/api/salas/<codigo>/sync", methods=["POST"])
def sync(codigo):
    codigo = codigo.upper()
    body = request.get_json(force=True, silent=True) or {}
    usuario = (body.get("usuario") or "").strip()[:40]
    if not usuario:
        return jsonify({"error": "falta 'usuario'"}), 400
    try:
        mov_m = float(body.get("mov_m", 0))
        scr_m = float(body.get("scr_m", 0))
        clics = int(body.get("clics", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "valores numericos invalidos"}), 400

    semana = body.get("semana") or semana_actual()

    with LOCK:
        data = _cargar()
        sala = data["salas"].get(codigo)
        if not sala:
            return jsonify({"error": "sala no encontrada"}), 404
        usuarios = sala.setdefault("usuarios", {})
        u = usuarios.setdefault(usuario, {"semanas": {}})
        u["semanas"][semana] = {
            "mov_m": mov_m, "scr_m": scr_m, "clics": clics,
            "actualizado": datetime.utcnow().isoformat(),
        }
        _guardar(data)
        ranking = _ranking_semana(sala, semana)
    return jsonify({"ok": True, "semana": semana, "ranking": ranking})


def _ranking_semana(sala, semana):
    filas = []
    for usuario, datos in sala.get("usuarios", {}).items():
        s = datos.get("semanas", {}).get(semana)
        if s:
            filas.append({
                "usuario": usuario,
                "mov_m": s.get("mov_m", 0),
                "scr_m": s.get("scr_m", 0),
                "clics": s.get("clics", 0),
                "actualizado": s.get("actualizado"),
            })
    return filas


@app.route("/api/salas/<codigo>/ranking", methods=["GET"])
def ranking(codigo):
    codigo = codigo.upper()
    semana = request.args.get("semana") or semana_actual()
    data = _cargar()
    sala = data["salas"].get(codigo)
    if not sala:
        return jsonify({"error": "sala no encontrada"}), 404
    filas = _ranking_semana(sala, semana)
    return jsonify({"semana": semana, "usuarios": filas})


@app.route("/api/salas/<codigo>/historial", methods=["GET"])
def historial(codigo):
    codigo = codigo.upper()
    data = _cargar()
    sala = data["salas"].get(codigo)
    if not sala:
        return jsonify({"error": "sala no encontrada"}), 404

    resultado = []
    for semana in semanas_ordenadas_anteriores(sala):
        filas = _ranking_semana(sala, semana)
        if not filas:
            continue
        campeon_mov = max(filas, key=lambda f: f["mov_m"])
        campeon_scr = max(filas, key=lambda f: f["scr_m"])
        campeon_clics = max(filas, key=lambda f: f["clics"])
        resultado.append({
            "semana": semana,
            "campeon_mov": campeon_mov["usuario"], "valor_mov": campeon_mov["mov_m"],
            "campeon_scr": campeon_scr["usuario"], "valor_scr": campeon_scr["scr_m"],
            "campeon_clics": campeon_clics["usuario"], "valor_clics": campeon_clics["clics"],
        })
    return jsonify({"semanas": resultado})


@app.route("/api/export", methods=["GET"])
def export_data():
    token = request.args.get("token", "")
    if not BACKUP_TOKEN or token != BACKUP_TOKEN:
        return jsonify({"error": "no autorizado"}), 403
    return jsonify(_cargar())


@app.route("/api/import", methods=["POST"])
def import_data():
    token = request.args.get("token", "")
    if not BACKUP_TOKEN or token != BACKUP_TOKEN:
        return jsonify({"error": "no autorizado"}), 403
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict) or "salas" not in body:
        return jsonify({"error": "formato invalido"}), 400
    with LOCK:
        _guardar(body)
    return jsonify({"ok": True})


@app.route("/", methods=["GET"])
def raiz():
    return jsonify({"servicio": "Medidor de Raton - Servidor de Salas", "ok": True})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
