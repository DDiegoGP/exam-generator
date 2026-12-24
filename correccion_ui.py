"""Análisis › corregir hojas de respuestas (fotos o escaneos), con revisión del docente.

Todo vive en la sesión: fotos, recortes, nombres y DNI no se guardan en la app ni en la base de datos.
El resultado es la misma tabla que devuelve el Excel del corrector (Alumno, DNI, Ver, Resp, Total), así que el
análisis de siempre no cambia.
"""
import io
import re

import numpy as np
import pandas as pd
import streamlit as st

LETRAS = "ABCD"
OPC = ["A", "B", "C", "D", "en blanco", "nula"]


def _ss():
    return st.session_state


def _rr():
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        ctx = get_script_run_ctx()
        frag = bool(ctx and ctx.current_fragment_id and ctx.fragment_ids_this_run)
    except Exception:
        frag = False
    st.rerun(scope="fragment") if frag else st.rerun()


# ── lista de clase (GEA) ─────────────────────────────────────────────────────
def leer_lista(data: bytes) -> pd.DataFrame:
    """DataFrame[Alumno, DNI] de la lista de clase de GEA (o cualquier Excel/CSV con nombre y documento)."""
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raw = pd.read_excel(io.BytesIO(data), header=None, dtype=str, engine="xlrd")
    elif data[:2] == b"PK":
        raw = pd.read_excel(io.BytesIO(data), header=None, dtype=str, engine="openpyxl")
    else:
        raw = pd.read_csv(io.BytesIO(data), header=None, dtype=str, sep=None, engine="python")
    for i in range(min(len(raw), 30)):
        fila = [str(v).strip().lower() for v in raw.iloc[i].tolist()]
        jn = next((j for j, v in enumerate(fila) if "nombre" in v), None)
        jd = next((j for j, v in enumerate(fila) if any(w in v for w in ("documento", "dni", "nif", "nie"))), None)
        if jn is not None and jd is not None:
            d = raw.iloc[i + 1:, [jn, jd]].copy()
            d.columns = ["Alumno", "DNI"]
            d = d[d["Alumno"].notna() & (d["Alumno"].astype(str).str.strip() != "")]
            d["Alumno"] = d["Alumno"].astype(str).str.replace(r"\s+,", ",", regex=True).str.strip()
            d["DNI"] = d["DNI"].fillna("").astype(str).str.strip().str.upper()
            return d.reset_index(drop=True)
    raise ValueError("No se encuentran las columnas de nombre y documento en la lista de clase.")


# ── lectura ──────────────────────────────────────────────────────────────────
def _leer_todo(archivos, n, modelos, modo):
    import omr
    res = []
    barra = st.progress(0.0, text="Leyendo las hojas…")
    total = len(archivos)
    for a_i, f in enumerate(archivos):
        try:
            pags = omr.paginas(f.getvalue(), f.name)
        except Exception as e:
            res.append({"ok": False, "msg": str(e), "origen": f.name})
            continue
        for p_i, img in enumerate(pags):
            barra.progress(min(1.0, (a_i + (p_i + 1) / max(1, len(pags))) / max(1, total)),
                           text=f"Leyendo {f.name}" + (f" · página {p_i + 1} de {len(pags)}" if len(pags) > 1 else ""))
            r = omr.leer(img, n, modelos, modo)
            r["origen"] = f.name + (f" · pág. {p_i + 1}" if len(pags) > 1 else "")
            res.append(r)
            del img
    barra.empty()
    return res


# ── estado de cada examen ────────────────────────────────────────────────────
def _resp_final(k, r):
    dec = _ss()["omr_dec"]
    out = []
    for i, x in enumerate(r["resp"]):
        if (k, i) in dec:
            v = dec[(k, i)]
            out.append(v if v in LETRAS else " ")
        else:
            out.append(x if x in LETRAS else " ")    # una duda sin decidir cuenta como blanco hasta que se decida
    return out


def _modelo(k, r, modelos):
    return _ss()["omr_mod"].get(k) or r.get("modelo") or (modelos[0] if len(modelos) == 1 else None)


def _ident(k, r, lista):
    """(Alumno, DNI) del examen: lo elegido por el docente o, si el DNI leído está en la lista, ese alumno."""
    import omr
    ss = _ss()
    if k in ss["omr_id"]:
        return ss["omr_id"][k]
    if lista is not None and r.get("dni") and not r.get("dni_motivo"):
        c = omr.doc_clave(r["dni"])
        hit = lista[lista["DNI"].map(omr.doc_clave) == c]
        if len(hit) == 1:
            return hit.iloc[0]["Alumno"], hit.iloc[0]["DNI"]
    if lista is None and r.get("dni"):
        return "", r["dni"] + omr.letra_dni(r["dni"])
    return None


def _aciertos(resp, clave):
    return sum(1 for a, b in zip(resp, clave) if a == b and a in LETRAS)


def _estado(k, r, ctx):
    """(color, motivos). rojo: sin leer / sin identificar / repetido / modelo; naranja: dudas o correcciones."""
    if not r["ok"]:
        return "r", [r["msg"]]
    rojo, nar = [], []
    mod = _modelo(k, r, ctx["modelos"])
    if mod is None:
        rojo.append(r.get("modelo_motivo") or "falta el modelo")
    elif len(ctx["modelos"]) > 1 and k not in _ss()["omr_mod_ok"]:
        resp = _resp_final(k, r)
        punt = {m: _aciertos(resp, ctx["claves"][m]) for m in ctx["modelos"]}
        mejor = max(punt, key=punt.get)
        if mejor != mod and punt[mejor] - punt[mod] >= max(5, ctx["n"] // 4):
            rojo.append(f"¿modelo equivocado? con la clave del {mejor} acierta {punt[mejor]} y con la del {mod}, {punt[mod]}")
    idt = _ident(k, r, ctx["lista"])
    if idt is None:
        rojo.append(r.get("dni_motivo") or "sin identificar")
    elif ctx["repetidos"].get(idt[1] or idt[0], 0) > 1:
        rojo.append("este alumno aparece en más de un examen")
    pend = [i for i in r["dudas"] if (k, i) not in _ss()["omr_dec"]]
    if pend:
        nar.append(f"{len(pend)} respuesta{'s' if len(pend) != 1 else ''} dudosa{'s' if len(pend) != 1 else ''}")
    if r.get("correcciones") and k not in _ss()["omr_corr_ok"]:
        nar.append("tiene correcciones escritas")
    return ("r" if rojo else "o" if nar else "v"), rojo + nar


def _ctx(info, lista):
    ss = _ss()
    modelos = sorted(info["claves"])
    ctx = {"modelos": modelos, "claves": info["claves"], "n": len(info["claves"][modelos[0]]), "lista": lista}
    cnt = {}
    for k, r in enumerate(ss.get("omr_res") or []):
        if r["ok"]:
            idt = _ident(k, r, lista)
            if idt:
                cnt[idt[1] or idt[0]] = cnt.get(idt[1] or idt[0], 0) + 1
    ctx["repetidos"] = cnt
    return ctx


def _abrir(k):
    """El examen en el que se está trabajando sigue abierto aunque cambie su título."""
    _ss()["omr_abierto"] = k


def _decidir(k, i, v):
    _ss()["omr_dec"][(k, i)] = v
    _abrir(k)


def _al_elegido(k, kw, etiqueta_al, hay_dni):
    """El docente elige (o quita, con «—») al alumno de un examen en el desplegable."""
    ss = _ss()
    _abrir(k)
    v = ss.get(kw)
    if v == "—":
        if hay_dni:
            ss["omr_id"][k] = None       # anula la asignación por el DNI leído
        else:
            ss["omr_id"].pop(k, None)
    elif v in etiqueta_al:
        ss["omr_id"][k] = etiqueta_al[v]
    ss[f"_{kw}_act"] = v


def _dni_parecido(leido: str, lista, asignado: dict, k: int):
    """(Alumno, DNI) de la lista cuyo DNI difiere del leído en una sola cifra (las «?» valen cualquiera), si es único."""
    import omr
    a = omr.doc_clave(leido)
    cands = []
    for al, d in zip(lista["Alumno"], lista["DNI"]):
        if asignado.get(d, k) != k:
            continue
        b = omr.doc_clave(d)
        if len(b) != len(a):
            continue
        dif = sum(1 for x, y in zip(a, b) if x != y and x != "?")
        if dif <= 1:
            cands.append((al, d))
    return cands[0] if len(cands) == 1 else None


# ── pantalla ─────────────────────────────────────────────────────────────────
def reset():
    for k in [k for k in _ss().keys() if str(k).startswith("omr_")]:
        del _ss()[k]


def pantalla(info: dict, id_examen: str, modo_hoja: str = "generica"):
    ss = _ss()
    for k, v in (("omr_dec", {}), ("omr_mod", {}), ("omr_id", {}), ("omr_mod_ok", set()), ("omr_corr_ok", set())):
        ss.setdefault(k, v)
    if ss.get("omr_examen") != id_examen:
        reset()
        for k, v in (("omr_dec", {}), ("omr_mod", {}), ("omr_id", {}), ("omr_mod_ok", set()), ("omr_corr_ok", set())):
            ss[k] = v
        ss["omr_examen"] = id_examen
    modelos = sorted(info["claves"])
    n = len(info["claves"][modelos[0]])
    with st.container(border=True, key="card_omr_up"):
        st.markdown("<div class='exp-paso'>① Hojas de respuestas</div>", unsafe_allow_html=True)
        c1, c2 = st.columns([1.4, 1], gap="medium")
        ups = c1.file_uploader("Fotos o escaneos (PDF con una hoja por página, o imágenes JPG/PNG)",
                               type=["pdf", "jpg", "jpeg", "png"], accept_multiple_files=True, key="omr_up")
        lup = c2.file_uploader("Lista de clase de GEA (opcional, para identificar a los alumnos)",
                               type=["xls", "xlsx", "csv"], key="omr_lista_up")
        st.caption("🔒 Las fotos, los nombres y los DNI solo se usan en esta sesión: no se guardan en la app ni en la base "
                   "de datos. Conserva tú el escaneo original, por si hay revisiones.")
        lista = None
        if lup is not None:
            try:
                lista = leer_lista(lup.getvalue())
                c2.caption(f"✓ {len(lista)} alumnos en la lista")
            except Exception as e:
                c2.error(str(e))
        firma = tuple((f.name, f.size) for f in (ups or []))
        if ups and ss.get("omr_firma") != firma:
            if st.button(f"Leer {len(ups)} archivo{'s' if len(ups) != 1 else ''}", type="primary", key="omr_leer"):
                for k in ("omr_dec", "omr_mod", "omr_id"):
                    ss[k] = {}
                ss["omr_mod_ok"], ss["omr_corr_ok"] = set(), set()
                ss["omr_res"] = _leer_todo(ups, n, modelos, modo_hoja)
                ss["omr_firma"] = firma
                st.rerun()
    if not ss.get("omr_res"):
        st.info(f"Sube las hojas de respuestas del examen ({n} preguntas, modelo{'s' if len(modelos) > 1 else ''} "
                f"{', '.join(modelos)}) y pulsa «Leer».")
        return
    _revision(info, lista)


@st.fragment
def _revision(info, lista):
    ss = _ss()
    res = ss["omr_res"]
    ctx = _ctx(info, lista)
    estados = [_estado(k, r, ctx) for k, r in enumerate(res)]
    n_r = sum(1 for e in estados if e[0] == "r")
    n_o = sum(1 for e in estados if e[0] == "o")
    n_v = sum(1 for e in estados if e[0] == "v")
    st.markdown("<div class='exp-paso' style='margin-top:10px'>② Revisión</div>", unsafe_allow_html=True)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Exámenes", len(res))
    m2.metric("🟢 Listos", n_v)
    m3.metric("🟠 Dudas por revisar", n_o)
    m4.metric("🔴 Necesitan atención", n_r)
    if lista is not None:
        idts = [_ident(k, r, lista) for k, r in enumerate(res) if r["ok"]]
        ids = {i[1] for i in idts if i}
        nop = lista[~lista["DNI"].isin(ids)]
        sin_id = sum(1 for i in idts if not i)
        if len(nop):
            tit = (f"No presentados · {len(nop)}" if not sin_id else
                   f"Alumnos de la lista sin examen asignado · {len(nop)} (quedan {sin_id} exámenes por identificar)")
            with st.expander(tit):
                st.markdown("".join(f"<div>{a}</div>" for a in nop["Alumno"]), unsafe_allow_html=True)
    f1, f2 = st.columns([2.4, 1], vertical_alignment="center")
    with f1.container(key="seg_omr_f"):
        filtro = st.radio("Ver", ["Necesitan atención", "Todos", "Revisados"], horizontal=True, key="omr_filtro",
                          label_visibility="collapsed")
    ver_ok = f2.toggle("Mostrar la respuesta correcta", key="omr_ver_correcta",
                       help="Oculta por defecto, para que no influya al interpretar una marca dudosa.")
    pendientes = [k for k, e in enumerate(estados) if e[0] != "v"]
    # quién está asignado a cada examen: un alumno ya asignado no se ofrece en los demás exámenes
    asignado = {}
    if lista is not None:
        for kk, rr in enumerate(res):
            if rr["ok"]:
                ii = _ident(kk, rr, lista)
                if ii and ii[1]:
                    asignado.setdefault(ii[1], kk)
    etiqueta_al = {f"{a} · {d}": (a, d) for a, d in zip(lista["Alumno"], lista["DNI"])} if lista is not None else {}
    for k, (r, (col, motivos)) in enumerate(zip(res, estados)):
        if filtro == "Necesitan atención" and col == "v":
            continue
        if filtro == "Revisados" and col != "v":
            continue
        icon = {"r": ":red[●]", "o": ":orange[●]", "v": ":green[●]"}[col]
        idt = _ident(k, r, lista) if r["ok"] else None
        quien = (idt[0] or idt[1]) if idt else "sin identificar"
        mod = _modelo(k, r, ctx["modelos"]) if r["ok"] else None
        txt = ""
        if r["ok"] and mod:
            ac = _aciertos(_resp_final(k, r), ctx["claves"][mod])
            txt = f" · {ac} aciertos"
        with st.expander(f"{icon} Examen {k + 1} · {quien}{txt}" + (f" · {' · '.join(motivos)}" if motivos else ""),
                         expanded=ss.get("omr_abierto") == k):
            st.caption(r.get("origen", ""))
            if not r["ok"]:
                st.error(f"No se ha podido leer: {r['msg']}. Vuelve a fotografiarla (recta, entera y con luz) o "
                         "mete sus respuestas en el Excel del corrector.")
                continue
            img = r["img"]
            a, b = st.columns([1.15, 1], gap="large")
            with a:
                st.image(img["rejilla"], caption="Verde: marcada · rojo/naranja: dudosa · gris: en blanco",
                         use_container_width=True)
            with b:
                # identificación
                st.markdown("**Alumno**")
                if img.get("nombre"):     # el nombre escrito por el alumno, junto al desplegable
                    st.image(img["nombre"], caption="Nombre escrito en la hoja", use_container_width=True)
                if idt and idt[0]:
                    st.markdown(f"<div class='omr-lista'>En la lista: <b>{idt[0]}</b> · {idt[1]}</div>", unsafe_allow_html=True)
                if img.get("dni"):
                    st.image(img["dni"], width=230)
                if r.get("dni"):
                    st.caption(f"DNI leído: {r['dni']}" + (f" ({r['dni_motivo']})" if r.get("dni_motivo") else ""))
                if etiqueta_al:
                    ops = ["—"] + [e for e, (_, d) in etiqueta_al.items() if asignado.get(d, k) == k]
                    act = next((e for e in ops if idt and e.endswith(f"· {idt[1]}")), "—")
                    kw = f"omr_al_{k}"
                    if ss.get(kw) not in ops or ss.get(f"_{kw}_act") != act:   # que refleje la asignación actual
                        ss[kw] = act
                    ss[f"_{kw}_act"] = act
                    st.selectbox("Alumno de la lista (escribe parte del apellido para buscar)", ops, key=kw,
                                 on_change=_al_elegido, args=(k, kw, etiqueta_al, bool(r.get("dni"))),
                                 help="Solo salen los alumnos que aún no están en otro examen. Para corregir una "
                                      "asignación, elige «—» o al alumno correcto: el anterior vuelve a la lista.")
                    # DNI parecido: se diferencia en una cifra (o en las que no se leen) de un alumno sin asignar
                    if idt is None and r.get("dni"):
                        sug = _dni_parecido(r["dni"], lista, asignado, k)
                        if sug is not None and st.button(f"¿Es {sug[0]}? (DNI parecido: {sug[1]})", key=f"omr_sug_{k}"):
                            ss["omr_id"][k] = sug
                            _abrir(k); _rr()
                else:
                    v = st.text_input("Alumno o DNI", value=(idt[0] or idt[1]) if idt else "", key=f"omr_txt_{k}",
                                      placeholder="sin lista de clase: escribe el nombre o el DNI")
                    if v.strip() and (not idt or v.strip() != (idt[0] or idt[1])):
                        ss["omr_id"][k] = (v.strip(), v.strip())
                # modelo
                if len(ctx["modelos"]) > 1:
                    if img.get("modelo"):
                        st.image(img["modelo"], width=160)
                    opts = ["—"] + ctx["modelos"]
                    mv = st.selectbox("Modelo", opts, index=opts.index(mod) if mod in opts else 0, key=f"omr_m_{k}")
                    if mv != (mod or "—"):
                        if mv == "—":
                            ss["omr_mod"].pop(k, None)
                        else:
                            ss["omr_mod"][k] = mv
                        ss["omr_mod_ok"].add(k)
                        _abrir(k); _rr()
                    if any("modelo equivocado" in m for m in motivos) and st.button("El modelo es correcto", key=f"omr_mok_{k}"):
                        ss["omr_mod_ok"].add(k); _abrir(k); _rr()
                # respuestas leídas
                rf = _resp_final(k, r)
                st.markdown("**Respuestas:** `" + " ".join(f"{i + 1}{x if x != ' ' else '·'}" for i, x in enumerate(rf)) + "`")
            # correcciones escritas
            if r.get("correcciones"):
                st.markdown("**Correcciones escritas por el alumno** — aplícalas abajo, en «Cambiar una respuesta».")
                if img.get("correcciones"):
                    st.image(img["correcciones"], use_container_width=True)
                if k not in ss["omr_corr_ok"] and st.button("Correcciones aplicadas", type="primary", key=f"omr_cok_{k}"):
                    ss["omr_corr_ok"].add(k); _abrir(k); _rr()
            clave = ctx["claves"].get(mod or ctx["modelos"][0], "")
            # dudas: un clic decide
            pend_k = [i for i in r["dudas"] if (k, i) not in ss["omr_dec"]]
            if r["dudas"]:
                st.divider()
                h1, h2 = st.columns([3, 1.4], vertical_alignment="center")
                h1.markdown(f"**Respuestas dudosas** · {len(r['dudas']) - len(pend_k)} de {len(r['dudas'])} decididas")
                if pend_k and h2.button("Aceptar las sugerencias", key=f"omr_all_{k}", use_container_width=True,
                                        help="Da por buena la sugerencia de la app en todas las dudas pendientes de este examen"):
                    for i in pend_k:
                        s_ = r["resp"][i].upper().strip()
                        ss["omr_dec"][(k, i)] = s_ if s_ in LETRAS else "en blanco"
                    _abrir(k); _rr()
            for i, motivo in r["dudas"].items():
                sug = r["resp"][i].upper().strip()
                sug = sug if sug in LETRAS else "en blanco"
                hecha = ss["omr_dec"].get((k, i))
                st.markdown(f"**Pregunta {i + 1}** · {motivo} · la app sugiere **{sug}**"
                            + (f" · correcta: **{clave[i]}**" if ver_ok and i < len(clave) else "")
                            + (f" · :green[✓ decidida: {hecha}]" if hecha else ""))
                c1, c2 = st.columns([1.25, 1], vertical_alignment="center")
                if img.get(f"p{i}"):
                    c1.image(img[f"p{i}"], width=380)
                with c2.container(horizontal=True, gap="small", key=f"omr_bt_{k}_{i}"):
                    for o in OPC:
                        elegido = hecha == o if hecha else o == sug
                        st.button(o, key=f"omr_b_{k}_{i}_{o}", type="primary" if elegido else "secondary",
                                  on_click=_decidir, args=(k, i, o))
            # cambiar cualquier respuesta (lectura equivocada, correcciones escritas)
            with st.expander("Cambiar una respuesta", expanded=bool(r.get("correcciones")) and k not in ss["omr_corr_ok"]):
                c1, c2 = st.columns([1, 3], vertical_alignment="center")
                q = int(c1.number_input("Pregunta", 1, ctx["n"], 1, key=f"omr_cq_{k}", on_change=_abrir, args=(k,))) - 1
                actual = _resp_final(k, r)[q]
                c2.markdown(f"Ahora: **{actual if actual in LETRAS else 'en blanco'}**"
                            + (f" · correcta: **{clave[q]}**" if ver_ok and q < len(clave) else ""))
                if img.get(f"p{q}"):
                    st.image(img[f"p{q}"], width=360)
                with st.container(horizontal=True, gap="small", key=f"omr_cb_{k}"):
                    for o in OPC:
                        st.button(o, key=f"omr_c_{k}_{o}", on_click=_decidir, args=(k, q, o))
            # siguiente
            sig = next((x for x in pendientes if x > k), None) if pendientes else None
            if sig is not None:
                st.button(f"Siguiente examen pendiente (examen {sig + 1}) ›", key=f"omr_sig_{k}", on_click=_abrir, args=(sig,))
    # ── pasar al análisis ──
    st.divider()
    listos = [k for k, (r, e) in enumerate(zip(res, estados)) if r["ok"]]
    pend = n_r + n_o
    c1, c2 = st.columns([3, 1.4], vertical_alignment="center")
    c1.markdown(f"**{len(listos)} exámenes leídos.** " + (
        f"Quedan {pend} con cosas por revisar: las dudas sin decidir cuentan como en blanco." if pend else
        "Todo revisado."))
    if c2.button("Pasar al análisis ›", type="primary", key="omr_fin", use_container_width=True,
                 disabled=not listos):
        filas = []
        for k in listos:
            r = res[k]
            idt = _ident(k, r, lista) or ("", "")
            filas.append({"Alumno": idt[0], "DNI": idt[1], "Ver": _modelo(k, r, ctx["modelos"]) or ctx["modelos"][0],
                          "Resp": "".join(_resp_final(k, r)), "Total": float("nan"),
                          "Revisadas": ",".join(str(i + 1) for (kk, i) in ss["omr_dec"] if kk == k)})
        ss["an_data"] = {"meta": {"origen": "hojas", "n_hojas": len(res)}, "alumnos": pd.DataFrame(filas)}
        ss["an_lista"] = lista
        ss["an_dev"], ss["an_dev_cols_xl"], ss["an_cambios"], ss["an_dev_seed"] = {}, None, [], None
        ss["omr_listo"] = True
        st.rerun()


# Fecha del archivo al cargarse (ver _recarga.py)
import os as _os_mt
_MTIME = _os_mt.path.getmtime(__file__)
