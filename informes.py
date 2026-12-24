"""Excel de notas para la revisión con los alumnos e informes individuales (se generan al descargar; nada se guarda).

Cada alumno ve sus respuestas en el orden y las letras de SU modelo (lo que tuvo delante); el acierto se decide con la
misma corrección del análisis (clave, decisiones de anular o dar por buenas…).
"""
import io

import numpy as np
import pandas as pd

LETRAS = "ABCD"


def _dif(d) -> str:
    d = str(d or "").lower().replace("á", "a").replace("í", "i")
    return "Fácil" if d.startswith("facil") else ("Difícil" if d.startswith("dificil") else "Media")


def detalle(sub_al: pd.DataFrame, M: np.ndarray, acc: list, info: dict | None, vista: str, base_m: str,
            claves: dict, banco: dict, nombres: pd.DataFrame) -> list:
    """Por alumno: {Alumno, DNI, Modelo, filas: [(nº, su respuesta, correcta, estado, revisada, pid)], meta...}.
    estado: 'correcta' | 'incorrecta' | 'blanco' | 'anulada'."""
    pos_base = {}
    if info is not None and info.get("posiciones", {}).get(base_m):
        pos_base = {pid: j for j, pid in enumerate(info["posiciones"][base_m])}
    out = []
    for i, (_, a) in enumerate(sub_al.reset_index(drop=True).iterrows()):
        v = a.get("Modelo") or base_m
        clave_v = claves.get(v, "")
        resp = str(a.get("Resp", ""))
        rev = {int(x) for x in str(a.get("Revisadas", "") or "").split(",") if x.strip().isdigit()}
        filas = []
        n = len(clave_v) if clave_v else M.shape[1]
        for p in range(n):
            pid = ""
            if vista == "Unificado" and info is not None:
                pid = info["posiciones"].get(v, [""] * n)[p] if p < len(info["posiciones"].get(v, [])) else ""
                j = pos_base.get(pid)
            else:
                j = p
                if info is not None and info.get("posiciones", {}).get(v):
                    pid = info["posiciones"][v][p] if p < len(info["posiciones"][v]) else ""
            if j is None or j >= M.shape[1]:
                continue
            L = resp[p].upper() if p < len(resp) and resp[p].upper() in LETRAS else ""
            ac = acc[j]
            if ac is None:
                est = "anulada"
            elif ac == set(LETRAS):
                est = "correcta"
            elif not M[i, j]:
                est = "blanco"
            else:
                est = "correcta" if M[i, j] in ac else "incorrecta"
            filas.append((p + 1, L, clave_v[p] if p < len(clave_v) else "", est, (p + 1) in rev, pid))
        nm = nombres.iloc[i] if i < len(nombres) else {"Alumno": a.get("Alumno", ""), "DNI": a.get("DNI", "")}
        out.append({"Alumno": nm["Alumno"], "DNI": nm["DNI"], "Modelo": v, "filas": filas})
    for al in out:
        cat = {"dif": {}, "bloque": {}, "tema": {}}
        for _, _, _, est, _, pid in al["filas"]:
            if est == "anulada":
                continue
            q = banco.get(pid, {})
            for clave_c, val in (("dif", _dif(q.get("dificultad"))), ("bloque", str(q.get("bloque", "") or "—")),
                                 ("tema", f"{q.get('bloque', '')} · T{str(q.get('Tema', '')).removesuffix('.0')}" if q else "—")):
                c = cat[clave_c].setdefault(val, [0, 0])
                c[1] += 1
                c[0] += est == "correcta"
        al["cat"] = cat
    return out


def _pct(a, n):
    return round(100 * a / n) if n else 0


# ── Clave de cada alumno (para casar filas entre hojas y archivos) ─────────────
def doc_clave(doc) -> str:
    d = "".join(ch for ch in str(doc or "").upper() if ch.isalnum())
    if len(d) == 9 and d[-1].isalpha():
        d = d[:-1]
    return d


def clave_alumno(alumno, dni) -> str:
    d = doc_clave(dni) if str(dni or "").lower() not in ("", "nan", "none") else ""
    return d or ("nom:" + " ".join(str(alumno or "").lower().split()))


def num(v):
    """Nota escrita a mano (1,5 · 1.5 · vacía) → float o None."""
    if v is None:
        return None
    if isinstance(v, (int, float, np.integer, np.floating)):
        return None if v != v else float(v)
    t = str(v).strip().replace(",", ".")
    if t.lower() in ("", "nan", "none", "—", "-", "·"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def g(x) -> str:
    return f"{x:g}".replace(".", ",")


DATOS = "Datos de la app"          # hoja oculta: respuestas tal cual, para volver a cargar el Excel
_CAB_DEV = r"^\s*(D\d+)\s*\(\s*([\d.,]+)\s*pt\s*\)\s*$"


def nota_desarrollo(vals: dict, dev_cols: list):
    """Puntos obtenidos ÷ puntos posibles × 10; None si falta alguna pregunta por corregir."""
    if not dev_cols:
        return None
    v = [vals.get(lab) for lab, _ in dev_cols]
    if any(x is None for x in v):
        return None
    tot = sum(mx for _, mx in dev_cols)
    return 10 * sum(v) / tot if tot else None


def excel(notas: pd.DataFrame, det: list, preguntas: pd.DataFrame | None, claves: dict,
          dev_cols: list | None = None, dev: dict | None = None, datos: pd.DataFrame | None = None) -> bytes:
    """Excel con Notas (acta), Respuestas (para la revisión), Por alumno (dificultad, bloque, tema) y Preguntas.
    dev_cols [(«D1», máx)] añade las columnas de desarrollo (vacías o con lo que haya en dev {clave: {«D1»: x}})
    y la «Nota desarrollo» con fórmula. datos: hoja oculta para volver a cargar el Excel en la app."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    VERDE, ROJO, GRIS, AMAR = "D9F0E0", "F8D7D3", "EEEEEE", "FFF2CC"
    buf = io.BytesIO()
    n_max = max((len(d["filas"]) for d in det), default=0)
    notas = notas.copy()
    dev_cols = list(dev_cols or [])
    if dev_cols:
        ks = [clave_alumno(a, d) for a, d in zip(notas.get("Alumno", [""] * len(notas)), notas.get("DNI", [""] * len(notas)))]
        for lab, mx in dev_cols:
            notas[f"{lab} ({g(mx)} pt)"] = [(dev or {}).get(k, {}).get(lab) for k in ks]
        notas["Nota desarrollo"] = None
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        notas.to_excel(w, index=False, sheet_name="Notas")
        if dev_cols:
            ws = w.book["Notas"]
            c0 = list(notas.columns).index(f"{dev_cols[0][0]} ({g(dev_cols[0][1])} pt)") + 1
            c1 = c0 + len(dev_cols) - 1
            cn = c1 + 1
            tot = sum(mx for _, mx in dev_cols)
            L0, L1 = get_column_letter(c0), get_column_letter(c1)
            amar = PatternFill("solid", fgColor="FFF8E1")
            for r in range(2, len(notas) + 2):
                ws.cell(r, cn).value = f'=IF(COUNTBLANK({L0}{r}:{L1}{r})>0,"",ROUND(SUM({L0}{r}:{L1}{r})/{tot}*10,2))'
                for c in range(c0, c1 + 1):
                    ws.cell(r, c).fill = amar
            for c in range(c0, cn + 1):
                ws.column_dimensions[get_column_letter(c)].width = 12
        # ── Respuestas: una fila por alumno, en el orden de su modelo ──
        ws = w.book.create_sheet("Respuestas")
        cab = ["Alumno", "DNI", "Modelo"] + [f"P{p}" for p in range(1, n_max + 1)]
        ws.append(cab)
        for m in sorted(claves):
            ws.append([f"Clave del modelo {m}", "", m] + list(claves[m]))
            for c in ws[ws.max_row]:
                c.font = Font(bold=True, color="1D4A94")
        ws.append([])
        fills = {"correcta": PatternFill("solid", fgColor=VERDE), "incorrecta": PatternFill("solid", fgColor=ROJO),
                 "blanco": PatternFill("solid", fgColor=GRIS), "anulada": PatternFill("solid", fgColor=AMAR)}
        for d in sorted(det, key=lambda x: str(x["Alumno"] or "~").lower()):
            ws.append([d["Alumno"], d["DNI"], d["Modelo"]] + [(L or "·") + ("*" if rev else "") for _, L, _, _, rev, _ in d["filas"]])
            for (nq, L, _, est, rev, _), c in zip(d["filas"], ws[ws.max_row][3:]):
                c.fill = fills[est]
                c.alignment = Alignment(horizontal="center")
        ws.append([])
        ws.append(["Verde: correcta · rojo: incorrecta · gris: en blanco · amarillo: pregunta anulada · "
                   "* respuesta decidida por el profesor al revisar la hoja · · en blanco"])
        ws.column_dimensions["A"].width = 34
        for k in range(4, 4 + n_max):
            ws.column_dimensions[get_column_letter(k)].width = 5
        ws.freeze_panes = "D2"
        # ── Por alumno: aciertos por dificultad, bloque y tema ──
        cats = {"dif": sorted({k for d in det for k in d["cat"]["dif"]}, key=["Fácil", "Media", "Difícil"].index),
                "bloque": sorted({k for d in det for k in d["cat"]["bloque"]}),
                "tema": sorted({k for d in det for k in d["cat"]["tema"]})}
        filas = []
        for d in sorted(det, key=lambda x: str(x["Alumno"] or "~").lower()):
            f = {"Alumno": d["Alumno"], "DNI": d["DNI"], "Modelo": d["Modelo"]}
            _e = [x[3] for x in d["filas"] if x[3] != "anulada"]
            f["Total (% acierto)"] = _pct(_e.count("correcta"), len(_e))
            for gk, pref in (("dif", ""), ("bloque", ""), ("tema", "")):
                for k in cats[gk]:
                    a, n = d["cat"][gk].get(k, [0, 0])
                    f[f"{k} (% acierto)"] = _pct(a, n) if n else None
            filas.append(f)
        pd.DataFrame(filas).to_excel(w, index=False, sheet_name="Por alumno")
        if preguntas is not None and not preguntas.empty:
            preguntas.to_excel(w, index=False, sheet_name="Preguntas")
        for nombre in w.book.sheetnames:
            for c in w.book[nombre][1]:
                c.font = Font(bold=True)
        if datos is not None and not datos.empty:
            datos.to_excel(w, index=False, sheet_name=DATOS)
            w.book[DATOS].sheet_state = "hidden"
            for c in w.book[DATOS][1]:
                c.font = Font(bold=True)
        if datos is not None and not datos.empty:      # que se abra por «Notas», no por la hoja oculta
            w.book.active = w.book.sheetnames.index("Notas")
    return buf.getvalue()


def leer(data: bytes) -> dict | None:
    """Excel de notas descargado de la app → {"meta", "alumnos", "dev_cols", "dev"}; None si no es uno de ellos."""
    import re
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return None
    if DATOS not in wb.sheetnames or "Notas" not in wb.sheetnames:
        return None
    filas = list(wb[DATOS].iter_rows(values_only=True))
    if not filas:
        return None
    cab = [str(c or "") for c in filas[0]]
    al = pd.DataFrame([list(f) + [None] * (len(cab) - len(f)) for f in filas[1:] if any(x not in (None, "") for x in f)],
                      columns=cab)
    for c in ("Alumno", "DNI", "Ver", "Resp", "Revisadas", "Origen"):
        if c not in al.columns:
            al[c] = ""
        al[c] = al[c].map(lambda x: "" if x is None or str(x) in ("nan", "None") else str(x))
    al["Resp"] = al["Resp"].map(lambda r: r.replace("·", " "))
    al["Total"] = float("nan")
    origen = next((o for o in al["Origen"] if o), "corrector")
    # columnas de desarrollo de la hoja «Notas» (lo que hayas escrito a mano)
    nf = list(wb["Notas"].iter_rows(values_only=True))
    dev_cols, dev = [], {}
    if nf:
        h = [str(c or "") for c in nf[0]]
        idx = []
        for j, t in enumerate(h):
            m = re.match(_CAB_DEV, t)
            if m:
                mx = num(m.group(2))
                dev_cols.append((m.group(1), mx if mx is not None else 1.0))
                idx.append((j, m.group(1)))
        ja, jd = (h.index("Alumno") if "Alumno" in h else 0), (h.index("DNI") if "DNI" in h else 1)
        for f in nf[1:]:
            f = list(f) + [None] * (len(h) - len(f))
            if not any(x not in (None, "") for x in f):
                continue
            k = clave_alumno(f[ja], f[jd])
            dev[k] = {lab: num(f[j]) for j, lab in idx}
    return {"meta": {"origen": "notas", "de_hojas": origen == "hojas"},
            "alumnos": al[["Alumno", "DNI", "Ver", "Resp", "Total", "Revisadas"]], "dev_cols": dev_cols, "dev": dev}


def word(det: list, notas: pd.DataFrame, titulo: str) -> bytes:
    """Un documento con una página por alumno: nota, aciertos por dificultad, bloque y tema, y sus respuestas."""
    from docx import Document
    from docx.enum.text import WD_BREAK
    from docx.shared import Pt, RGBColor
    doc = Document()
    doc.styles["Normal"].font.size = Pt(10)
    nota_de = {}
    if "Nota (sobre 10)" in notas.columns:
        for _, r in notas.iterrows():
            nota_de[str(r.get("DNI", "")) or str(r.get("Alumno", ""))] = r
    COL = {"correcta": RGBColor(0x1E, 0x6B, 0x3C), "incorrecta": RGBColor(0xA3, 0x26, 0x1A),
           "blanco": RGBColor(0x5B, 0x64, 0x75), "anulada": RGBColor(0x7A, 0x4F, 0x00)}
    SIM = {"correcta": "✓", "incorrecta": "✗", "blanco": "—", "anulada": "A"}
    FON = {"correcta": "D9F0E0", "incorrecta": "F8D7D3", "blanco": "EEEEEE", "anulada": "FFF2CC"}
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def _sombra(celda, color):
        sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear"); sh.set(qn("w:color"), "auto"); sh.set(qn("w:fill"), color)
        celda._tc.get_or_add_tcPr().append(sh)
    for k, d in enumerate(sorted(det, key=lambda x: str(x["Alumno"] or "~").lower())):
        if k:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        doc.add_heading(titulo, level=2)
        r = nota_de.get(str(d["DNI"])) if str(d["DNI"]) in nota_de else nota_de.get(str(d["Alumno"]))
        p = doc.add_paragraph()
        p.add_run(f"{d['Alumno'] or 'Alumno sin identificar'}").bold = True
        p.add_run(f"   ·   DNI: {d['DNI'] or '—'}   ·   Modelo {d['Modelo']}")
        est = [f[3] for f in d["filas"]]
        nota = r["Nota (sobre 10)"] if r is not None else None
        p = doc.add_paragraph()
        _nt = str(nota).replace(".", ",") if nota is not None and nota == nota else "—"
        p.add_run(f"Nota: {_nt}").bold = True
        p.add_run(f"   ·   aciertos {est.count('correcta')} · fallos {est.count('incorrecta')} · en blanco {est.count('blanco')}"
                  + (f" · anuladas {est.count('anulada')}" if est.count("anulada") else ""))
        for g, tit in (("dif", "Por dificultad"), ("bloque", "Por bloque"), ("tema", "Por tema")):
            items = d["cat"][g]
            if not items or list(items) == ["—"]:
                continue
            _pt = doc.add_paragraph(tit)
            _pt.runs[0].bold = True
            _pt.paragraph_format.space_before = Pt(8)
            t = doc.add_table(rows=1, cols=3)
            t.style = "Light List Accent 1"
            for c, h in zip(t.rows[0].cells, ("", "Aciertos", "% acierto")):
                c.text = h
            orden = ["Fácil", "Media", "Difícil"] if g == "dif" else sorted(items)
            for kk in [x for x in orden if x in items]:
                a, n = items[kk]
                fila = t.add_row().cells
                fila[0].text, fila[1].text, fila[2].text = str(kk), f"{a} de {n}", f"{_pct(a, n)} %"
        _pr = doc.add_paragraph("Respuestas")
        _pr.runs[0].bold = True
        _pr.paragraph_format.space_before = Pt(10)
        fl = d["filas"]
        g = 3 if len(fl) > 24 else (2 if len(fl) > 10 else 1)
        nfil = -(-len(fl) // g)
        t = doc.add_table(rows=1 + nfil, cols=4 * g)
        t.style = "Table Grid"
        for gg in range(g):
            for c, h in zip(t.rows[0].cells[4 * gg:4 * gg + 4], ("Nº", "Tuya", "Correcta", "")):
                c.text = h
                c.paragraphs[0].runs[0].bold = True
        for idx, (nq, L, cor, e, rev, _) in enumerate(fl):
            gg, rr = divmod(idx, nfil)
            cs = t.rows[1 + rr].cells[4 * gg:4 * gg + 4]
            cs[0].text, cs[1].text, cs[2].text = str(nq), (L or "—") + ("*" if rev else ""), cor
            run = cs[3].paragraphs[0].add_run(SIM[e])
            run.font.color.rgb = COL[e]
            run.bold = True
            _sombra(cs[3], FON[e])
        for row in t.rows:
            for c in row.cells:
                for pp in c.paragraphs:
                    pp.paragraph_format.space_after = Pt(0)
                    for rn in pp.runs:
                        rn.font.size = Pt(9)
        doc.add_paragraph("✓ correcta · ✗ incorrecta · — en blanco · A anulada (no cuenta)").runs[0].font.size = Pt(8)
        if any(f[4] for f in d["filas"]):
            doc.add_paragraph("* Respuesta interpretada por el profesor al revisar la hoja.").runs[0].italic = True
    b = io.BytesIO()
    doc.save(b)
    return b.getvalue()


# Fecha del archivo al cargarse (ver _recarga.py)
import os as _os_mt
_MTIME = _os_mt.path.getmtime(__file__)
