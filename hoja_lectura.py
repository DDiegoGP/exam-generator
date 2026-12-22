"""Hoja de respuestas para corregir con la app (lectura de fotos o escaneos).

Un único sitio define la geometría de la hoja (en mm, origen abajo a la izquierda de un A4): con ella se dibuja el
LaTeX y con ella se leerán las fotos (las cuatro marcas de esquina permiten enderezar la imagen y situar cada círculo).
"""
import math

ANCHO, ALTO = 210.0, 297.0
MARCA = 8.0                                     # lado de las marcas de esquina
MARCAS = [(10.0, 10.0), (192.0, 10.0), (10.0, 279.0), (192.0, 279.0)]   # esquina inferior izquierda de cada marca
LETRAS = "ABCD"
R_RESP = 2.2                                    # radio de los círculos de respuesta
R_DNI = 1.75
_COL_X0, _COL_PASO, _OPC_PASO = 22.0, 58.0, 8.0
_Y_CAB_RESP = 163.0                             # fila de letras A B C D
_Y_PRIMERA = 160.5                              # referencia de la primera fila (la fila i está en _Y_PRIMERA - i·paso)
_ALTO_RESP = 118.0                              # alto disponible para las filas de respuestas


def layout(n_preg: int, modelos: list | None = None, modo: str = "generica") -> dict:
    """Geometría de la hoja. modo: 'generica' (el alumno marca el modelo), 'por_modelo' (impreso) o 'unico'."""
    modelos = list(modelos or ["A"])
    if len(modelos) <= 1:
        modo = "unico"
    por_col = 15 if n_preg <= 45 else int(math.ceil(n_preg / 3))
    paso = min(7.6, _ALTO_RESP / por_col)
    resp = []
    for q in range(n_preg):
        col, fila = divmod(q, por_col)
        x0 = _COL_X0 + col * _COL_PASO
        y = _Y_PRIMERA - (fila + 1) * paso
        resp.append([(x0 + 12 + k * _OPC_PASO, y) for k in range(4)])
    dni = {"nie": [(25.0, 219 - k * 4.6) for k in range(3)],
           "cifras": [[(35 + c * 6.0, 219 - d * 4.6) for d in range(10)] for c in range(8)]}
    mod = None
    if modo == "generica":
        x_ini = 162 - (len(modelos) - 1) * 4.0
        mod = [(x_ini + i * 8.0, 268.0) for i in range(len(modelos))]
    elif modo == "por_modelo":
        mod = [(147 + i * 8.2, 264.2) for i in range(4)]          # rectángulos del código (esquina inf. izq., 5×3 mm)
    return {"n": n_preg, "modelos": modelos, "modo": modo, "por_col": por_col, "paso": paso,
            "resp": resp, "dni": dni, "modelo": mod, "n_col": int(math.ceil(n_preg / por_col)) if n_preg else 0,
            "correcciones": [(26 + i * 41.0, 27.0) for i in range(4)]}


def _esc(t: str) -> str:
    import examen_lib_latex as lib
    return lib._escape_latex(str(t or ""))


def tex(cfg: dict, n_preg: int, modelos: list | None = None, modo: str = "generica", letra: str = "") -> str:
    """LaTeX de la hoja (un documento A4 independiente). letra: el modelo impreso, si modo='por_modelo'."""
    L = layout(n_preg, modelos, modo)
    d = []
    a = d.append
    for x, y in MARCAS:
        a(rf"\fill ({x},{y}) rectangle ++({MARCA},{MARCA});")
    a(r"\node[anchor=north west, font=\Large\bfseries] at (22,286) {HOJA DE RESPUESTAS};")
    a(rf"\node[anchor=north west, font=\normalsize, text width=120mm] at (22,279) {{{_esc(cfg.get('titulo_asignatura', ''))}}};")
    sub = " · ".join(x for x in (cfg.get("tipo_examen", ""), cfg.get("fecha", "")) if str(x).strip())
    a(rf"\node[anchor=north west, font=\small, text=black!70] at (22,272.5) {{{_esc(sub)}}};")
    # zona del modelo
    if L["modo"] == "generica":
        a(r"\draw[line width=.8pt] (140,261) rectangle (184,286);")
        a(r"\node[font=\scriptsize\bfseries] at (162,282.5) {MODELO};")
        a(r"\node[font=\tiny, text=black!70] at (162,279) {rellene el de su examen};")
        for (x, y), l in zip(L["modelo"], L["modelos"]):
            a(rf"\node[font=\small\bfseries] at ({x},{y + 5.2}) {{{l}}};")
            a(rf"\draw[line width=.6pt, fill=white] ({x},{y}) circle ({R_RESP});")
    elif L["modo"] == "por_modelo":
        a(r"\draw[line width=1pt] (144,262) rectangle (180,286);")
        a(r"\node[font=\scriptsize\bfseries] at (162,282.5) {MODELO};")
        a(rf"\node[font=\fontsize{{26}}{{26}}\selectfont\bfseries] at (162,272.5) {{{letra}}};")
        pos = LETRAS.index(letra) if letra in LETRAS else 0
        for i, (x, y) in enumerate(L["modelo"]):
            a(rf"\{'fill' if i == pos else 'draw[line width=.5pt]'} ({x},{y}) rectangle ++(5,3);")
    # datos del alumno
    a(r"\node[anchor=west, font=\small\bfseries] at (22,255) {Apellidos y nombre};")
    a(r"\draw (56,253.5) -- (188,253.5);")
    a(r"\node[anchor=west, font=\small\bfseries] at (22,246) {Firma};")
    a(r"\draw (34,244.5) -- (100,244.5);")
    a(r"\node[anchor=west, font=\small\bfseries] at (106,246) {Grupo};")
    a(r"\draw (119,244.5) -- (140,244.5);")
    # DNI / NIE
    a(r"\node[anchor=west, font=\small\bfseries] at (22,236) {DNI o NIE};")
    a(r"\node[anchor=west, font=\scriptsize, text=black!65] at (44,236) {escríbalo en las casillas y rellene debajo cada cifra (la letra no hace falta)};")
    a(r"\draw (22,226) rectangle ++(6,7);")
    for c in range(8):
        a(rf"\draw ({32 + c * 6},226) rectangle ++(6,7);")
    a(r"\node[font=\tiny, text=black!65] at (25,224.5) {NIE};")
    for (x, y), l in zip(L["dni"]["nie"], "XYZ"):
        a(rf"\draw ({x},{y}) circle ({R_DNI}); \node[font=\tiny] at ({x},{y}) {{{l}}};")
    for col in L["dni"]["cifras"]:
        for dgt, (x, y) in enumerate(col):
            a(rf"\draw ({x},{y}) circle ({R_DNI}); \node[font=\tiny] at ({x},{y}) {{{dgt}}};")
    a(r"\draw[black!35] (21,175) rectangle (82,234);")
    # instrucciones
    a(r"\node[anchor=north west, text width=96mm, font=\footnotesize, align=left] at (92,234) {%")
    a(r"\textbf{Cómo marcar}\\[1mm]")
    a(r"\begin{tabular}{@{}l@{\ \ }l@{}}")
    a(r"\tikz[baseline=-.6ex]{\fill (0,0) circle (1.75mm);} & Rellene por completo el círculo de su respuesta,\\ & con bolígrafo azul o negro.\\[1mm]")
    a(r"\tikz[baseline=-.6ex]{\draw (0,0) circle (1.75mm);} & En blanco: no marque nada.\\[1mm]")
    a(r"\textbf{!} & Si se equivoca, no tache: escriba abajo, en\\ & «Correcciones», la pregunta y la respuesta que vale.\\")
    a(r"\end{tabular}\\[2mm]")
    a(r"Indique su DNI o NIE a la izquierda." + (r" Marque el modelo de su examen arriba a la derecha." if L["modo"] == "generica" else "")
      + r" No doble ni manche la hoja.};")
    # respuestas
    paso = L["paso"]
    fs = r"\small" if paso >= 6.5 else r"\footnotesize"
    for col in range(L["n_col"]):
        x0 = _COL_X0 + col * _COL_PASO
        for k, l in enumerate(LETRAS):
            a(rf"\node[font=\small\bfseries] at ({x0 + 12 + k * _OPC_PASO},{_Y_CAB_RESP}) {{{l}}};")
        a(rf"\draw[black!60] ({x0},{_Y_PRIMERA}) -- ++(48,0);")
    for q, fila in enumerate(L["resp"]):
        x0 = fila[0][0] - 12
        y = fila[0][1]
        if (q % L["por_col"]) % 2 == 1:
            a(rf"\fill[black!5] ({x0 - 1},{y - paso / 2:.2f}) rectangle ++(50,{paso:.2f});")
        a(rf"\node[anchor=east, font={fs}] at ({x0 + 6},{y:.2f}) {{{q + 1}}};")
        r = min(R_RESP, paso * 0.31)
        for x, yy in fila:
            a(rf"\draw[line width=.6pt, fill=white] ({x},{yy:.2f}) circle ({r:.2f});")
    # correcciones
    a(r"\node[anchor=west, font=\scriptsize\bfseries] at (22,36) {Correcciones} ;")
    a(r"\node[anchor=west, font=\tiny, text=black!65] at (44,36) {solo si se equivoca: número de pregunta y respuesta que vale};")
    for x, y in L["correcciones"]:
        a(rf"\node[anchor=east, font=\tiny] at ({x + 7.5},{y + 3}) {{Pregunta}};")
        a(rf"\draw ({x + 8},{y}) rectangle ++(9,6);")
        a(rf"\node[font=\tiny] at ({x + 20},{y + 3}) {{$\rightarrow$}};")
        a(rf"\draw ({x + 23},{y}) rectangle ++(7,6);")
    a(r"\node[font=\scriptsize, text=black!55] at (105,21) {No escriba fuera de las casillas};")
    dibujo = "\n".join(d)
    return (r"""\documentclass[11pt]{article}
\usepackage[a4paper,margin=0mm]{geometry}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage[spanish]{babel}
\usepackage{lmodern}
\usepackage{tikz}
\usepackage{eso-pic}
\pagestyle{empty}
\begin{document}
\AddToShipoutPictureBG*{\put(0,0){\begin{tikzpicture}[x=1mm,y=1mm]
\useasboundingbox (0,0) rectangle (210,297);
""" + dibujo + r"""
\end{tikzpicture}}}
\null
\end{document}
""")


def documentos(cfg: dict, n_preg: int, modelos: list, modo: str) -> dict:
    """{etiqueta: tex}: una hoja genérica, o una por modelo."""
    modelos = list(modelos or ["A"])
    if len(modelos) <= 1:
        return {"": tex(cfg, n_preg, modelos, "unico")}
    if modo == "por_modelo":
        return {m: tex(cfg, n_preg, modelos, "por_modelo", letra=m) for m in modelos}
    return {"": tex(cfg, n_preg, modelos, "generica")}


# Fecha del archivo al cargarse (ver _recarga.py)
import os as _os_mt
_MTIME = _os_mt.path.getmtime(__file__)
