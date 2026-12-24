"""Revisión con un alumno y notas de desarrollo (pestañas de Análisis).

Todo en memoria: el Excel de notas es siempre el que vale. Se carga en Análisis (o se parte del Excel del corrector),
se rellenan aquí las notas de desarrollo o se cambia algo en la revisión, y se descarga el Excel actualizado.
Solo las decisiones «para toda la clase» se pueden guardar en la base de datos (son por pregunta, sin alumnos).
"""
import numpy as np
import pandas as pd
import streamlit as st

import analisis_lib as A
import informes as INF

L = A.LETRAS
FILTROS = ("Falladas y en blanco", "Decididas al revisar la hoja", "Todas")


def _ss():
    return st.session_state


def _g(x, d=2) -> str:
    if x is None or x != x:
        return "—"
    return f"{round(float(x), d):g}".replace(".", ",")


# ══════════════════════════════════════════════════════════════════════════════
# Datos
# ══════════════════════════════════════════════════════════════════════════════
def con_lista(al: pd.DataFrame, lista) -> pd.DataFrame:
    """Nombres y documentos de la lista de GEA donde el documento coincide."""
    if lista is None or lista.empty:
        return al
    nom = {INF.doc_clave(d): (a, d) for a, d in zip(lista["Alumno"], lista["DNI"]) if INF.doc_clave(d)}
    al = al.copy()
    k = al["DNI"].astype(str).map(INF.doc_clave)
    al["Alumno"] = [nom[x][0] if x in nom else a for x, a in zip(k, al["Alumno"])]
    al["DNI"] = [nom[x][1] if x in nom else d for x, d in zip(k, al["DNI"])]
    return al


def claves_al(al: pd.DataFrame) -> list:
    return [INF.clave_alumno(a, d) for a, d in zip(al["Alumno"], al["DNI"])]


def calcular(ctx: dict, dec: dict | None = None) -> dict:
    """Detalle (en el orden y las letras de cada modelo) y puntuación de todos los alumnos."""
    al = ctx["alumnos"]
    info, claves, base, pen = ctx["info"], ctx["claves"], ctx["base"], ctx["pen"]
    dec = ctx["dec"] if dec is None else dec
    nombres = al[["Alumno", "DNI"]].reset_index(drop=True)
    if ctx["unif_ok"]:
        M, clave = A.unificar(al, info)
        acc = A.aceptadas(clave, dec)
        det = INF.detalle(al, M, acc, info, "Unificado", base, claves, ctx["banco"], nombres)
        return {"det": det, "P": A.puntuar(M, acc, pen).reset_index(drop=True), "M": M}
    det = [None] * len(al)
    P = pd.DataFrame(np.nan, index=range(len(al)), columns=["Aciertos", "Fallos", "Blancos", "Total", "Nota"])
    pos = np.arange(len(al))
    for v in sorted(al["Modelo"].astype(str).unique()):
        msk = (al["Modelo"].astype(str) == v).to_numpy()
        cv = claves.get(v, "")
        if not cv:
            continue
        sub = al[msk]
        Mv = A.respuestas_matriz(sub["Resp"].tolist(), len(cv))
        accv = A.aceptadas(cv, dec if v == base else {})
        dv = INF.detalle(sub, Mv, accv, info, v, v, claves, ctx["banco"], nombres[msk].reset_index(drop=True))
        Pv = A.puntuar(Mv, accv, pen)
        for t, i in enumerate(pos[msk]):
            det[i] = dv[t]
            P.iloc[i] = Pv.iloc[t][P.columns].to_numpy(dtype=float)
    return {"det": det, "P": P, "M": None}


def datos(ctx: dict) -> pd.DataFrame:
    """La hoja oculta del Excel: lo necesario para volver a cargarlo (respuestas tal cual)."""
    al = ctx["alumnos"]
    rev = al["Revisadas"] if "Revisadas" in al.columns else [""] * len(al)
    return pd.DataFrame({"Alumno": al["Alumno"].to_numpy(), "DNI": al["DNI"].to_numpy(), "Ver": al["Ver"].to_numpy(),
                         "Resp": [str(r).replace(" ", "·") for r in al["Resp"]],
                         "Revisadas": [("" if str(x) in ("nan", "None") else str(x)) for x in rev],
                         "Origen": ctx["origen"]})


def nota_dev(ctx: dict, k: str):
    return INF.nota_desarrollo((_ss().get("an_dev") or {}).get(k, {}), ctx["dev_cols"])


def excel_completo(ctx: dict) -> bytes:
    res = calcular(ctx)
    al = ctx["alumnos"].reset_index(drop=True)
    P, d = res["P"], int(ctx.get("dec_nota", 2))
    t = pd.DataFrame({"Alumno": al["Alumno"], "DNI": al["DNI"], "Modelo": al["Modelo"],
                      "Aciertos": P["Aciertos"].round().astype("Int64"), "Fallos": P["Fallos"].round().astype("Int64"),
                      "Blancos": P["Blancos"].round().astype("Int64"), "Puntuación": P["Total"].round(2),
                      "Nota (sobre 10)": P["Nota"].round(d)})
    lista = ctx.get("lista")
    if lista is not None and not lista.empty:
        ks = set(claves_al(t))
        npres = lista[[INF.clave_alumno(a, b) not in ks for a, b in zip(lista["Alumno"], lista["DNI"])]]
        if len(npres):
            t = pd.concat([t, pd.DataFrame({"Alumno": npres["Alumno"], "DNI": npres["DNI"], "Modelo": ""})],
                          ignore_index=True)
        t["Calificación"] = ["No presentado" if pd.isna(v) else "" for v in t["Nota (sobre 10)"]]
    t = t.sort_values("Alumno", key=lambda c: c.astype(str).str.lower().replace("", "~")).reset_index(drop=True)
    if len(ctx["claves"]) <= 1:
        t = t.drop(columns=["Modelo"])
    det = [x for x in res["det"] if x is not None]
    return INF.excel(t, det, ctx.get("preg"), ctx["claves"], ctx["dev_cols"], _ss().get("an_dev"), datos(ctx))


def _log(txt: str):
    _ss().setdefault("an_cambios", []).append(txt)


def barra_cambios(ctx: dict, key: str):
    ss = _ss()
    camb = ss.get("an_cambios") or []
    with st.container(border=True, key=f"card_rv_camb_{key}"):
        c1, c2 = st.columns([2.2, 1], vertical_alignment="center")
        with c1:
            if camb:
                st.markdown(f"**Cambios en esta sesión ({len(camb)})**")
                st.markdown("\n".join(f"- {c}" for c in camb[-8:]) + ("\n- …" if len(camb) > 8 else ""))
            else:
                st.markdown("**Sin cambios todavía.**")
            st.caption("El Excel es siempre el que vale: si cierras sin descargarlo, lo que hayas cambiado aquí se pierde "
                       "(la app no guarda datos de alumnos).")
        with c2:
            try:
                st.download_button("Descargar el Excel de notas actualizado", excel_completo(ctx), file_name="notas.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                   type="primary", use_container_width=True, key=f"rv_dl_{key}")
            except Exception as e:
                st.error(f"No se pudo preparar el Excel: {e}")


def dev_cols_cfg(ex_id) -> list:
    """Columnas de desarrollo escritas a mano para un examen que no las tiene registradas («2; 2; 1»)."""
    t = str(_ss().get(f"an_devcfg|{ex_id}", "") or "")
    vals = [INF.num(x) for x in t.replace("\n", ";").split(";") if x.strip()]
    return [(f"D{i + 1}", v) for i, v in enumerate(vals) if v]


# ══════════════════════════════════════════════════════════════════════════════
# Preguntas de desarrollo: enunciado, solución y rúbrica (solo para leer)
# ══════════════════════════════════════════════════════════════════════════════
def _ver_pregunta_dev(q: dict | None, n: int):
    import desarrollo_ui as DU
    if not q:
        st.caption("El enunciado de esta pregunta no está registrado en el examen.")
        return
    apts = q.get("subapartados") or []
    largo = len(str(q.get("txt", ""))) + sum(len(str(a.get("enunciado", ""))) + len(str(a.get("solucion", ""))) for a in apts) \
        + len(str(q.get("solucion_modelo", "")))
    DU._mathjax(DU.vista_html(q, True, n), min(620, 110 + int(largo * 0.45) + 70 * len(apts)))
    crit = DU.criterios_export(q) if q.get("criterios") else []
    if crit:
        st.markdown("**Rúbrica**  \n" + "  \n".join(f"· {c['desc'] or '(sin descripción)'} — **{DU.g(float(c.get('pts') or 0))}**"
                                                     for c in crit))
    else:
        st.caption("Esta pregunta no tiene rúbrica.")
    st.page_link("pages/1_Gestor_DB.py", label="Editar la rúbrica en el Gestor",
                 help="Gestor › Desarrollo. Mejor sin el alumno delante: la base de datos es compartida.")


# ══════════════════════════════════════════════════════════════════════════════
# Pestaña «Desarrollo»: rellenar las notas
# ══════════════════════════════════════════════════════════════════════════════
def pestana_desarrollo(ctx: dict):
    ss = _ss()
    dev_cols = ctx["dev_cols"]
    if not dev_cols:
        st.markdown("<div class='an-note'>Este examen no tiene registradas preguntas de desarrollo. Si las tiene, "
                    "indica cuánto vale cada una y aparecerán sus columnas (D1, D2…) aquí y en el Excel de notas.</div>",
                    unsafe_allow_html=True)
        wk = f"an_devcfg_w|{ctx['ex_id']}"

        def _fijar():
            ss[f"an_devcfg|{ctx['ex_id']}"] = ss.get(wk, "")
        st.text_input("Puntos de cada pregunta de desarrollo, separados por punto y coma", key=wk,
                      placeholder="Por ejemplo: 2; 2; 1", on_change=_fijar)
        return
    al = ctx["alumnos"]
    orden = sorted(range(len(al)), key=lambda i: str(al["Alumno"].iloc[i] or "~").lower())
    sub = al.iloc[orden]
    ks = claves_al(sub)
    labs = [(lab, mx, f"{lab} ({INF.g(mx)} pt)") for lab, mx in dev_cols]
    dev = ss.setdefault("an_dev", {})
    if ss.get("an_dev_seed") is None:
        ss["an_dev_seed"] = {k: dict(v) for k, v in dev.items()}
    seed = ss["an_dev_seed"]
    df = pd.DataFrame({"Alumno": sub["Alumno"].to_numpy(), "DNI": sub["DNI"].to_numpy(),
                       **{h: [seed.get(k, {}).get(lab) for k in ks] for lab, _, h in labs}})
    df[[h for _, _, h in labs]] = df[[h for _, _, h in labs]].astype(float)
    st.markdown("<div class='an-note'>Escribe los puntos de cada pregunta (o rellénalos en el Excel y súbelo). "
                "Una casilla vacía es «sin corregir», no un cero. Nota de desarrollo = puntos obtenidos ÷ puntos "
                "posibles × 10, aparte de la del test.</div>", unsafe_allow_html=True)
    c1, c2 = st.columns([1.7, 1], gap="medium")
    with c1:
        ed = st.data_editor(df, key="an_dev_ed", hide_index=True, use_container_width=True, placeholder="",
                            height=min(600, 40 + 35 * len(df)), disabled=["Alumno", "DNI"],
                            column_config={h: st.column_config.NumberColumn(h, min_value=0.0, step=0.25, format="%g")
                                           for _, _, h in labs})
        for i, k in enumerate(ks):
            dev[k] = dict(dev.get(k, {}), **{lab: INF.num(ed.iloc[i][h]) for lab, _, h in labs})
        # resumen por pregunta y avisos
        filas, avisos = [], []
        for lab, mx, h in labs:
            vals = [dev.get(k, {}).get(lab) for k in ks]
            hechos = [v for v in vals if v is not None]
            filas.append({"Pregunta": h, "Corregidas": f"{len(hechos)} de {len(ks)}",
                          "Media": _g(np.mean(hechos)) if hechos else "—",
                          "Con la máxima": sum(abs(v - mx) < 1e-9 for v in hechos)})
            for k, v, nom in zip(ks, vals, sub["Alumno"]):
                if v is not None and v > mx + 1e-9:
                    avisos.append(f"{nom or 'Sin nombre'}: {lab} = {_g(v)} pasa del máximo ({INF.g(mx)}).")
            if len(hechos) < len(ks) and hechos:
                avisos.append(f"{lab}: {len(ks) - len(hechos)} alumno(s) sin corregir.")
        st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True)
        notas = [INF.nota_desarrollo(dev.get(k, {}), dev_cols) for k in ks]
        hechas = [n for n in notas if n is not None]
        st.caption(f"Desarrollo completo de {len(hechas)} de {len(ks)} alumnos"
                   + (f" · media {_g(np.mean(hechas))} · aprueban {sum(n >= 5 for n in hechas)}" if hechas else "") + ".")
        if st.toggle("Ver la nota de desarrollo de cada alumno", key="an_dev_ver_notas"):
            falta = [", ".join(lab for lab, _, _ in labs if dev.get(k, {}).get(lab) is None) for k in ks]
            st.dataframe(pd.DataFrame({"Alumno": sub["Alumno"].to_numpy(),
                                       "Nota desarrollo": [_g(n) if n is not None else "—" for n in notas],
                                       "Sin corregir": falta}), hide_index=True, use_container_width=True)
    with c2:
        sel = st.selectbox("Pregunta", [lab for lab, _, _ in labs], key="an_dev_q",
                           format_func=lambda x: next(h for lab, _, h in labs if lab == x))
        i = [lab for lab, _, _ in labs].index(sel)
        _ver_pregunta_dev(ctx["dev_qs"][i] if i < len(ctx["dev_qs"]) else None, i + 1)
        if avisos:
            with st.container(border=True, key="card_dev_avisos"):
                st.markdown(f"**Avisos ({len(avisos)})**  \n" + "  \n".join(f"· {a}" for a in avisos[:12])
                            + ("  \n· …" if len(avisos) > 12 else ""))
    barra_cambios(ctx, "dev")


# ══════════════════════════════════════════════════════════════════════════════
# Pestaña «Revisión con un alumno»
# ══════════════════════════════════════════════════════════════════════════════
_CSS = """<style>
.rv-head{background:#2c3e50;color:#fff;border-radius:10px;padding:14px 20px;display:flex;gap:24px;align-items:center;flex-wrap:wrap}
.rv-head .nm{font-size:1.25rem;font-weight:700}.rv-head .sub{color:#d5dde5;font-size:.9rem}
.rv-head .nt{background:#ffffff1a;border-radius:10px;padding:6px 18px;text-align:center;min-width:120px}
.rv-head .nt small{display:block;color:#d5dde5;font-size:.75rem}.rv-head .nt b{font-size:1.7rem;font-family:'JetBrains Mono',monospace}
.rv-kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin:4px 0 10px}
.rv-kpi{border:1px solid var(--border-light,#dee2e6);border-radius:10px;padding:10px 14px;background:var(--bg,#fff)}
.rv-kpi small{display:block;font-weight:600;opacity:.75}.rv-kpi b{font-size:1.6rem;font-family:'JetBrains Mono',monospace}
.rv-kpi span{font-size:.75rem;opacity:.7}
.rv-bar{margin:6px 0 9px}.rv-bar div.t{display:flex;justify-content:space-between;font-size:.86rem}
.rv-bar div.b{background:#eef0f2;border-radius:4px;height:9px}.rv-bar div.b i{display:block;height:9px;border-radius:4px}
div[class*="st-key-rvm_"] button{min-height:44px;padding:2px 0;font-family:'JetBrains Mono',monospace;font-size:.8rem}
div[class*="st-key-rvm_c_"] button{background:#d9f0e0;border-color:#27ae60;color:#1e5b36}
div[class*="st-key-rvm_i_"] button{background:#f8d7d3;border-color:#c0392b;color:#7d1d12}
div[class*="st-key-rvm_b_"] button{background:#eef0f2;border-color:#9aa3ab;color:#4b5560}
div[class*="st-key-rvm_a_"] button{background:#fff2cc;border-color:#e0b54a;color:#7a4f00}
div[class*="st-key-rvop_ok_"]{border:2px solid #27ae60 !important;background:#f1faf4}
div[class*="st-key-rvop_mal_"]{border:2px solid #c0392b !important;background:#fdf1ef}
div[class*="st-key-rvop_"] p{margin-bottom:0}
div[class*="st-key-rvop_"]{height:auto !important;overflow:visible !important;padding:10px 14px 14px !important}
div[class*="st-key-rvop_"] div[data-testid="stMarkdown"],div[class*="st-key-rvop_"] div[data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
</style>"""


def _maps(ctx: dict, v: str, p: int):
    """Posición en el primer modelo (para las decisiones) y letras propias ↔ letras del primer modelo."""
    info, base = ctx["info"], ctx["base"]
    if ctx["unif_ok"]:
        try:
            pid = info["posiciones"][v][p]
            j = info["posiciones"][base].index(pid)
            pv, pb = info["perms"][v][p], info["perms"][base][j]
            o2b = {o: L[i] for i, o in enumerate(pb) if o in L}
            own2base = {L[i]: o2b.get(o, "") for i, o in enumerate(pv) if o in L and i < len(L)}
        except (KeyError, ValueError, IndexError):
            return None, {}, {}
    elif v == base:
        j, own2base = p, {x: x for x in L}
    else:
        return None, {}, {}
    return j, own2base, {b: o for o, b in own2base.items() if b}


def _opciones(ctx: dict, v: str, p: int, pid: str) -> list:
    q = ctx["banco"].get(pid) or {}
    ops = list(q.get("opciones_list") or [])
    if not ops:
        return []
    try:
        perm = ctx["info"]["perms"][v][p]
        if perm and all(c in L for c in perm[:len(ops[:4])]):
            return [ops[L.index(c)] if L.index(c) < len(ops) else "" for c in perm[:4]]
    except (TypeError, KeyError, IndexError):
        pass
    return ops[:4]


def _tema(ctx: dict, pid: str) -> str:
    q = ctx["banco"].get(pid) or {}
    b, t = str(q.get("bloque", "") or ""), str(q.get("Tema", "") or "").removesuffix(".0")
    return f"{b} · T{t}" if q else ""


def _ir(p: int, tab: str = "Preguntas del test"):
    def f():
        ss = _ss()
        ss["rv_q"] = p
        ss["rv_tab"] = tab
        if ss.get("rv_filtro") != "Todas":
            ss["rv_filtro"] = "Todas"
    return f


def _fijar_q(p: int):
    def f():
        _ss()["rv_q"] = p
    return f


def _corregir(ctx: dict, i: int, p: int, o: str, nq: int, nombre: str):
    def f():
        df = _ss()["an_data"]["alumnos"]
        idx = ctx["alumnos"].index[i]
        if "Revisadas" not in df.columns:
            df["Revisadas"] = ""
        r = str(df.at[idx, "Resp"]).ljust(p + 1)
        antes = r[p] if r[p] in L else "en blanco"
        df.at[idx, "Resp"] = r[:p] + (o if o in L else " ") + r[p + 1:]
        rv = {x for x in str(df.at[idx, "Revisadas"] or "").split(",") if x.strip().isdigit()} | {str(p + 1)}
        df.at[idx, "Revisadas"] = ",".join(sorted(rv, key=int))
        _log(f"{nombre or 'Alumno'} · pregunta {nq}: {antes} → {o if o in L else 'en blanco'} (solo este alumno)")
    return f


def _cabecera(ctx, d, P_row, k):
    nd = nota_dev(ctx, k)
    falta = [lab for lab, _ in ctx["dev_cols"] if (_ss().get("an_dev") or {}).get(k, {}).get(lab) is None]
    n_dev = len(ctx["dev_cols"])
    mod = f"Modelo <b style='color:#fff'>{d['Modelo']}</b> · " if len(ctx["claves"]) > 1 else ""
    dev_html = ""
    if n_dev:
        dev_html = (f"<div class='nt'><small>Nota de desarrollo</small><b>{_g(nd)}</b>"
                    + (f"<small>falta {', '.join(falta)}</small>" if falta and len(falta) < n_dev else
                       ("<small>sin corregir</small>" if falta else "")) + "</div>")
    st.markdown(f"<div class='rv-head'><div style='flex:1;min-width:220px'><div class='nm'>{d['Alumno'] or 'Alumno sin identificar'}</div>"
                f"<div class='sub'>{mod}{len(d['filas'])} preguntas de test"
                + (f" · {n_dev} de desarrollo" if n_dev else "") + "</div></div>"
                f"<div class='nt'><small>Nota del test</small><b>{_g(P_row['Nota'])}</b></div>{dev_html}</div>",
                unsafe_allow_html=True)


def _barras(titulo, items, orden=None):
    h = f"<b>{titulo}</b>"
    ks = [x for x in (orden or sorted(items)) if x in items]
    for kk in ks:
        a, n = items[kk]
        p = round(100 * a / n) if n else 0
        col = "#27ae60" if p >= 70 else ("#e0a030" if p >= 50 else "#c0392b")
        h += (f"<div style='margin:7px 0 10px'><div style='display:flex;justify-content:space-between;gap:8px;font-size:.86rem'>"
              f"<span>{kk}</span><span style='white-space:nowrap'>{a} de {n} · <b>{p} %</b></span></div>"
              f"<div style='background:#e6e9ec;border-radius:4px;height:9px;margin-top:3px;overflow:hidden'>"
              f"<div style='width:{max(p, 1)}%;height:9px;background:{col};border-radius:4px'></div></div></div>")
    return h


def _resultados(ctx, d, P_row):
    est = [f[3] for f in d["filas"]]
    ac, fa, bl, an = est.count("correcta"), est.count("incorrecta"), est.count("blanco"), est.count("anulada")
    pen = ctx["pen"]
    form = f"{ac} − {fa} × {_g(pen)}" if pen else f"{ac} aciertos"
    st.markdown(f"<div class='rv-kpis'>"
                f"<div class='rv-kpi'><small>Aciertos</small><b style='color:#1e7b45'>{ac}</b></div>"
                f"<div class='rv-kpi'><small>Fallos</small><b style='color:#a3261a'>{fa}</b></div>"
                f"<div class='rv-kpi'><small>En blanco</small><b>{bl}</b></div>"
                f"<div class='rv-kpi'><small>Anuladas</small><b style='color:#7a4f00'>{an}</b><span> no cuentan</span></div>"
                f"<div class='rv-kpi'><small>Puntuación</small><b>{_g(P_row['Total'])}</b><span> / {len(est) - an} · {form}</span></div>"
                f"</div>", unsafe_allow_html=True)
    st.markdown("**Sus respuestas, en el orden de su modelo** — verde acierto · rojo fallo · gris en blanco · "
                "amarillo anulada. Pulsa una para verla.")
    cod = {"correcta": "c", "incorrecta": "i", "blanco": "b", "anulada": "a"}
    for r0 in range(0, len(d["filas"]), 15):
        cols = st.columns(15, gap="small")
        for c, (t, (nq, Lr, cor, e, rev, pid)) in zip(cols, list(enumerate(d["filas"]))[r0:r0 + 15]):
            c.button(f"{nq} {(Lr or '—')}{'*' if rev else ''}", key=f"rvm_{cod[e]}_{t}", on_click=_ir(t),
                     use_container_width=True, help=f"Pregunta {nq}: {Lr or 'en blanco'} · correcta {cor}")
    b1, b2, b3 = st.columns(3, gap="medium")
    with b1.container(border=True, key="card_rv_dif"):
        st.markdown(_barras("Por dificultad", d["cat"]["dif"], ["Fácil", "Media", "Difícil"]), unsafe_allow_html=True)
    with b2.container(border=True, key="card_rv_blo"):
        st.markdown(_barras("Por bloque", {k: v for k, v in d["cat"]["bloque"].items() if k != "—"}), unsafe_allow_html=True)
    with b3.container(border=True, key="card_rv_tem"):
        st.markdown(_barras("Por tema", {k: v for k, v in d["cat"]["tema"].items() if k != "—"}), unsafe_allow_html=True)
    if any(f[4] for f in d["filas"]):
        st.caption("* respuesta decidida por el profesor al revisar la hoja.")


def _texto(t: str):
    import figuras
    if figuras.tiene(t):
        import desarrollo_ui as DU
        DU._mathjax(DU.md_html(t), 300)
    else:
        st.markdown(t)


def _preguntas(ctx, d, i, res):
    ss = _ss()
    filas = d["filas"]
    opts = [f for f in FILTROS if f != FILTROS[1] or any(x[4] for x in filas)]
    if ss.get("rv_filtro") not in opts:
        ss["rv_filtro"] = opts[0]
    with st.container(key="seg_rv_filtro"):
        filtro = st.radio("Mostrar", opts, horizontal=True, key="rv_filtro", label_visibility="collapsed")
    vis = [t for t, f in enumerate(filas) if filtro == "Todas" or (filtro == FILTROS[0] and f[3] in ("incorrecta", "blanco"))
           or (filtro == FILTROS[1] and f[4])]
    if not vis:
        st.success("No hay preguntas en este filtro: no falló ni dejó en blanco ninguna.")
        return
    cur = ss.get("rv_q")
    if cur not in vis:
        cur = vis[0]
        ss["rv_q"] = cur
    c1, c2 = st.columns([1, 2.4], gap="medium")
    with c1, st.container(height=560, key="rv_lista_q"):
        for t in vis:
            nq, Lr, cor, e, rev, pid = filas[t]
            st.button(f"{nq} · {Lr or '—'}{'*' if rev else ''} / {cor} · {_tema(ctx, pid)}", key=f"rvq_{t}",
                      type="primary" if t == cur else "secondary", use_container_width=True, on_click=_fijar_q(t))
    nq, Lr, cor, e, rev, pid = filas[cur]
    v = d["Modelo"]
    j, own2base, base2own = _maps(ctx, v, cur)
    q = ctx["banco"].get(pid) or {}
    with c2:
        h1, h2, h3 = st.columns([3, 0.6, 0.6], vertical_alignment="center")
        meta = " · ".join(x for x in (_tema(ctx, pid), str(q.get("dificultad", "") or "")) if x)
        h1.markdown(f"### Pregunta {nq}" + (f" <span style='font-size:.9rem;opacity:.7'>· {meta}</span>" if meta else ""),
                    unsafe_allow_html=True)
        k_ = vis.index(cur)
        h2.button("‹", key="rv_prev", disabled=k_ == 0, on_click=_fijar_q(vis[max(0, k_ - 1)]), use_container_width=True,
                  help="Anterior")
        h3.button("›", key="rv_next", disabled=k_ == len(vis) - 1, on_click=_fijar_q(vis[min(len(vis) - 1, k_ + 1)]),
                  use_container_width=True, help="Siguiente")
        dd = ctx["dec"].get(j) if j is not None else None
        if e == "anulada":
            st.info("Pregunta anulada para toda la clase: no cuenta en la nota.")
        elif dd and dd.get("tipo") == "buena":
            st.info("Pregunta dada por buena para toda la clase.")
        tambien = {base2own.get(dd.get("letra", ""))} if dd and dd.get("tipo") == "aceptar" else set()
        nueva = base2own.get(dd.get("letra", "")) if dd and dd.get("tipo") == "cambiar" else None
        buenas = ({nueva} if nueva else {cor}) | (tambien - {None})
        if q.get("enunciado"):
            _texto(str(q["enunciado"]))
            for oi, txt in enumerate(_opciones(ctx, v, cur, pid)):
                lt = L[oi]
                es_buena, es_suya = lt in buenas, lt == Lr
                tipo = "ok" if es_buena else ("mal" if es_suya else "n")
                lab = ("Correcta · su respuesta" if es_buena and es_suya else "Correcta" if es_buena
                       else "Su respuesta" if es_suya else "")
                with st.container(border=True, key=f"rvop_{tipo}_{cur}_{oi}"):
                    st.markdown(f"**{lt})** {txt}" + (f"  \n:{'green' if es_buena else 'red'}[**{lab}**]" if lab else ""))
            if not Lr:
                st.caption("La dejó en blanco.")
            sol = str(q.get("solucion", "") or "").strip()
            if sol and sol.lower() != "nan":
                with st.container(border=True, key=f"card_rv_sol_{cur}"):
                    st.markdown("**Solución**")
                    _texto(sol)
        else:
            st.markdown(f"Su respuesta: **{Lr or 'en blanco'}** · correcta: **{cor}**")
            st.caption("La pregunta no está en la base de datos (o el examen no guarda sus posiciones): solo se ven las letras.")
        _docente(ctx, d, i, cur, j, own2base, base2own, res)


def _docente(ctx, d, i, p, j, own2base, base2own, res):
    nq, Lr, cor, e, rev, pid = d["filas"][p]
    with st.expander("Para el docente · corregir la lectura o la pregunta", expanded=False):
        c1, c2 = st.columns(2, gap="medium")
        with c1:
            st.markdown("**Solo a este alumno**")
            st.caption("Si su marca se leyó mal. Cambia solo su nota (queda marcada con *).")
            bs = st.columns(5)
            for b, o in zip(bs, list(L) + [""]):
                b.button(o or "blanco", key=f"rvfix_{p}_{o or 'x'}", disabled=(o == Lr),
                         on_click=_corregir(ctx, i, p, o, nq, d["Alumno"]), use_container_width=True)
        with c2:
            st.markdown("**Error en la pregunta: para toda la clase**")
            if ctx.get("store") is None or j is None:
                st.caption("Las decisiones para toda la clase se toman en la vista del primer modelo del análisis "
                           "(o registra el examen).")
                return
            M = res.get("M")
            if M is not None:
                col = M[:, j]
                n = len(col)
                dist = " · ".join(f"{base2own.get(b, b)} {round(100 * (col == b).mean())} %" for b in L) + \
                       f" · blanco {round(100 * (col == '').mean())} %"
                st.caption(f"La clase ({n}): {dist}")
            acts = {"anular": "Anular", "aceptar": "Aceptar también otra letra", "buena": "Dar por buena",
                    "cambiar": "Cambiar la clave"}
            dd = ctx["dec"].get(j)
            if dd:
                st.caption(f"Decisión actual: {A.DECISIONES.get(dd['tipo'], dd['tipo'])}"
                           + (f" {base2own.get(dd.get('letra'), dd.get('letra'))}" if dd.get("letra") else ""))
            _top = list(acts) + (["quitar"] if dd else [])
            if _ss().get(f"rvdec_t_{j}") not in _top:
                _ss().pop(f"rvdec_t_{j}", None)
            tipo = st.selectbox("Decisión", _top, key=f"rvdec_t_{j}",
                                format_func=lambda x: acts.get(x, "Quitar la decisión"))
            letra = ""
            if tipo in ("aceptar", "cambiar"):
                letra = st.radio("Letra (de su modelo)", [x for x in L if x != cor], horizontal=True, key=f"rvdec_l_{j}")
            nuevo = dict(ctx["dec"])
            if tipo == "quitar":
                nuevo.pop(j, None)
            else:
                nuevo[j] = {"tipo": tipo, "letra": own2base.get(letra, "") if letra else ""}
            a0 = calcular(ctx)["P"]["Nota"].to_numpy(dtype=float)
            a1 = calcular(ctx, nuevo)["P"]["Nota"].to_numpy(dtype=float)
            cambia = int(np.nansum(np.abs(a1 - a0) > 1e-9))
            st.caption(f"Cambia la nota de {cambia} alumno(s) · aprobados {int(np.nansum(a0 >= 5))} → {int(np.nansum(a1 >= 5))}"
                       f" · media {_g(np.nanmean(a0))} → {_g(np.nanmean(a1))}")

            def aplicar():
                st_ = ctx["store"]["dec"]
                if tipo == "quitar":
                    st_.pop(j, None)
                else:
                    st_[j] = nuevo[j]
                _log(f"Pregunta {nq} (de su modelo): {acts.get(tipo, 'decisión quitada')}{' ' + letra if letra else ''} "
                     "— para toda la clase. Guárdalo también con «Guardar resultados por pregunta».")
            st.button("Aplicar a toda la clase", key=f"rvdec_ok_{j}", type="primary", on_click=aplicar)


def _desarrollo_alumno(ctx, d, k):
    ss = _ss()
    dev = ss.setdefault("an_dev", {})
    for n, (lab, mx) in enumerate(ctx["dev_cols"]):
        v = dev.get(k, {}).get(lab)
        with st.container(border=True, key=f"card_rvd_{lab}"):
            c1, c2, c3 = st.columns([3, 1, 0.9], vertical_alignment="center")
            c1.markdown(f"#### {lab}")
            c2.markdown(f"<span style='font-size:1.3rem;font-family:JetBrains Mono,monospace;font-weight:600'>"
                        f"{_g(v) if v is not None else 'sin corregir'}</span> / {INF.g(mx)}", unsafe_allow_html=True)
            ek = f"rvd_ed_{lab}"
            if c3.button("Cambiar" if v is not None else "Poner nota", key=f"rvd_b_{lab}", use_container_width=True):
                ss[ek] = not ss.get(ek)
            if ss.get(ek):
                e1, e2 = st.columns([1, 1], vertical_alignment="bottom")
                nv = e1.number_input(f"Nueva nota de {lab}", min_value=0.0, max_value=float(mx), step=0.25,
                                     value=float(v) if v is not None else 0.0, key=f"rvd_n_{lab}_{k}")
                if e2.button("Aplicar", key=f"rvd_ok_{lab}", type="primary"):
                    dev.setdefault(k, {})[lab] = float(nv)
                    ss["an_dev_seed"] = None
                    ss[ek] = False
                    _log(f"{d['Alumno'] or 'Alumno'} · {lab}: {_g(v) if v is not None else 'sin corregir'} → {_g(nv)}")
                    st.rerun()
            _ver_pregunta_dev(ctx["dev_qs"][n] if n < len(ctx["dev_qs"]) else None, n + 1)


def pestana_revision(ctx: dict):
    ss = _ss()
    st.markdown(_CSS, unsafe_allow_html=True)
    res = calcular(ctx)
    al = ctx["alumnos"].reset_index(drop=True)
    ok = [i for i in range(len(al)) if res["det"][i] is not None]
    ok.sort(key=lambda i: str(al["Alumno"].iloc[i] or "~").lower())
    if ss.get("rv_al") not in ok:
        ss.pop("rv_al", None)

    def _lbl(i):
        dni = str(al["DNI"].iloc[i] or "")
        return f"{al['Alumno'].iloc[i] or 'Sin nombre'}" + (f" · ···{dni[-4:]}" if dni else "")
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    i = c1.selectbox("Alumno", ok, key="rv_al", index=None, format_func=_lbl,
                     placeholder="Escribe parte del nombre o del DNI…")
    if ctx.get("lista") is None:
        up = c2.file_uploader("Lista de clase de GEA (para los nombres)", type=["xls", "xlsx", "csv"], key="rv_lista_up")
        if up is not None:
            try:
                import correccion_ui as CU
                ss["an_lista_mem"] = CU.leer_lista(up.getvalue())
                st.rerun()
            except Exception as e:
                st.error(str(e))
    if i is None:
        st.markdown("<div class='an-note'>Elige al alumno que viene a la revisión. Lo que cambies aquí va al Excel de "
                    "notas que descargas al terminar.</div>", unsafe_allow_html=True)
        barra_cambios(ctx, "rev")
        return
    d, P_row = res["det"][i], res["P"].iloc[i]
    k = INF.clave_alumno(d["Alumno"], d["DNI"])
    _cabecera(ctx, d, P_row, k)
    tabs = ["Resultados", "Preguntas del test"] + (["Desarrollo"] if ctx["dev_cols"] else [])
    if ss.get("rv_tab") not in tabs:
        ss["rv_tab"] = tabs[0]
    with st.container(key="seg_rv_tab"):
        tab = st.radio("Vista", tabs, horizontal=True, key="rv_tab", label_visibility="collapsed")
    if tab == "Resultados":
        _resultados(ctx, d, P_row)
    elif tab == "Preguntas del test":
        _preguntas(ctx, d, i, res)
    else:
        _desarrollo_alumno(ctx, d, k)
    barra_cambios(ctx, "rev")


# Fecha del archivo al cargarse (ver _recarga.py)
import os as _os_mt
_MTIME = _os_mt.path.getmtime(__file__)
