"""Sesión de Google recordada en el navegador y búsqueda de bases de datos en Google Drive.

- La cookie «eg_sesion» guarda, cifrado con una clave derivada del client_secret (solo en Secrets), el permiso
  de Google (refresh token), el correo/nombre, las últimas bases usadas y la preferencia «abrir siempre la última».
  Por defecto dura hasta cerrar el navegador; con «Recordar 30 días», 30 días. «Salir» la borra y anula el
  permiso en Google. No se guarda nada de alumnos.
- Bases de exámenes: hojas de cálculo del Drive (propias, compartidas y de unidades compartidas) con alguna de las
  pestañas de configuración de la app.
"""
import base64
import hashlib
import json
import time
import urllib.parse

import streamlit as st

COOKIE = "eg_sesion"
DIAS = 30
_SHEET_MIME = "mimeType='application/vnd.google-apps.spreadsheet' and trashed=false"
_FIELDS = "files(id,name,modifiedTime,viewedByMeTime,ownedByMe,owners(displayName),sharingUser(displayName))"


# ── cifrado ──────────────────────────────────────────────────────────────────
def _fernet(cfg: dict):
    from cryptography.fernet import Fernet
    k = hashlib.sha256(("eg-cookie|" + cfg.get("client_secret", "")).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(k))


def _cifrar(cfg: dict, datos: dict) -> str:
    return _fernet(cfg).encrypt(json.dumps(datos, separators=(",", ":")).encode()).decode()


def _descifrar(cfg: dict, txt: str) -> dict | None:
    try:
        return json.loads(_fernet(cfg).decrypt(txt.encode()))
    except Exception:
        return None


# ── cookie ───────────────────────────────────────────────────────────────────
def guardar(cfg: dict):
    """Prepara la cookie con el estado actual (se escribe en el navegador con `render_cookie`)."""
    ss = st.session_state
    tok = ss.get("google_token") or {}
    if not tok.get("refresh_token"):
        return
    datos = {"rt": tok["refresh_token"], "em": ss.get("google_user_email", ""), "nm": ss.get("google_user_name", ""),
             "u": ss.get("_db_usadas", [])[:4], "a": bool(ss.get("_db_auto")), "p": bool(ss.get("_ses_30"))}
    ss["_ck_pend"] = ("set", _cifrar(cfg, datos), datos["p"])


def borrar():
    st.session_state["_ck_pend"] = ("del", "", False)


def render_cookie():
    """Escribe/borra la cookie en el navegador (iframe invisible). Se pinta en CADA ejecución (mismo contenido → el
    navegador no lo repite), para que no se pierda si otra recarga llega antes de que el navegador lo monte."""
    ss = st.session_state
    pend = ss.get("_ck_pend")
    if not pend:
        return
    accion, valor, dura = pend
    if accion == "del":
        attrs = "max-age=0"
    else:
        attrs = f"max-age={DIAS * 86400}" if dura else ""
    js = (f"<script>(function(){{var s=location.protocol==='https:'?';secure':'';"
          f"window.parent.document.cookie='{COOKIE}={valor};path=/;samesite=lax'+s+'{(';' + attrs) if attrs else ''}';}})();</script>")
    import streamlit.components.v1 as components
    with st.container(key="eg_cookie"):
        components.html(js, height=0)


# ── token ────────────────────────────────────────────────────────────────────
def _refrescar(cfg: dict, rt: str) -> dict | None:
    import requests
    try:
        r = requests.post("https://oauth2.googleapis.com/token", timeout=15, data={
            "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
            "refresh_token": rt, "grant_type": "refresh_token"})
    except Exception:
        return None
    if not r.ok:
        return None
    t = r.json()
    t["refresh_token"] = rt
    t["expires_at"] = time.time() + int(t.get("expires_in", 3600))
    return t


def token_al_dia(cfg: dict):
    """Renueva el permiso de Google si caduca en menos de 2 min (antes caducaba a la hora y fallaban los guardados)."""
    ss = st.session_state
    tok = ss.get("google_token")
    if not tok or not tok.get("refresh_token") or tok.get("expires_at", 0) - time.time() > 120:
        return
    nuevo = _refrescar(cfg, tok["refresh_token"])
    if nuevo:
        ss["google_token"] = nuevo


def restaurar(cfg: dict) -> bool:
    """Al abrir la app en una pestaña nueva: entra con la sesión recordada (si la hay). True si ha entrado."""
    ss = st.session_state
    if "google_token" in ss or ss.get("_ck_leida"):
        return False
    ss["_ck_leida"] = True
    try:
        txt = st.context.cookies.get(COOKIE)
    except Exception:
        txt = None
    if not txt:
        return False
    d = _descifrar(cfg, txt)
    tok = _refrescar(cfg, d["rt"]) if d and d.get("rt") else None
    if not tok:                       # permiso anulado en Google o cookie de otra clave
        borrar()
        return False
    ss["google_token"] = tok
    ss["google_user_email"], ss["google_user_name"] = d.get("em", ""), d.get("nm", "")
    ss["_db_usadas"], ss["_db_auto"], ss["_ses_30"] = d.get("u", []), d.get("a", False), d.get("p", False)
    return True


def salir(cfg: dict):
    """Cierra la sesión: anula el permiso en Google, borra la cookie y olvida la cuenta en esta pestaña."""
    ss = st.session_state
    tok = ss.get("google_token") or {}
    t = tok.get("refresh_token") or tok.get("access_token")
    if t:
        try:
            import requests
            requests.post("https://oauth2.googleapis.com/revoke", params={"token": t}, timeout=10)
        except Exception:
            pass
    borrar()
    for k in ("google_token", "google_user_email", "google_user_name", "_gsheets_url", "_gsheets_title",
              "_recent_sheets", "_db_usadas", "_db_auto", "_ses_30", "_drive_cand", "_es_db", "_drive_busq"):
        ss.pop(k, None)


def anotar_usada(cfg: dict, sid: str, nombre: str):
    ss = st.session_state
    u = [x for x in ss.get("_db_usadas", []) if x.get("id") != sid]
    ss["_db_usadas"] = ([{"id": sid, "n": nombre}] + u)[:4]
    guardar(cfg)


# ── Google Drive ─────────────────────────────────────────────────────────────
def _drive(tok: str, **params) -> list | None:
    import requests
    p = {"pageSize": 30, "fields": _FIELDS, "corpora": "allDrives",
         "includeItemsFromAllDrives": "true", "supportsAllDrives": "true"}
    p.update(params)
    try:
        r = requests.get("https://www.googleapis.com/drive/v3/files", params=p,
                         headers={"Authorization": f"Bearer {tok}"}, timeout=15)
    except Exception as e:
        st.session_state["_drive_err"] = str(e)[:200]
        return None
    if r.status_code != 200:
        st.session_state["_drive_err"] = f"{r.status_code}: {r.text[:200]}"
        return None
    st.session_state.pop("_drive_err", None)
    return r.json().get("files", [])


def _marcar_db(tok: str, files: list):
    """Comprueba (en paralelo, una vez por sesión) qué hojas tienen pestañas de una base de exámenes."""
    import requests
    from concurrent.futures import ThreadPoolExecutor
    import examen_lib_latex as lib
    ss = st.session_state
    cache = ss.setdefault("_es_db", {})
    pend = [f["id"] for f in files if f["id"] not in cache]

    def mira(fid):
        try:
            r = requests.get(f"https://sheets.googleapis.com/v4/spreadsheets/{fid}",
                             params={"fields": "sheets.properties.title"},
                             headers={"Authorization": f"Bearer {tok}"}, timeout=15)
            if not r.ok:
                return fid, False
            tits = {s["properties"]["title"] for s in r.json().get("sheets", [])}
            return fid, bool(tits & lib.CFG_SHEETS)
        except Exception:
            return fid, False

    if pend:
        with ThreadPoolExecutor(max_workers=10) as ex:
            for fid, ok in ex.map(mira, pend):
                cache[fid] = ok
    for f in files:
        f["db"] = cache.get(f["id"], False)
    return files


def candidatas() -> list | None:
    """Hojas recientes (las que has abierto y las que otros han modificado), marcadas con «db». Caché de 5 min."""
    ss = st.session_state
    tok = (ss.get("google_token") or {}).get("access_token")
    if not tok:
        return None
    c = ss.get("_drive_cand")
    if c and time.time() - c[0] < 300:
        return c[1]
    a = _drive(tok, q=_SHEET_MIME, orderBy="viewedByMeTime desc")
    b = _drive(tok, q=_SHEET_MIME, orderBy="modifiedTime desc")
    if a is None and b is None:
        return None
    vistos, files = set(), []
    for f in (a or []) + (b or []):
        if f["id"] not in vistos:
            vistos.add(f["id"])
            files.append(f)
    files = _marcar_db(tok, files)
    files.sort(key=lambda f: max(f.get("viewedByMeTime", ""), f.get("modifiedTime", "")), reverse=True)
    ss["_drive_cand"] = (time.time(), files)
    return files


def buscar(texto: str) -> list | None:
    ss = st.session_state
    tok = (ss.get("google_token") or {}).get("access_token")
    texto = (texto or "").strip()
    if not tok or not texto:
        return []
    c = ss.get("_drive_busq")
    if c and c[0] == texto and time.time() - c[1] < 300:
        return c[2]
    t = texto.replace("\\", "\\\\").replace("'", "\\'")
    files = _drive(tok, q=f"{_SHEET_MIME} and name contains '{t}'", orderBy="modifiedTime desc", pageSize=20)
    if files is None:
        return None
    files = _marcar_db(tok, files)
    ss["_drive_busq"] = (texto, time.time(), files)
    return files


def de_quien(f: dict) -> str:
    if f.get("ownedByMe"):
        return "Tuya"
    q = (f.get("sharingUser") or {}).get("displayName") or ((f.get("owners") or [{}])[0].get("displayName", ""))
    return f"Compartida por {q}" if q else "Compartida contigo"
