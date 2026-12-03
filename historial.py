"""Historial de cambios de las preguntas (test y desarrollo).

Cada vez que la app guarda una hoja de preguntas se compara con la versión cargada: lo que cambió se
apunta en la hoja «Hist_Preguntas» (solo se AÑADEN filas: fecha, quién, pregunta, campo, antes y después)
y en la propia pregunta se rellenan «Creada por», «Modificada por» y «Modificada el» (columnas al final,
que se crean la primera vez que hacen falta). La hoja de historial no se descarga al conectar.
"""
import datetime
import os as _os_mt
import time

import pandas as pd
import streamlit as st

SHEET = "Hist_Preguntas"
COLS = ["Fecha", "Usuario", "Nombre", "ID_Pregunta", "Hoja", "Accion", "Campo", "Antes", "Despues", "Origen"]
META = ["Creada por", "Modificada por", "Modificada el"]
DEV_SHEET = "Desarrollo"
TTL = 120
_MAX = 4000            # caracteres por celda guardados (antes / después)


def _ss():
    return st.session_state


def _yo() -> str:
    return str(_ss().get("google_user_email", "") or "").lower() or "local"


def _nombre() -> str:
    import revision as RV
    return RV.mi_nombre()


def _cfg_sheets() -> set:
    import examen_lib_latex as lib
    return set(lib.CFG_SHEETS)


def hojas_seguidas(dfs: dict) -> list:
    cfg = _cfg_sheets()
    return [h for h in dfs if h not in cfg or h == DEV_SHEET]


def _col_id(df: pd.DataFrame):
    for c in df.columns:
        cl = str(c).lower().strip()
        if "id_preg" in cl or cl == "id":
            return c
    return None


def _ignorar(col: str, hoja: str) -> bool:
    cl = str(col).lower().strip()
    if col in META or "usada" in cl or "fecha" in cl or cl.startswith("unnamed"):
        return True
    return hoja == DEV_SHEET and cl in ("modificada",)


def _norm(v) -> str:
    s = "" if v is None else str(v).strip()
    if s in ("nan", "None", "NaT", "<NA>"):
        return ""
    if s.endswith(".0") and s[:-2].lstrip("-").isdigit():
        s = s[:-2]
    return s.replace("\r\n", "\n")


def _tabla(df: pd.DataFrame, hoja: str) -> dict:
    """{id: {col: valor normalizado}} (solo columnas que cuentan como contenido)."""
    if df is None or df.empty:
        return {}
    cid = _col_id(df)
    if cid is None:
        return {}
    cols = [c for c in df.columns if c != cid and not _ignorar(c, hoja)]
    out = {}
    for rec in df[[cid] + cols].to_dict("records"):
        k = _norm(rec[cid])
        if k:
            out[k] = {c: _norm(rec[c]) for c in cols}
    return out


def _meta_de(df: pd.DataFrame) -> dict:
    if df is None or df.empty or not all(m in df.columns for m in META):
        return {}
    cid = _col_id(df)
    if cid is None:
        return {}
    return {_norm(r[cid]): {m: _norm(r[m]) for m in META} for r in df[[cid] + META].to_dict("records")}


# ── base: la versión cargada (con la que se compara al guardar) ──────────────
def fijar_base(dfs: dict | None = None):
    dfs = dfs if dfs is not None else (_ss().get("excel_dfs") or {})
    _ss()["_hist_base"] = {h: dfs[h].copy() for h in hojas_seguidas(dfs) if dfs.get(h) is not None}


def registrar(hoja: str) -> bool:
    """Compara la hoja con la base, apunta los cambios y rellena las columnas de autoría.
    Devuelve True si ha modificado la hoja (para guardarla de nuevo en local)."""
    ss = _ss()
    dfs = ss.get("excel_dfs") or {}
    if hoja not in hojas_seguidas(dfs) or dfs.get(hoja) is None:
        return False
    bases = ss.setdefault("_hist_base", {})
    if hoja not in bases:                       # primera vez (p. ej. hoja nueva): todo lo que hay es nuevo
        bases[hoja] = pd.DataFrame(columns=dfs[hoja].columns)
    base, cur = bases[hoja], dfs[hoja]
    cid = _col_id(cur)
    if cid is None:
        bases[hoja] = cur.copy()
        return False
    a, b = _tabla(base, hoja), _tabla(cur, hoja)
    meta_prev = _meta_de(base)
    ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    origen = str(ss.get("_hist_origen", "") or "")
    filas, tocadas, creadas = [], set(), set()

    def fila(pid, acc, campo="", antes="", despues=""):
        filas.append({"Fecha": ahora, "Usuario": _yo(), "Nombre": _nombre(), "ID_Pregunta": pid, "Hoja": hoja,
                      "Accion": acc, "Campo": campo, "Antes": antes[:_MAX], "Despues": despues[:_MAX],
                      "Origen": origen})

    enun = next((c for c in cur.columns if "enunciado" in str(c).lower()), None)
    for pid, row in b.items():
        if pid not in a:
            fila(pid, "creada", "", "", row.get(enun, "")[:300] if enun else "")
            creadas.add(pid)
            continue
        old = a[pid]
        for c, v in row.items():
            if old.get(c, "") != v:
                fila(pid, "modificada", str(c), old.get(c, ""), v)
                tocadas.add(pid)
    for pid, row in a.items():
        if pid not in b:
            fila(pid, "eliminada", "", row.get(enun, "")[:300] if enun else "", "")
    cambia = False
    if filas and len(filas) <= 5000:
        try:
            agregar(filas)
        except Exception as e:
            ss.setdefault("_sync_errors", []).append(f"⚠️ No se pudo guardar el historial de cambios: {e}")
    if creadas or tocadas or (meta_prev and not all(m in cur.columns for m in META)):
        cur = cur.copy()
        for m in META:
            if m not in cur.columns:
                cur[m] = ""
        ids = cur[cid].map(_norm)
        for m in META:                           # lo que ya había (algunas rutas reconstruyen la hoja sin estas columnas)
            prev = ids.map(lambda x: (meta_prev.get(x) or {}).get(m, ""))
            vacio = cur[m].map(_norm) == ""
            cur.loc[vacio, m] = prev[vacio]
        fecha = ahora[:16]
        cur.loc[ids.isin(creadas), "Creada por"] = _yo()
        mod = ids.isin(creadas | tocadas)
        cur.loc[mod, "Modificada por"] = _yo()
        cur.loc[mod, "Modificada el"] = fecha
        dfs[hoja] = cur
        cambia = True
    bases[hoja] = dfs[hoja].copy()
    return cambia


# ── almacenamiento (solo añadir) ─────────────────────────────────────────────
def leer(forzar: bool = False) -> pd.DataFrame:
    import revision as RV
    ss = _ss()
    c = ss.get("_hist_cache")
    if c and not forzar and time.time() - c[0] < TTL:
        return c[1]
    df = None
    try:
        ws = RV._ws(crear=False, hoja=SHEET, cols=COLS)
        if ws:
            df = pd.DataFrame(ws.get_all_records(numericise_ignore=["all"]))
        elif ws is False:
            df = pd.DataFrame(columns=COLS)
    except Exception:
        df = None
    if df is None:
        df = (ss.get("excel_dfs") or {}).get(SHEET)
        df = df.copy() if df is not None else pd.DataFrame(columns=COLS)
    for k in COLS:
        if k not in df.columns:
            df[k] = ""
    df = df[COLS].fillna("").astype(str)
    ss["_hist_cache"] = (time.time(), df)
    return df


def agregar(filas: list):
    import revision as RV
    ss = _ss()
    rows = [[str(f.get(k, "")) for k in COLS] for f in filas]
    ws = RV._ws(crear=True, hoja=SHEET, cols=COLS)
    if ws:
        ws.append_rows(rows, value_input_option="RAW")
    else:                    # Excel: en memoria (lo guarda en disco quien guarda la hoja de preguntas)
        dfs = ss.excel_dfs
        old = dfs.get(SHEET)
        dfs[SHEET] = pd.concat([old if old is not None else pd.DataFrame(columns=COLS),
                                pd.DataFrame(rows, columns=COLS)], ignore_index=True)
    c = ss.get("_hist_cache")
    if c:
        ss["_hist_cache"] = (c[0], pd.concat([c[1], pd.DataFrame(rows, columns=COLS)], ignore_index=True))


# ── consultas ─────────────────────────────────────────────────────────────────
def de_pregunta(pid: str) -> pd.DataFrame:
    df = leer()
    return df[df["ID_Pregunta"] == str(pid)].sort_values("Fecha", ascending=False)


def etiqueta(campo: str, hoja: str = "") -> str:
    c = str(campo)
    cl = c.lower().replace("ó", "o")
    if cl.startswith("opcion") and len(c) > 6:
        return f"la opción {c[-1].lower()})"
    for k, v in (("enunciado", "el enunciado"), ("correcta", "la respuesta correcta"), ("soluci", "la solución"),
                 ("dificultad", "la dificultad"), ("tema", "el tema"), ("nota", "las notas"), ("comentar", "la etiqueta"),
                 ("objetivo", "el objetivo"), ("apartados", "los apartados"), ("criterios", "la rúbrica"),
                 ("puntos", "los puntos"), ("datos", "las constantes"), ("bloque", "el bloque"), ("etiqueta", "la etiqueta")):
        if k in cl:
            return v
    return c


def _fecha_es(f: str) -> str:
    try:
        return datetime.datetime.strptime(str(f)[:10], "%Y-%m-%d").strftime("%d-%m-%Y")
    except ValueError:
        return str(f)[:10]


def resumen_cambio(g: pd.DataFrame) -> str:
    """«cambió la opción c) y la solución» para un grupo de filas de un mismo guardado."""
    acc = set(g["Accion"])
    if "creada" in acc:
        return "la creó"
    if "eliminada" in acc:
        return "la eliminó"
    camp = list(dict.fromkeys(etiqueta(c) for c in g["Campo"]))
    return "cambió " + (", ".join(camp[:-1]) + " y " + camp[-1] if len(camp) > 1 else camp[0])


def ultima(pid: str, desde: str = "") -> str:
    """«Modificada por Ana el 10-12-2026 (cambió la opción c))» o ''."""
    try:
        h = de_pregunta(pid)
    except Exception:
        return ""
    h = h[h["Accion"] != "creada"]
    if desde:
        h = h[h["Fecha"] >= desde]
    if h.empty:
        return ""
    f = h.iloc[0]["Fecha"]
    g = h[h["Fecha"] == f]
    return f"Modificada por {g.iloc[0]['Nombre']} el {_fecha_es(f)} ({resumen_cambio(g)})"


def cambios_desde(pids: list, desde: str) -> dict:
    """{pid: [«la opción c)», …]} de lo modificado desde una fecha."""
    try:
        df = leer()
    except Exception:
        return {}
    df = df[df["ID_Pregunta"].isin([str(p) for p in pids]) & (df["Fecha"] >= desde) & (df["Accion"] == "modificada")]
    out = {}
    for pid, g in df.groupby("ID_Pregunta"):
        out[pid] = list(dict.fromkeys(etiqueta(c) for c in g["Campo"]))
    return out


# ── aplicar / restaurar ───────────────────────────────────────────────────────
def guardar_hoja(hoja: str, origen: str = ""):
    """Persiste una hoja de preguntas pasando por el historial (local y Google Sheets) y recarga."""
    from app_utils import sync_bloques_gsheets, guardar_hojas, reload_db
    ss = _ss()
    ss["_hist_origen"] = origen
    try:
        if hoja == DEV_SHEET:
            guardar_hojas([hoja])
        else:
            if ss.get("excel_path") and not ss.get("_gsheets_id"):
                registrar(hoja)
                import examen_lib_latex as lib
                lib.guardar_excel_local(ss.excel_path, ss.excel_dfs)
            sync_bloques_gsheets([hoja])
    finally:
        ss.pop("_hist_origen", None)
    reload_db()
    _refrescar_examen()


def _refrescar_examen():
    """Las preguntas del examen en curso toman el texto nuevo de la base de datos."""
    ss = _ss()
    cache = ss.get("cache_examen")
    if not cache or ss.get("df_preguntas") is None:
        return
    nuevo = ss.df_preguntas.set_index("ID_Pregunta")
    out = []
    for p in cache:
        pid = p.get("ID_Pregunta")
        if pid in nuevo.index:
            p = {**p, **nuevo.loc[pid].to_dict(), "ID_Pregunta": pid}
        out.append(p)
    ss.cache_examen = out


def _hoja_de(pid: str):
    dfs = _ss().get("excel_dfs") or {}
    for h in hojas_seguidas(dfs):
        df = dfs[h]
        cid = _col_id(df)
        if cid is not None and (df[cid].map(_norm) == str(pid)).any():
            return h, df, cid
    return None, None, None


def poner_campo(pid: str, campo: str, valor: str, origen: str = "") -> bool:
    """Cambia una celda (columna real de la hoja) de una pregunta y lo guarda."""
    h, df, cid = _hoja_de(pid)
    if h is None or campo not in df.columns:
        return False
    df = df.copy()
    if df[campo].dtype != object:
        df[campo] = df[campo].astype(object)
    df.loc[df[cid].map(_norm) == str(pid), campo] = valor
    _ss().excel_dfs[h] = df
    guardar_hoja(h, origen)
    return True


def columna_test(pid: str, sobre: str):
    """Columna real de la hoja para «enunciado», «opcion_c», «correcta» o «solucion»."""
    h, df, cid = _hoja_de(pid)
    if h is None:
        return None
    cols = list(df.columns)
    low = [str(c).lower() for c in cols]
    ie = next((i for i, c in enumerate(low) if "enunciado" in c), None)
    if sobre == "enunciado":
        return cols[ie] if ie is not None else None
    if sobre.startswith("opcion_") and ie is not None:
        j = "abcd".index(sobre[-1])
        return cols[ie + 1 + j] if ie + 1 + j < len(cols) else None
    if sobre == "correcta":
        return cols[ie + 5] if ie is not None and ie + 5 < len(cols) else None
    if sobre == "solucion":
        return next((cols[i] for i, c in enumerate(low) if "soluci" in c), None)
    return None


def ui_pregunta(pid: str, k: str = "h"):
    """Historial de una pregunta: quién la creó y cada cambio, con el texto de antes y el de después."""
    try:
        h = de_pregunta(pid)
    except Exception as e:
        st.caption(f"No se ha podido leer el historial: {e}")
        return
    if h.empty:
        st.caption("Sin cambios registrados. (El historial empezó a guardarse en noviembre de 2026: los cambios "
                   "anteriores no constan.)")
        return
    for f, g in h.groupby("Fecha", sort=False):
        r0 = g.iloc[0]
        st.markdown(f"<div class='hi-r'><b>{r0['Nombre']}</b> · {_fecha_es(f)} {str(f)[11:16]} · {resumen_cambio(g)}"
                    + (f"<div class='hi-o'>{r0['Origen']}</div>" if r0["Origen"] else "") + "</div>",
                    unsafe_allow_html=True)
        for j, r in enumerate(g[g["Accion"] == "modificada"].to_dict("records")):
            with st.expander(f"Ver {etiqueta(r['Campo'])}: antes y después"):
                st.markdown(f"<div class='rv-del'>{_esc(r['Antes']) or '<i>(vacío)</i>'}</div>"
                            f"<div class='rv-ins'>{_esc(r['Despues']) or '<i>(vacío)</i>'}</div>", unsafe_allow_html=True)
                if r["Hoja"] != DEV_SHEET and st.button("Volver a lo de antes", key=f"hi_rs_{k}_{pid}_{f}_{j}",
                                                        help="Restaura este campo al texto anterior"):
                    if poner_campo(pid, r["Campo"], r["Antes"], origen=f"Restaurado desde el historial ({_fecha_es(f)})"):
                        from app_theme import notify
                        notify("Campo restaurado.")
                        st.rerun()


def _esc(s: str) -> str:
    import html
    return html.escape(str(s or "")).replace("\n", "<br>")


_MTIME = _os_mt.path.getmtime(__file__)
