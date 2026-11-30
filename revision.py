"""Revisión del examen entre profesores: conversaciones por pregunta (o por parte de la pregunta).

Almacenamiento: hoja «Rev_Comentarios» de la base de datos, una fila por evento (comentario, respuesta,
voto, cierre, reapertura, pregunta vista). Solo se AÑADEN filas, nunca se reescribe la hoja: varios
profesores pueden comentar a la vez sin pisarse. En Google Sheets la hoja no se descarga al conectar;
se lee al abrir una revisión y se refresca cada pocos segundos. Ningún dato de alumnos.

El examen en revisión es una fila de An_Examenes con Estado «En revisión»; los datos de la revisión
(autor, invitados, fecha límite, mensaje…) van en Contenido["revision"].
"""
import datetime
import json
import os as _os_mt
import time
import urllib.parse
import uuid

import pandas as pd
import streamlit as st

import analisis_lib as A

SHEET = "Rev_Comentarios"
COLS = ["ID_Examen", "Vuelta", "ID_Hilo", "ID_Msg", "Padre", "Tipo", "Pregunta", "Sobre", "Texto",
        "Autor", "Nombre", "Fecha", "Valor"]
RESOLUCIONES = ["Aplicado", "Se mantiene", "Descartado"]
TTL = 8          # segundos entre lecturas de Google


# ── identidad ─────────────────────────────────────────────────────────────────
def yo() -> str:
    return str(st.session_state.get("google_user_email", "") or "").lower()


def mi_nombre() -> str:
    n = st.session_state.get("google_user_name") or ""
    return n or (yo().split("@")[0].replace(".", " ").title() if yo() else "Profesor")


def iniciales(nombre: str) -> str:
    p = [x for x in str(nombre).split() if x]
    return ((p[0][0] + (p[1][0] if len(p) > 1 else "")) if p else "?").upper()


def color(email: str) -> str:
    pal = ["#7a4fb5", "#1e7a6b", "#b5542a", "#1d4a94", "#a3261a", "#4a6b1e", "#8a3f74", "#2a6fb5"]
    return pal[sum(map(ord, str(email))) % len(pal)]


# ── almacenamiento ────────────────────────────────────────────────────────────
def _ws(crear: bool = True):
    """Hoja de Google (gspread) o None si la base de datos no es un Google Sheet."""
    ss = st.session_state
    sid, tok = ss.get("_gsheets_id"), ss.get("google_token")
    if not sid or not tok:
        return None
    import gspread
    from google.oauth2.credentials import Credentials
    gc = gspread.authorize(Credentials(token=tok.get("access_token"),
                                       scopes=["https://www.googleapis.com/auth/spreadsheets"]))
    sh = gc.open_by_key(sid)
    try:
        return sh.worksheet(SHEET)
    except gspread.exceptions.WorksheetNotFound:
        if not crear:
            return False
        ws = sh.add_worksheet(title=SHEET, rows=1000, cols=len(COLS))
        ws.append_row(COLS, value_input_option="RAW")
        return ws


def leer(forzar: bool = False) -> pd.DataFrame:
    """Todos los eventos de revisión (de Google, con caché corta; o del Excel en memoria)."""
    ss = st.session_state
    c = ss.get("_rev_cache")
    if c and not forzar and time.time() - c[0] < TTL:
        return c[1]
    df = None
    try:
        ws = _ws(crear=False)
        if ws:
            df = pd.DataFrame(ws.get_all_records(numericise_ignore=["all"]))
        elif ws is False:
            df = pd.DataFrame(columns=COLS)
    except Exception as e:
        st.caption(f"No se han podido leer los comentarios de Google: {e}")
    if df is None:
        df = (ss.get("excel_dfs") or {}).get(SHEET)
        df = df.copy() if df is not None else pd.DataFrame(columns=COLS)
    for k in COLS:
        if k not in df.columns:
            df[k] = ""
    df = df[COLS].fillna("").astype(str)
    ss["_rev_cache"] = (time.time(), df)
    return df


def agregar(filas: list):
    """Añade eventos (dicts) sin reescribir nada."""
    ss = st.session_state
    ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for f in filas:
        f = {**{k: "" for k in COLS}, "Autor": yo(), "Nombre": mi_nombre(), "Fecha": ahora,
             "ID_Msg": uuid.uuid4().hex[:10], **f}
        rows.append([str(f.get(k, "")) for k in COLS])
    ws = _ws()
    if ws:
        ws.append_rows(rows, value_input_option="RAW")
    else:       # Excel local o subido: en memoria (y en disco si es local)
        dfs = ss.excel_dfs
        old = dfs.get(SHEET)
        dfs[SHEET] = pd.concat([old if old is not None else pd.DataFrame(columns=COLS),
                                pd.DataFrame(rows, columns=COLS)], ignore_index=True)
        if ss.get("excel_path"):
            import examen_lib_latex as lib
            lib.guardar_excel_local(ss.excel_path, dfs)
    c = ss.get("_rev_cache")
    base = c[1] if c else pd.DataFrame(columns=COLS)
    ss["_rev_cache"] = (time.time(), pd.concat([base, pd.DataFrame(rows, columns=COLS)], ignore_index=True))


# ── exámenes en revisión ─────────────────────────────────────────────────────
def en_revision() -> pd.DataFrame:
    exs = A.get_examenes(st.session_state.get("excel_dfs") or {})
    return exs[exs["Estado"] == "En revisión"]


def meta(row) -> dict:
    return A._j(row.get("Contenido", ""), {}).get("revision", {}) if row is not None else {}


def fila_examen(id_examen: str):
    exs = A.get_examenes(st.session_state.get("excel_dfs") or {})
    r = exs[exs["ID_Examen"] == id_examen]
    return r.iloc[0].to_dict() if not r.empty else None


def enviar(nombre: str, contenido: dict, invitados: list, fecha_limite: str, mensaje: str, vb: str = "opcional"):
    """Crea (o renueva) la fila del examen en revisión."""
    from app_utils import guardar_hojas
    ss = st.session_state
    c = dict(contenido)
    previa = meta(fila_examen(nombre))
    c["revision"] = {"autor": yo(), "autor_nombre": mi_nombre(), "invitados": invitados, "limite": fecha_limite,
                     "mensaje": mensaje, "vb": vb, "vuelta": int(previa.get("vuelta", 0) or 0) + 1,
                     "enviado": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
    cfg = c.get("cfg") or {}
    import examen_estado as E
    fila = {"ID_Examen": nombre, "Curso": A.curso_academico(), "Convocatoria": cfg.get("tipo", ""), "Nombre": nombre,
            "Fecha": E.fecha_iso(cfg.get("fecha", "")), "N_Preguntas": str(len(c.get("test") or [])),
            "N_Modelos": str(cfg.get("vers", "")), "Origen": "Generador", "Estado": "En revisión",
            "Contenido": json.dumps(c, ensure_ascii=False, default=str), "Usuario": yo(),
            "Actualizado": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
    A.upsert_examen(ss.excel_dfs, fila)
    guardar_hojas([A.SHEET_EXAMENES])
    return c["revision"]


def terminar(nombre: str):
    from app_utils import guardar_hojas
    r = fila_examen(nombre)
    if not r:
        return
    r["Estado"] = "Revisado"
    A.upsert_examen(st.session_state.excel_dfs, r)
    guardar_hojas([A.SHEET_EXAMENES])


def compartida_con() -> list:
    """[(email, nombre)] de con quién está compartida la base de datos (Drive). Vacío si no se puede saber."""
    ss = st.session_state
    sid, tok = ss.get("_gsheets_id"), (ss.get("google_token") or {}).get("access_token")
    if not sid or not tok:
        return []
    c = ss.get("_rev_compartida")
    if c and c[0] == sid:
        return c[1]
    import requests
    try:
        r = requests.get(f"https://www.googleapis.com/drive/v3/files/{sid}/permissions",
                         params={"fields": "permissions(emailAddress,displayName,type)", "supportsAllDrives": "true"},
                         headers={"Authorization": f"Bearer {tok}"}, timeout=10)
        out = [(p["emailAddress"].lower(), p.get("displayName") or p["emailAddress"])
               for p in (r.json().get("permissions") or []) if p.get("type") == "user" and p.get("emailAddress")]
    except Exception:
        out = []
    ss["_rev_compartida"] = (sid, out)
    return out


def enlace(id_examen: str) -> str:
    """Enlace directo a la revisión (abre la app, conecta la base de datos y va al examen)."""
    base = ""
    try:
        u = urllib.parse.urlparse(str(st.context.url))
        base = f"{u.scheme}://{u.netloc}"
    except Exception:
        pass
    if not base:
        try:
            u = urllib.parse.urlparse(st.secrets["GOOGLE_OAUTH"]["redirect_uri"])
            base = f"{u.scheme}://{u.netloc}"
        except Exception:
            base = ""
    q = {"rev": id_examen}
    if st.session_state.get("_gsheets_id"):
        q["db"] = st.session_state["_gsheets_id"]
    return f"{base}/Examenes?" + urllib.parse.urlencode(q)


def mailto(para: list, asunto: str, cuerpo: str) -> str:
    return ("mailto:" + ",".join(para) + "?" +
            urllib.parse.urlencode({"subject": asunto, "body": cuerpo}, quote_via=urllib.parse.quote))


# ── hilos ─────────────────────────────────────────────────────────────────────
def eventos(id_examen: str) -> pd.DataFrame:
    df = leer()
    return df[df["ID_Examen"] == id_examen]


def hilos(ev: pd.DataFrame, pregunta: str | None = None) -> list:
    """Hilos (con mensajes, votos y estado) de una pregunta (o de todo el examen si pregunta es None)."""
    out = []
    raices = ev[ev["Tipo"] == "comentario"]
    if pregunta is not None:
        raices = raices[raices["Pregunta"] == pregunta]
    for _, r in raices.sort_values("Fecha").iterrows():
        h = ev[ev["ID_Hilo"] == r["ID_Hilo"]]
        msgs = [r.to_dict()] + h[h["Tipo"] == "respuesta"].sort_values("Fecha").to_dict("records")
        votos = {}
        for _, v in h[h["Tipo"] == "voto"].sort_values("Fecha").iterrows():
            votos.setdefault(v["Padre"], {})[v["Autor"]] = v["Valor"]     # el último voto de cada uno cuenta
        est = h[h["Tipo"].isin(["cierre", "reabrir"])].sort_values("Fecha")
        cierre = est.iloc[-1].to_dict() if not est.empty and est.iloc[-1]["Tipo"] == "cierre" else None
        out.append({"id": r["ID_Hilo"], "pregunta": r["Pregunta"], "sobre": r["Sobre"], "msgs": msgs,
                    "votos": votos, "cierre": cierre, "ultima": h["Fecha"].max() if not h.empty else r["Fecha"]})
    return out


def resumen(ev: pd.DataFrame) -> dict:
    """{pregunta: (abiertos, total)} para los globos del mapa."""
    out = {}
    for h in hilos(ev):
        a, t = out.get(h["pregunta"], (0, 0))
        out[h["pregunta"]] = (a + (0 if h["cierre"] else 1), t + 1)
    return out


def vistas(ev: pd.DataFrame) -> dict:
    """{email: n preguntas vistas}."""
    v = ev[ev["Tipo"] == "visto"]
    return v.groupby("Autor")["Pregunta"].nunique().to_dict() if not v.empty else {}


def marcar_visto(id_examen: str, pregunta: str):
    k = f"_rev_visto_{id_examen}"
    hechas = st.session_state.setdefault(k, None)
    if hechas is None:
        ev = eventos(id_examen)
        hechas = set(ev[(ev["Tipo"] == "visto") & (ev["Autor"] == yo())]["Pregunta"])
        st.session_state[k] = hechas
    if pregunta not in hechas:
        hechas.add(pregunta)
        try:
            agregar([{"ID_Examen": id_examen, "Tipo": "visto", "Pregunta": pregunta}])
        except Exception:
            pass


def hace(fecha: str) -> str:
    try:
        d = datetime.datetime.strptime(str(fecha)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return str(fecha)[:16]
    s = (datetime.datetime.now() - d).total_seconds()
    if s < 90:
        return "ahora"
    if s < 3600:
        return f"hace {int(s // 60)} min"
    if s < 86400:
        return f"hace {int(s // 3600)} h"
    if s < 7 * 86400:
        return f"hace {int(s // 86400)} día{'s' if s >= 2 * 86400 else ''}"
    return d.strftime("%d-%m-%Y")


def _msg_html(m: dict, sub: bool, votos: dict) -> str:
    vs = votos.get(m["ID_Msg"], {})
    a, c = sum(1 for x in vs.values() if x == "+"), sum(1 for x in vs.values() if x == "-")
    pos = " · ".join(x for x in ([f"{a} de acuerdo"] if a else []) + ([f"{c} en contra"] if c else []))
    return (f"<div class='rv-m{' sub' if sub else ''}'><span class='rv-av' style='background:{color(m['Autor'])}'>"
            f"{iniciales(m['Nombre'])}</span><div><div class='rv-h'><b>{m['Nombre']}</b> · {hace(m['Fecha'])}"
            f"{f' · <span class=rv-pos>{pos}</span>' if pos else ''}</div>"
            f"<div class='rv-t'>{str(m['Texto']).replace(chr(10), '<br>')}</div></div></div>")


def ui_hilos(id_examen: str, pregunta: str, opciones_sobre: dict, es_autor: bool, k: str, nuevo: bool = True):
    """Conversaciones de una pregunta (o del examen en general) y el formulario para comentar."""
    ev = eventos(id_examen)
    hs = hilos(ev, pregunta)
    for h in hs:
        cerrado = h["cierre"] is not None
        with st.container(border=True, key=f"rvh_{'c' if cerrado else 'a'}_{h['id']}"):
            st.markdown(f"<div class='rv-sobre'><span><b>Sobre:</b> {opciones_sobre.get(h['sobre'], h['sobre'])}</span>"
                        f"<span class='tag tag-{'f' if cerrado else 'w'}'>{('cerrada · ' + h['cierre']['Valor'].lower()) if cerrado else 'abierta'}</span></div>",
                        unsafe_allow_html=True)
            for i, m in enumerate(h["msgs"]):
                st.markdown(_msg_html(m, i > 0, h["votos"]), unsafe_allow_html=True)
                mi = h["votos"].get(m["ID_Msg"], {}).get(yo())
                with st.container(horizontal=True, gap="small", key=f"rvb_{k}_{m['ID_Msg']}"):
                    if st.button("✓ De acuerdo", key=f"rv_si_{k}_{m['ID_Msg']}", type="primary" if mi == "+" else "tertiary"):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Padre": m["ID_Msg"], "Tipo": "voto",
                                  "Pregunta": pregunta, "Valor": "" if mi == "+" else "+"}])
                        st.rerun()
                    if st.button("✗ En contra", key=f"rv_no_{k}_{m['ID_Msg']}", type="primary" if mi == "-" else "tertiary"):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Padre": m["ID_Msg"], "Tipo": "voto",
                                  "Pregunta": pregunta, "Valor": "" if mi == "-" else "-"}])
                        st.rerun()
            if cerrado:
                nota = str(h["cierre"].get("Texto", "")).strip()
                st.markdown(f"<div class='rv-cierre'>✓ {h['cierre']['Nombre']} la cerró: <b>{h['cierre']['Valor']}</b>"
                            f"{' · «' + nota + '»' if nota else ''} · {hace(h['cierre']['Fecha'])}</div>", unsafe_allow_html=True)
            with st.container(horizontal=True, gap="small", key=f"rvacc_{k}_{h['id']}"):
                with st.popover("Responder"):
                    t = st.text_area("Tu respuesta", key=f"rv_rt_{k}_{h['id']}", height=90)
                    if st.button("Enviar respuesta", type="primary", key=f"rv_rs_{k}_{h['id']}", disabled=not t.strip()):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Padre": h["id"], "Tipo": "respuesta",
                                  "Pregunta": pregunta, "Sobre": h["sobre"], "Texto": t.strip()}])
                        st.session_state.pop(f"rv_rt_{k}_{h['id']}", None)
                        st.rerun()
                if cerrado:
                    if st.button("Reabrir", key=f"rv_ra_{k}_{h['id']}", type="tertiary"):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Tipo": "reabrir", "Pregunta": pregunta}])
                        st.rerun()
                elif es_autor:
                    with st.popover("Cerrar la conversación"):
                        res = st.radio("Resultado", RESOLUCIONES, key=f"rv_cr_{k}_{h['id']}", horizontal=True)
                        nota = st.text_input("Nota (opcional)", key=f"rv_cn_{k}_{h['id']}",
                                             placeholder="ej.: cambiada la opción c)")
                        if st.button("Cerrar", type="primary", key=f"rv_cc_{k}_{h['id']}"):
                            agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Tipo": "cierre", "Pregunta": pregunta,
                                      "Valor": res, "Texto": nota.strip()}])
                            st.rerun()
    if nuevo:
        with st.container(border=True, key=f"rv_nuevo_{k}"):
            c1, c2 = st.columns([1.3, 3], vertical_alignment="bottom")
            sobre = c1.selectbox("Sobre", list(opciones_sobre), format_func=opciones_sobre.get, key=f"rv_ns_{k}")
            t = c2.text_area("Nuevo comentario", key=f"rv_nt_{k}", height=68, placeholder="Escribe tu comentario…")
            if st.button("Comentar", type="primary", key=f"rv_nc_{k}", disabled=not t.strip()):
                agregar([{"ID_Examen": id_examen, "ID_Hilo": "h" + uuid.uuid4().hex[:9], "Tipo": "comentario",
                          "Pregunta": pregunta, "Sobre": sobre, "Texto": t.strip()}])
                st.session_state.pop(f"rv_nt_{k}", None)
                st.rerun()
    return len(hs)


# ── «sobre qué» de cada pregunta ─────────────────────────────────────────────
def sobre_test(p: dict) -> dict:
    o = {"pregunta": "la pregunta en general", "enunciado": "el enunciado"}
    for i, L in enumerate("abcd"):
        if i < len(p.get("opciones_list") or []):
            o[f"opcion_{L}"] = f"la opción {L})"
    o["correcta"] = "la respuesta correcta"
    if str(p.get("solucion", "") or "").strip() not in ("", "nan", "None"):
        o["solucion"] = "la solución desarrollada"
    return o


def sobre_dev(q: dict) -> dict:
    from desarrollo_ui import etiqueta_apt
    o = {"pregunta": "la pregunta en general", "enunciado": "el enunciado"}
    num = q.get("numeracion_apt", "abc")
    apts = q.get("subapartados") or []
    for i, _ in enumerate(apts):
        L = etiqueta_apt(i, num)
        o[f"apartado_{i}"] = f"el apartado {L})"
        o[f"solucion_{i}"] = f"la solución del apartado {L})"
    if not apts:
        o["solucion"] = "la solución"
    for j, c in enumerate(q.get("criterios") or []):
        a = c.get("apartado")
        pref = f"{etiqueta_apt(int(a), num)}) " if a is not None and apts and str(a).isdigit() else ""
        o[f"rubrica_{j}"] = f"la rúbrica · «{pref}{str(c.get('desc', ''))[:40]}»"
    return o


def clave_dev(q: dict, n: int) -> str:
    return q.get("banco_id") or f"DEV{n}"


GENERAL = "GENERAL"
SOBRE_GENERAL = {"general": "el examen en general", "longitud": "la longitud", "reparto": "el reparto de temas",
                 "dificultad": "la dificultad", "puntuacion": "la puntuación"}


_MTIME = _os_mt.path.getmtime(__file__)
