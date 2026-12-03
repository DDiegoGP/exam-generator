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
TTL = 45         # segundos entre lecturas de Google («Actualizar» lee al momento)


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
def rerun():
    """Dentro de un fragmento recarga solo el fragmento (mucho más rápido); fuera, la página."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        ctx = get_script_run_ctx()
        frag = bool(ctx and ctx.current_fragment_id and ctx.fragment_ids_this_run)   # solo en recargas del fragmento
    except Exception:
        frag = False
    st.rerun(scope="fragment") if frag else st.rerun()


def _libro():
    """El Google Sheet abierto (se reutiliza en la sesión: abrirlo cuesta una llamada a Google)."""
    ss = st.session_state
    sid, tok = ss.get("_gsheets_id"), ss.get("google_token")
    if not sid or not tok:
        return None
    c = ss.get("_gs_libro")
    if c and c[0] == sid and c[1] == tok.get("access_token"):
        return c[2]
    import gspread
    from google.oauth2.credentials import Credentials
    gc = gspread.authorize(Credentials(token=tok.get("access_token"),
                                       scopes=["https://www.googleapis.com/auth/spreadsheets"]))
    sh = gc.open_by_key(sid)
    ss["_gs_libro"] = (sid, tok.get("access_token"), sh)
    return sh


def _ws(crear: bool = True, hoja: str = SHEET, cols: list = COLS):
    """Hoja de Google (gspread) o None si la base de datos no es un Google Sheet (False si no existe y crear=False)."""
    ss = st.session_state
    sid, tok = ss.get("_gsheets_id"), ss.get("google_token")
    if not sid or not tok:
        return None
    import gspread
    sh = _libro()
    try:
        return sh.worksheet(hoja)
    except gspread.exceptions.WorksheetNotFound:
        if not crear:
            return False
        ws = sh.add_worksheet(title=hoja, rows=1000, cols=len(cols))
        ws.append_row(cols, value_input_option="RAW")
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


def agregar(filas: list, segundo_plano: bool = False):
    """Añade eventos (dicts) sin reescribir nada. `segundo_plano`: en Google se escribe sin esperar (p. ej. «visto»)."""
    ss = st.session_state
    ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    _v = {}
    for f in filas:
        if not f.get("Vuelta") and f.get("ID_Examen"):
            if f["ID_Examen"] not in _v:
                _v[f["ID_Examen"]] = meta(fila_examen(f["ID_Examen"])).get("vuelta", 1)
            f = {**f, "Vuelta": _v[f["ID_Examen"]]}
        f = {**{k: "" for k in COLS}, "Autor": yo(), "Nombre": mi_nombre(), "Fecha": ahora,
             "ID_Msg": uuid.uuid4().hex[:10], **f}
        rows.append([str(f.get(k, "")) for k in COLS])
    ws = _ws() if not segundo_plano or not ss.get("_gsheets_id") else None
    if segundo_plano and ss.get("_gsheets_id") and ss.get("google_token"):
        import threading
        sid, tok = ss["_gsheets_id"], ss["google_token"].get("access_token")

        def _escribe():
            try:
                import gspread
                from google.oauth2.credentials import Credentials
                gc = gspread.authorize(Credentials(token=tok, scopes=["https://www.googleapis.com/auth/spreadsheets"]))
                gc.open_by_key(sid).worksheet(SHEET).append_rows(rows, value_input_option="RAW")
            except Exception:
                pass
        threading.Thread(target=_escribe, daemon=True).start()
    elif ws:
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


def enviar(nombre: str, contenido: dict, invitados: list, fecha_limite: str, mensaje: str, vb: str = "opcional",
           cambios: list | None = None):
    """Crea (o renueva: segunda vuelta) la fila del examen en revisión. `cambios`: [{"txt", "clave"}]."""
    from app_utils import guardar_hojas
    import examen_estado as E
    ss = st.session_state
    c = dict(contenido)
    previa = meta(fila_examen(nombre))
    ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    vuelta = int(previa.get("vuelta", 0) or 0) + 1
    cfg = c.get("cfg") or {}
    c["revision"] = {"autor": yo(), "autor_nombre": mi_nombre(), "invitados": invitados, "limite": fecha_limite,
                     "mensaje": mensaje, "vb": vb, "vuelta": vuelta, "enviado": ahora[:16], "enviado_ts": ahora,
                     "inicio": previa.get("inicio") or ahora[:16],
                     "snap": E.instantanea(c.get("test") or [], cfg),
                     "cambios": cambios or [],
                     "vueltas": (previa.get("vueltas") or []) + [{"vuelta": vuelta, "enviado": ahora[:16],
                                                                   "n_cambios": len(cambios or [])}]}
    fila = {"ID_Examen": nombre, "Curso": A.curso_academico(), "Convocatoria": cfg.get("tipo", ""), "Nombre": nombre,
            "Fecha": E.fecha_iso(cfg.get("fecha", "")), "N_Preguntas": str(len(c.get("test") or [])),
            "N_Modelos": str(cfg.get("vers", "")), "Origen": "Generador", "Estado": "En revisión",
            "Contenido": json.dumps(c, ensure_ascii=False, default=str), "Usuario": yo(),
            "Actualizado": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
    A.upsert_examen(ss.excel_dfs, fila)
    guardar_hojas([A.SHEET_EXAMENES])
    return c["revision"]


def refrescar_examenes():
    """Vuelve a leer de Google la hoja de exámenes (para ver una segunda vuelta enviada después de conectar)."""
    try:
        ws = _ws(crear=False, hoja=A.SHEET_EXAMENES, cols=[])
        if ws:
            df = pd.DataFrame(ws.get_all_records(numericise_ignore=["all"]))
            if not df.empty:
                st.session_state.excel_dfs[A.SHEET_EXAMENES] = df
                from app_utils import fijar_base_sync
                fijar_base_sync(A.SHEET_EXAMENES, df)
    except Exception:
        pass


def conservar(nombre: str, contenido: dict) -> dict:
    """Al registrar de nuevo el examen (definitivo) se conservan los datos de su revisión."""
    m = meta(fila_examen(nombre))
    if m:
        contenido = {**contenido, "revision": m}
    return contenido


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


def gmail(para: list, asunto: str, cuerpo: str) -> str:
    """Ventana de redactar de Gmail ya rellena (no depende del programa de correo de Windows)."""
    return "https://mail.google.com/mail/?" + urllib.parse.urlencode(
        {"view": "cm", "fs": "1", "to": ",".join(para), "su": asunto, "body": cuerpo}, quote_via=urllib.parse.quote)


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
                    "votos": votos, "cierre": cierre, "ultima": h["Fecha"].max() if not h.empty else r["Fecha"],
                    "prop": A._j(r["Valor"], {}) if str(r["Valor"]).startswith("{") else {}})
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


def vb_estado(ev: pd.DataFrame, vuelta) -> dict:
    """{email: "si" (en esta vuelta) | "antes" (en una vuelta anterior: pendiente de revisar los cambios)}."""
    out = {}
    for _, r in ev[ev["Tipo"] == "vb"].sort_values("Fecha").iterrows():
        if r["Valor"] == "si":
            out[r["Autor"]] = "si" if str(r["Vuelta"]) == str(vuelta) else "antes"
        else:
            out.pop(r["Autor"], None)
    return out


def dar_vb(id_examen: str, si: bool):
    agregar([{"ID_Examen": id_examen, "Tipo": "vb", "Pregunta": GENERAL, "Valor": "si" if si else "no"}])


def faltan_vb(row) -> tuple:
    """(modo de visto bueno, [invitados a los que les falta en la vuelta actual])."""
    m = meta(row)
    if not m or m.get("vb", "no") == "no":
        return "no", []
    est = vb_estado(eventos(row["ID_Examen"]), m.get("vuelta", 1))
    return m.get("vb"), [e for e in (m.get("invitados") or []) if est.get(e) != "si"]


def cambios_para_vuelta(nombre: str, contenido: dict, posicion: dict) -> list:
    """Lo que ha cambiado desde el último envío: preguntas cambiadas, ajustes, textos editados y
    conversaciones cerradas. [{"txt", "clave"}]; `posicion`: {clave: «Pregunta 5»}."""
    import examen_estado as E
    m = meta(fila_examen(nombre))
    out = []
    ids = contenido.get("test") or []
    asp, cla = E.diferencias(m.get("snap"), ids, contenido.get("cfg") or {})
    snap_ids = set((m.get("snap") or {}).get("ids") or [])
    for x in cla + asp:
        out.append({"txt": x, "clave": ""})
    for pid in ids:
        if snap_ids and pid not in snap_ids:
            out.append({"txt": f"{posicion.get(pid, pid)}: pregunta nueva ({pid})", "clave": pid})
    try:
        import historial as HI
        for pid, campos in HI.cambios_desde(ids, m.get("enviado_ts") or m.get("enviado", "")).items():
            out.append({"txt": f"{posicion.get(pid, pid)}: se ha editado " + ", ".join(campos),
                        "clave": pid})
    except Exception:
        pass
    ev = eventos(nombre)
    desde = m.get("enviado_ts") or m.get("enviado", "")
    for h in hilos(ev):
        c = h["cierre"]
        if c and str(c.get("Fecha", "")) >= desde:
            nota = str(c.get("Texto", "")).strip()
            out.append({"txt": f"{posicion.get(h['pregunta'], 'Examen en general' if h['pregunta'] == GENERAL else h['pregunta'])}: "
                               f"«{str(h['msgs'][0]['Texto'])[:60]}» → {c['Valor'].lower()}" + (f" ({nota})" if nota else ""),
                        "clave": h["pregunta"] if h["pregunta"] != GENERAL else ""})
    return out


def resumen_cierre(nombre: str) -> dict:
    row = fila_examen(nombre)
    m = meta(row)
    ev = eventos(nombre)
    hs = hilos(ev)
    res = {r: sum(1 for h in hs if h["cierre"] and h["cierre"]["Valor"] == r) for r in RESOLUCIONES}
    vb = vb_estado(ev, m.get("vuelta", 1))
    return {"meta": m, "hilos": len(hs), "abiertas": sum(1 for h in hs if not h["cierre"]), "res": res,
            "vb": [e for e, v in vb.items() if v == "si"], "vueltas": m.get("vuelta", 1)}


def nuevos(ev: pd.DataFrame) -> int:
    """Comentarios y respuestas de otros desde mi última actividad en esa revisión."""
    if ev.empty:
        return 0
    mias = ev[ev["Autor"] == yo()]["Fecha"]
    desde = mias.max() if not mias.empty else ""
    otros = ev[(ev["Autor"] != yo()) & ev["Tipo"].isin(["comentario", "respuesta"])]
    return int((otros["Fecha"] > desde).sum())


def pendientes() -> list:
    """[(fila, meta)] de los exámenes en revisión en los que participo (invitado o autor)."""
    out = []
    if not yo():
        return out
    for r in en_revision().to_dict("records"):
        m = meta(r)
        if yo() in [x.lower() for x in m.get("invitados") or []] or yo() == m.get("autor"):
            out.append((r, m))
    return out


def ui_pendientes(k: str, ir_a_examenes: bool = False):
    """Tarjeta «Exámenes en revisión» (Inicio y Exámenes) con los comentarios nuevos de cada uno."""
    pend = pendientes()
    if not pend:
        return
    import examen_estado as E
    with st.container(border=True, key=f"rv_pend_{k}"):
        st.markdown(f"<div class='exp-paso'>Exámenes en revisión · {len(pend)}</div>", unsafe_allow_html=True)
        for r, m in pend:
            try:
                n = nuevos(eventos(r["ID_Examen"]))
            except Exception:
                n = 0
            c1, c2 = st.columns([4, 1], vertical_alignment="center")
            c1.markdown(f"<b>{r['Nombre']}</b>" + (f" <span class='tag tag-w'>{n} comentario{'s' if n != 1 else ''} nuevo{'s' if n != 1 else ''}</span>" if n else "")
                        + f"<div class='devq-s'>Lo prepara {m.get('autor_nombre', '')} · comentarios hasta el "
                        f"{E.fecha_es(m.get('limite', ''))}{' · eres el autor' if yo() == m.get('autor') else ''}</div>",
                        unsafe_allow_html=True)
            if c2.button("Revisar", type="primary", key=f"rvp_{k}_{r['ID_Examen']}", use_container_width=True):
                st.session_state["_rev_abrir"] = r["ID_Examen"]
                if ir_a_examenes:
                    st.switch_page("pages/6_Examenes.py")
                rerun()


def ui_barra(col, pend: list):
    """Aviso en la barra superior (todas las páginas): exámenes en revisión en los que participo, con lo nuevo."""
    import examen_estado as E
    nn = {}
    for r, _ in pend:
        try:
            nn[r["ID_Examen"]] = nuevos(eventos(r["ID_Examen"]))
        except Exception:
            nn[r["ID_Examen"]] = 0
    tot = sum(nn.values())
    lab = f"💬 En revisión · {len(pend)}" if not tot else f":orange[●] {tot} nuevo{'s' if tot != 1 else ''} · revisión"
    with col.popover(lab, use_container_width=True):
        st.markdown("<div class='dbp-lbl'>Exámenes en revisión</div>", unsafe_allow_html=True)
        for r, m in pend:
            n = nn.get(r["ID_Examen"], 0)
            autor = yo() == m.get("autor")
            st.markdown(f"<b>{r['Nombre']}</b>" + (f" <span class='tag tag-w'>{n} nuevo{'s' if n != 1 else ''}</span>" if n else "")
                        + f"<div class='devq-s'>{'Eres el autor' if autor else 'Lo prepara ' + str(m.get('autor_nombre', ''))}"
                        f" · hasta el {E.fecha_es(m.get('limite', ''))}</div>", unsafe_allow_html=True)
            if st.button("Abrir la revisión", key=f"tbrv_{r['ID_Examen']}", type="primary" if n else "secondary",
                         use_container_width=True):
                st.session_state["_rev_abrir"] = r["ID_Examen"]
                st.switch_page("pages/6_Examenes.py")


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
            agregar([{"ID_Examen": id_examen, "Tipo": "visto", "Pregunta": pregunta}], segundo_plano=True)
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


DEV_CAMPO = {"enunciado": "txt", "solucion": "solucion_modelo"}     # nombre del campo en las preguntas de desarrollo


def valor_actual(datos: dict, sobre: str) -> str:
    """Texto actual de la parte de la pregunta sobre la que se propone el cambio."""
    if not datos:
        return ""
    if datos.get("_tipo") == "D":
        apts = datos.get("subapartados") or []
        if sobre.startswith("apartado_"):
            i = int(sobre.split("_")[1]); return str(apts[i].get("enunciado", "")) if i < len(apts) else ""
        if sobre.startswith("solucion_"):
            i = int(sobre.split("_")[1]); return str(apts[i].get("solucion", "")) if i < len(apts) else ""
        return str(datos.get(DEV_CAMPO.get(sobre, sobre), "") or "")
    if sobre.startswith("opcion_"):
        ops = datos.get("opciones_list") or []
        j = "abcd".index(sobre[-1]); return str(ops[j]) if j < len(ops) else ""
    if sobre == "correcta":
        return str(datos.get("letra_correcta", "")).lower()
    v = str(datos.get(sobre, "") or "")
    return "" if v in ("nan", "None") else v


def proponibles(datos: dict, opciones_sobre: dict) -> dict:
    if not datos:
        return {}
    if datos.get("_tipo") == "D":
        ok = lambda x: x == "enunciado" or x == "solucion" or x.startswith(("apartado_", "solucion_"))
    else:
        ok = lambda x: x in ("pregunta", "enunciado", "correcta", "solucion") or x.startswith("opcion_")
    o = {k: v for k, v in opciones_sobre.items() if ok(k)}
    if "pregunta" in o:                         # al final: lo normal es proponer un texto
        o.pop("pregunta")
        o["pregunta"] = "cambiarla por otra pregunta del banco"
    return o


def _prop_html(h: dict, opciones_sobre: dict, banco: dict | None = None) -> str:
    p = h["prop"]
    import html as _h
    esc = lambda x: _h.escape(str(x or "")).replace("\n", "<br>")
    if p.get("p") == "sustituir":
        q = (banco or {}).get(p.get("nuevo"), {})
        return (f"<div class='rv-prop'><b>Propone cambiarla por {p.get('nuevo')}</b>"
                f"<div class='rv-ins'>{esc(q.get('enunciado', ''))[:400]}</div></div>")
    if p.get("p") == "correcta":
        return (f"<div class='rv-prop'><b>Propone cambiar la respuesta correcta</b> de "
                f"<span class='rv-delw'>{p.get('antes', '')})</span> a <span class='rv-insw'>{p.get('nuevo', '')})</span></div>")
    return (f"<div class='rv-prop'><b>Propone otro texto para {opciones_sobre.get(h['sobre'], h['sobre'])}</b>"
            f"<div class='rv-del'>{esc(p.get('antes')) or '<i>(vacío)</i>'}</div><div class='rv-ins'>{esc(p.get('nuevo'))}</div></div>")


def aplicar_bd(id_examen: str, h: dict) -> bool:
    """Aplica en la base de datos una propuesta de texto o de respuesta correcta de una pregunta de test."""
    import historial as HI
    p = h["prop"]
    pid, sobre = h["pregunta"], h["sobre"]
    col = HI.columna_test(pid, sobre)
    if not col or p.get("p") not in ("texto", "correcta"):
        return False
    nuevo = str(p.get("nuevo", "")).upper() if sobre == "correcta" else str(p.get("nuevo", ""))
    return HI.poner_campo(pid, col, nuevo, origen=f"Revisión de «{id_examen}»: propuesta de {h['msgs'][0]['Nombre']}")


def ui_hilos(id_examen: str, pregunta: str, opciones_sobre: dict, es_autor: bool, k: str, nuevo: bool = True,
             datos: dict | None = None, aplicar=None):
    """Conversaciones de una pregunta (o del examen en general) y el formulario para comentar o proponer.
    `datos`: la pregunta (test: dict del banco con _tipo «T» y _excluir; desarrollo: dict normalizado con _tipo «D»).
    `aplicar(h) -> bool`: cómo aplica el autor una propuesta (por defecto, en la base de datos)."""
    ev = eventos(id_examen)
    hs = hilos(ev, pregunta)
    banco = None
    ver = _filtro_hilos(hs, opciones_sobre, k)
    ult = max(ver, key=_ult_actividad)["id"] if ver else None
    for h in ver:
        cerrado = h["cierre"] is not None
        with st.expander(_etiqueta_hilo(h, opciones_sobre), expanded=h["id"] == ult):
            for i, m in enumerate(h["msgs"]):
                st.markdown(_msg_html(m, i > 0, h["votos"]), unsafe_allow_html=True)
                if i == 0 and h["prop"]:
                    if h["prop"].get("p") == "sustituir" and banco is None:
                        df = st.session_state.get("df_preguntas")
                        banco = df.set_index("ID_Pregunta").to_dict("index") if df is not None and not df.empty else {}
                    st.markdown(_prop_html(h, opciones_sobre, banco), unsafe_allow_html=True)
                mi = h["votos"].get(m["ID_Msg"], {}).get(yo())
                with st.container(horizontal=True, gap="small", key=f"rvb_{k}_{m['ID_Msg']}"):
                    if st.button("✓ De acuerdo", key=f"rv_si_{k}_{m['ID_Msg']}", type="primary" if mi == "+" else "tertiary"):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Padre": m["ID_Msg"], "Tipo": "voto",
                                  "Pregunta": pregunta, "Valor": "" if mi == "+" else "+"}])
                        rerun()
                    if st.button("✗ En contra", key=f"rv_no_{k}_{m['ID_Msg']}", type="primary" if mi == "-" else "tertiary"):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Padre": m["ID_Msg"], "Tipo": "voto",
                                  "Pregunta": pregunta, "Valor": "" if mi == "-" else "-"}])
                        rerun()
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
                        rerun()
                if cerrado:
                    if st.button("Reabrir", key=f"rv_ra_{k}_{h['id']}", type="tertiary"):
                        agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Tipo": "reabrir", "Pregunta": pregunta}])
                        rerun()
                if not cerrado and es_autor and h["prop"]:
                    puede = aplicar is not None or (h["prop"].get("p") in ("texto", "correcta") and (datos or {}).get("_tipo", "T") == "T")
                    if puede and st.button("Aplicar la propuesta", type="primary", key=f"rv_ap_{k}_{h['id']}",
                                           help="Hace el cambio, queda en el historial de la pregunta y cierra la conversación como «Aplicado»."):
                        ok = (aplicar or (lambda hh: aplicar_bd(id_examen, hh)))(h)
                        if ok:
                            agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Tipo": "cierre", "Pregunta": pregunta,
                                      "Valor": "Aplicado", "Texto": "propuesta aplicada"}])
                            rerun()
                        else:
                            st.warning("No se ha podido aplicar la propuesta (¿la pregunta ya no está en el examen o en la base de datos?).")
                    elif not puede:
                        st.caption("Esta propuesta se aplica desde el Generador, con el examen abierto.")
                if not cerrado and es_autor:
                    with st.popover("Cerrar la conversación"):
                        res = st.radio("Resultado", RESOLUCIONES, key=f"rv_cr_{k}_{h['id']}", horizontal=True)
                        nota = st.text_input("Nota (opcional)", key=f"rv_cn_{k}_{h['id']}",
                                             placeholder="ej.: cambiada la opción c)")
                        if st.button("Cerrar", type="primary", key=f"rv_cc_{k}_{h['id']}"):
                            agregar([{"ID_Examen": id_examen, "ID_Hilo": h["id"], "Tipo": "cierre", "Pregunta": pregunta,
                                      "Valor": res, "Texto": nota.strip()}])
                            rerun()
    if nuevo:
        prop_ops = proponibles(datos, opciones_sobre)
        with st.expander("＋ Comentar" + (" o proponer un cambio" if prop_ops else ""), expanded=not hs), \
                st.container(key=f"rv_nuevo_{k}"):
            modo = "Comentar"
            if prop_ops:
                with st.container(key=f"seg_rvnm_{k}"):
                    modo = st.radio("Qué quieres hacer", ["Comentar", "Proponer un cambio"], horizontal=True,
                                    key=f"rv_nm_{k}", label_visibility="collapsed")
            if modo == "Comentar":
                c1, c2 = st.columns([1.3, 3], vertical_alignment="bottom")
                sobre = c1.selectbox("Sobre", list(opciones_sobre), format_func=opciones_sobre.get, key=f"rv_ns_{k}")
                t = c2.text_area("Nuevo comentario", key=f"rv_nt_{k}", height=68, placeholder="Escribe tu comentario…")
                if st.button("Comentar", type="primary", key=f"rv_nc_{k}", disabled=not t.strip()):
                    agregar([{"ID_Examen": id_examen, "ID_Hilo": "h" + uuid.uuid4().hex[:9], "Tipo": "comentario",
                              "Pregunta": pregunta, "Sobre": sobre, "Texto": t.strip()}])
                    st.session_state.pop(f"rv_nt_{k}", None)
                    rerun()
            else:
                sobre = st.selectbox("Qué cambiarías", list(prop_ops), format_func=prop_ops.get, key=f"rv_ps_{k}")
                antes = valor_actual(datos, sobre)
                prop = None
                if sobre == "correcta":
                    ops = [L for i, L in enumerate("abcd") if i < len(datos.get("opciones_list") or [])]
                    otras = [L for L in ops if L != antes]
                    nueva = st.radio("Debería ser la", otras, horizontal=True, key=f"rv_pc_{k}",
                                     format_func=lambda L: f"{L})")
                    prop = {"p": "correcta", "antes": antes, "nuevo": nueva} if nueva else None
                elif sobre == "pregunta":
                    df = st.session_state.get("df_preguntas")
                    excl = set(datos.get("_excluir") or [])
                    cand = df[(df["bloque"] == datos.get("bloque")) & ~df["ID_Pregunta"].isin(excl)] if df is not None else None
                    if cand is None or cand.empty:
                        st.caption("No hay otras preguntas de este bloque en el banco.")
                    else:
                        tema = str(datos.get("Tema", ""))
                        cand = cand.assign(_t=(cand["Tema"].astype(str) != tema)).sort_values(["_t", "ID_Pregunta"])
                        info = cand.set_index("ID_Pregunta").to_dict("index")
                        nueva = st.selectbox("Pregunta del banco (mismo bloque; primero las del mismo tema)", list(info),
                                             key=f"rv_pq_{k}", format_func=lambda x: f"{x} · {str(info[x].get('dificultad', ''))} · "
                                                                                  f"{str(info[x].get('enunciado', ''))[:90]}")
                        if nueva:
                            st.markdown(f"<div class='rv-ins'>{info[nueva].get('enunciado', '')}</div>", unsafe_allow_html=True)
                        prop = {"p": "sustituir", "antes": pregunta, "nuevo": nueva} if nueva else None
                else:
                    kk = f"rv_pt_{k}_{sobre}"
                    if kk not in st.session_state:
                        st.session_state[kk] = antes
                    nuevo_t = st.text_area("Texto propuesto", key=kk, height=110)
                    prop = {"p": "texto", "antes": antes, "nuevo": nuevo_t} if nuevo_t.strip() and nuevo_t != antes else None
                motivo = st.text_input("Por qué (opcional)", key=f"rv_pm_{k}", placeholder="ej.: la c) también podría ser correcta")
                if st.button("Enviar la propuesta", type="primary", key=f"rv_pe_{k}", disabled=prop is None):
                    agregar([{"ID_Examen": id_examen, "ID_Hilo": "h" + uuid.uuid4().hex[:9], "Tipo": "comentario",
                              "Pregunta": pregunta, "Sobre": sobre, "Texto": motivo.strip() or "Propongo este cambio.",
                              "Valor": json.dumps(prop, ensure_ascii=False)}])
                    for x in (f"rv_pm_{k}", f"rv_pt_{k}_{sobre}"):
                        st.session_state.pop(x, None)
                    rerun()
    return len(hs)


def _ult_actividad(h: dict) -> str:
    f = [str(m.get("Fecha", "")) for m in h["msgs"]]
    if h["cierre"] is not None:
        f.append(str(h["cierre"].get("Fecha", "")))
    return max(f) if f else ""


def _etiqueta_hilo(h: dict, opciones_sobre: dict) -> str:
    """Una línea por conversación: estado, sobre qué, quién la empezó, el principio del texto y las respuestas."""
    import re as _re
    m0 = h["msgs"][0] if h["msgs"] else {}
    txt = _re.sub(r"[\\*_`$\[\]<>#|~]", "", str(m0.get("Texto", ""))).replace("\n", " ").strip()
    txt = txt[:70] + ("…" if len(txt) > 70 else "")
    if h["cierre"] is None:
        est = ":orange[●]"
    else:
        est = ":green[✓]" if h["cierre"].get("Valor") == "Aplicado" else ":gray[✓]"
    n = len(h["msgs"]) - 1
    sobre = opciones_sobre.get(h["sobre"], h["sobre"])
    return (f"{est} {'**Propuesta** · ' if h['prop'] else ''}{sobre} · **{m0.get('Nombre', '')}**"
            + (f" · «{txt}»" if txt else "") + (f" · {n} respuesta{'s' if n != 1 else ''}" if n else "")
            + (f" · :gray[{str(h['cierre'].get('Valor', '')).lower()}]" if h["cierre"] is not None else ""))


def _filtro_hilos(hs: list, opciones_sobre: dict, k: str) -> list:
    """Abiertas / Cerradas / Todas y, si hay varias, sobre qué. Devuelve las conversaciones que se ven."""
    if not hs:
        return []
    ab = [h for h in hs if h["cierre"] is None]
    ce = [h for h in hs if h["cierre"] is not None]
    n = {"Abiertas": len(ab), "Cerradas": len(ce), "Todas": len(hs)}
    c1, c2 = st.columns([2.2, 1.5], vertical_alignment="center")
    fk = f"rv_fil_{k}"
    if fk not in st.session_state:
        st.session_state[fk] = "Abiertas" if ab else "Todas"
    with c1.container(key=f"seg_rvf_{k}"):
        fil = st.radio("Mostrar", ["Abiertas", "Cerradas", "Todas"], horizontal=True, key=fk,
                       label_visibility="collapsed", format_func=lambda x: f"{x} · {n[x]}")
    sobres = [x for x in opciones_sobre if any(h["sobre"] == x for h in hs)]
    fs = "*"
    if len(sobres) > 1:
        fs = c2.selectbox("Sobre", ["*"] + sobres, key=f"rv_fs_{k}", label_visibility="collapsed",
                          format_func=lambda x: "Sobre cualquier parte" if x == "*" else opciones_sobre.get(x, x))
    ver = {"Abiertas": ab, "Cerradas": ce}.get(fil, hs)
    if fs != "*":
        ver = [h for h in ver if h["sobre"] == fs]
    if not ver:
        st.caption("No hay conversaciones con este filtro.")
    return ver


# ── PDF del examen para los revisores (pestaña oculta «Rev_PDF» del Google Sheet) ──
PDF_SHEET = "Rev_PDF"
_PDF_COLS = ["ID_Examen", "Vuelta", "Parte", "Datos", "Fecha"]
_TROZO = 45000


def guardar_pdf(id_examen: str, pdf: bytes, vuelta) -> bool:
    """Guarda el PDF (en base64, a trozos) sustituyendo el anterior de ese examen."""
    import base64
    ws = _ws(crear=True, hoja=PDF_SHEET, cols=_PDF_COLS)
    if not ws:
        return False
    col = ws.col_values(1)
    for i in sorted((i + 1 for i, v in enumerate(col) if v == id_examen), reverse=True):
        ws.delete_rows(i)
    b = base64.b64encode(pdf).decode()
    ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    ws.append_rows([[id_examen, str(vuelta), str(j), b[o:o + _TROZO], ahora]
                    for j, o in enumerate(range(0, len(b), _TROZO))], value_input_option="RAW")
    st.session_state.pop(f"_rv_pdf_{id_examen}", None)
    return True


def leer_pdf(id_examen: str):
    """(bytes, fecha) del PDF del examen, o (None, "") si no hay. Se guarda en la sesión."""
    import base64
    ss = st.session_state
    ck = f"_rv_pdf_{id_examen}"
    if ck in ss:
        return ss[ck]
    out = (None, "")
    try:
        ws = _ws(crear=False, hoja=PDF_SHEET, cols=_PDF_COLS)
        if ws:
            col = ws.col_values(1)
            idx = [i + 1 for i, v in enumerate(col) if v == id_examen]
            if idx:
                filas = ws.get(f"A{min(idx)}:E{max(idx)}")
                filas = sorted((f for f in filas if f and f[0] == id_examen), key=lambda f: int(f[2]))
                out = (base64.b64decode("".join(f[3] for f in filas)), filas[-1][4] if len(filas[-1]) > 4 else "")
    except Exception:
        out = (None, "")
    ss[ck] = out
    return out


def visor_pdf(pdf: bytes, alto: int = 760):
    """PDF con PDF.js (funciona en Streamlit Cloud, sin depender del visor del navegador)."""
    import base64
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf).decode()
    components.html(f"""<div id="c" style="background:#666;padding:8px;overflow-y:auto;height:{alto}px;box-sizing:border-box">
<p id="l" style="color:#fff;text-align:center;margin-top:40px;font-family:sans-serif">Cargando PDF…</p></div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js"></script>
<script>(function(){{pdfjsLib.GlobalWorkerOptions.workerSrc='https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
var s=atob("{b64}"),a=new Uint8Array(s.length);for(var i=0;i<s.length;i++)a[i]=s.charCodeAt(i);
var c=document.getElementById('c'),l=document.getElementById('l');
pdfjsLib.getDocument({{data:a}}).promise.then(function(pdf){{l.remove();var n=pdf.numPages;
function r(k){{pdf.getPage(k).then(function(pg){{var w=c.clientWidth-16,d=window.devicePixelRatio||1,
v=pg.getViewport({{scale:w/pg.getViewport({{scale:1}}).width*d}});
var cv=document.createElement('canvas');cv.width=v.width;cv.height=v.height;cv.style.width=w+'px';cv.style.display='block';
cv.style.margin='0 auto 8px';cv.style.background='#fff';cv.style.boxShadow='0 1px 4px rgba(0,0,0,.5)';c.appendChild(cv);
pg.render({{canvasContext:cv.getContext('2d'),viewport:v}}).promise.then(function(){{if(k<n)r(k+1)}})}})}}r(1)}})
.catch(function(e){{l.textContent='Error cargando el PDF: '+e.message;l.style.color='#f88'}})}})();</script>""",
                      height=alto + 20)


@st.dialog("PDF del examen", width="large")
def dialogo_pdf(id_examen: str):
    pdf, fecha = leer_pdf(id_examen)
    if not pdf:
        st.info("El autor todavía no ha subido el PDF de este examen.")
        return
    c1, c2 = st.columns([3, 1.2], vertical_alignment="center")
    c1.caption("Modelo A con las soluciones marcadas" + (f" · generado el {fecha}" if fecha else ""))
    c2.download_button("Descargar", pdf, file_name=f"{id_examen}_revision.pdf", mime="application/pdf",
                       use_container_width=True, key="rv_pdf_dl")
    visor_pdf(pdf)


def actualizar_meta(nombre: str, **cambios):
    """Cambia datos de una revisión en marcha (p. ej. el plazo) sin enviar otra vuelta."""
    from app_utils import guardar_hojas
    r = fila_examen(nombre)
    if not r:
        return
    c = A._j(r.get("Contenido", ""), {})
    c["revision"] = {**(c.get("revision") or {}), **cambios}
    r["Contenido"] = json.dumps(c, ensure_ascii=False, default=str)
    r["Actualizado"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    A.upsert_examen(st.session_state.excel_dfs, r)
    guardar_hojas([A.SHEET_EXAMENES])


def anadir_invitados(nombre: str, nuevos: list) -> list:
    """Añade profesores a una revisión en marcha. Devuelve los que de verdad son nuevos."""
    from app_utils import guardar_hojas
    r = fila_examen(nombre)
    if not r:
        return []
    c = A._j(r.get("Contenido", ""), {})
    m = c.get("revision") or {}
    ya = [x.lower() for x in (m.get("invitados") or [])]
    add = [x for x in dict.fromkeys(x.strip().lower() for x in nuevos) if "@" in x and x not in ya and x != m.get("autor")]
    if not add:
        return []
    m["invitados"] = (m.get("invitados") or []) + add
    c["revision"] = m
    r["Contenido"] = json.dumps(c, ensure_ascii=False, default=str)
    r["Actualizado"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    A.upsert_examen(st.session_state.excel_dfs, r)
    guardar_hojas([A.SHEET_EXAMENES])
    return add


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
    q = q or {}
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
