"""Lectura de hojas de respuestas fotografiadas o escaneadas (todo en memoria; no se guarda nada).

· Hojas nuevas (hoja_lectura.py): las cuatro marcas de esquina permiten enderezar la foto y saber dónde está cada
  círculo (respuestas, DNI/NIE, modelo) y la zona de correcciones.
· Hojas antiguas (la hoja de burbujas al final del examen): se buscan los círculos y se ajusta la rejilla.

Cada respuesta se clasifica en marcada, en blanco o dudosa (dos marcas, círculo rodeado, marca débil…): las dudosas
las decide el docente en la pantalla de revisión.
"""
import io

import cv2
import numpy as np

import hoja_lectura as HL

LETRAS = "ABCD"
PX_MM = 6.0                       # resolución de la hoja enderezada (px por mm)
T_MARCA, T_DEBIL = 0.30, 0.12     # fracción oscura del interior del círculo


# ── utilidades ───────────────────────────────────────────────────────────────
def paginas(data: bytes, nombre: str = "") -> list:
    """Imágenes BGR de un PDF (una por página) o de una foto."""
    if data[:4] == b"%PDF":
        import pypdfium2 as pdfium
        d = pdfium.PdfDocument(data)
        out = []
        for i in range(len(d)):
            pg = d[i]
            w = pg.get_width()
            esc = max(1.0, min(3.0, 2160 / max(w, 1)))       # ~2000 px de ancho, como una foto normal
            out.append(cv2.cvtColor(np.array(pg.render(scale=esc).to_pil().convert("RGB")), cv2.COLOR_RGB2BGR))
        return out
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"No se puede abrir «{nombre}» como imagen.")
    h, w = img.shape[:2]
    if max(h, w) > 3000:
        f = 3000 / max(h, w)
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return [img]


def jpg(img, ancho: int | None = None, calidad: int = 80) -> bytes:
    if ancho and img.shape[1] > ancho:
        f = ancho / img.shape[1]
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    ok, b = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, calidad])
    return b.tobytes() if ok else b""


def _oscuridad(gris, sigma=25):
    """0 = papel, 1 = negro, con la iluminación corregida (sombras de la foto)."""
    fondo = cv2.GaussianBlur(gris, (0, 0), sigma)
    norm = np.clip(gris.astype(float) / np.maximum(fondo, 1), 0, 1)
    return 1.0 - norm


def _medir(osc, x, y, R, anillo=True):
    """(fracción oscura del interior, fracción oscura de un anillo exterior: círculo rodeado)."""
    H, W = osc.shape
    m = int(2.2 * R) + 2
    x0, x1, y0, y1 = max(0, int(x) - m), min(W, int(x) + m), max(0, int(y) - m), min(H, int(y) + m)
    if x1 <= x0 or y1 <= y0:
        return 0.0, 0.0
    sub = osc[y0:y1, x0:x1]
    yy, xx = np.mgrid[y0:y1, x0:x1]
    dist = np.hypot(xx - x, yy - y)
    disco = dist < 0.62 * R
    s = float((sub[disco] > 0.28).mean()) if disco.any() else 0.0
    a = 0.0
    if anillo:
        an = (dist > 1.35 * R) & (dist < 1.9 * R)
        a = float((sub[an] > 0.28).mean()) if an.any() else 0.0
    return s, a


def _clasificar(sc, an):
    """Por pregunta: (respuesta, motivo de duda o None). respuesta: 'A'…'D', ' ' en blanco o la sugerencia en
    minúscula si es dudosa ('?' si no hay ninguna)."""
    s = np.array(sc, dtype=float)
    o = np.sort(s)[::-1]
    if 0.10 <= o[0] < T_MARCA and o[1] < 0.07 and o[0] >= 2.5 * max(o[1], 0.02):
        s = s.copy(); s[int(np.argmax(s))] = T_MARCA        # aspa o raya fina: destaca claramente
    marc = [j for j in range(len(s)) if s[j] >= T_MARCA]
    debil = [j for j in range(len(s)) if T_DEBIL <= s[j] < T_MARCA]
    rode = [j for j in range(len(s)) if an[j] >= 0.18]
    tenue = [j for j in range(len(s)) if 0.04 <= s[j] < T_DEBIL or 0.08 <= an[j] < 0.18]
    if len(marc) == 1 and not debil and not rode:
        return LETRAS[marc[0]], None
    if not marc and not debil and not rode and not tenue:
        return " ", None
    sug = LETRAS[int(np.argmax(s))] if (marc or debil) else "?"
    motivo = ("círculo rodeado" if rode else "varias marcadas" if len(marc) > 1 else
              "marca débil" if (marc or debil) else "trazo junto a un círculo (¿en blanco?)")
    return (sug.lower() if sug != "?" else "?"), motivo


# ── hojas nuevas: marcas de esquina ──────────────────────────────────────────
def _marcas(gris):
    """Centros de las cuatro marcas negras (o None)."""
    H, W = gris.shape
    osc = (_oscuridad(gris, sigma=max(H, W) / 20) > 0.45).astype(np.uint8) * 255
    cs, _ = cv2.findContours(osc, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    lado_min, lado_max = 0.015 * max(H, W), 0.08 * max(H, W)
    cand = []
    for c in cs:
        x, y, w, h = cv2.boundingRect(c)
        if not (lado_min <= w <= lado_max and lado_min <= h <= lado_max and 0.7 < w / h < 1.4):
            continue
        a = cv2.contourArea(c)
        if a < 0.75 * w * h:            # cuadrado relleno
            continue
        cand.append((x + w / 2, y + h / 2, a))
    if len(cand) < 4:
        return None
    pts = np.array([(x, y) for x, y, _ in cand])
    esquinas = [(0, 0), (W, 0), (W, H), (0, H)]
    sel = []
    for ex, ey in esquinas:          # la candidata más cercana a cada esquina de la imagen
        d = np.hypot(pts[:, 0] - ex, pts[:, 1] - ey)
        sel.append(pts[int(np.argmin(d))])
    sel = np.array(sel, dtype=np.float32)
    if len({tuple(p) for p in sel}) < 4:
        return None
    # que formen un rectángulo de la proporción de la hoja (182 × 269 mm), en vertical o en horizontal
    l1 = (np.hypot(*(sel[1] - sel[0])) + np.hypot(*(sel[2] - sel[3]))) / 2
    l2 = (np.hypot(*(sel[3] - sel[0])) + np.hypot(*(sel[2] - sel[1]))) / 2
    r = min(l1, l2) / max(l1, l2)
    if abs(r - 182 / 269) > 0.12 or min(l1, l2) < 0.3 * min(H, W):
        return None
    return sel                       # orden: arriba-izq, arriba-der, abajo-der, abajo-izq (de la imagen)


def _enderezar(img, sel, giro):
    """Hoja enderezada (A4 a PX_MM px/mm) suponiendo que la marca sel[giro] es la de arriba a la izquierda."""
    c = [(m[0] + HL.MARCA / 2, m[1] + HL.MARCA / 2) for m in HL.MARCAS]   # (x, y) en mm, y hacia arriba
    # orden en la hoja: arriba-izq, arriba-der, abajo-der, abajo-izq
    mm = [c[2], c[3], c[1], c[0]]
    dst = np.array([(x * PX_MM, (HL.ALTO - y) * PX_MM) for x, y in mm], dtype=np.float32)
    src = np.array([sel[(giro + k) % 4] for k in range(4)], dtype=np.float32)
    M = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(img, M, (int(HL.ANCHO * PX_MM), int(HL.ALTO * PX_MM)), borderValue=(255, 255, 255))


def _px(x, y):
    return x * PX_MM, (HL.ALTO - y) * PX_MM


def _parece_hoja(osc, L):
    """Puntuación de «esto está bien orientado»: los círculos vacíos de las respuestas se ven como anillos."""
    tot = 0.0
    R = HL.R_RESP * PX_MM
    H, W = osc.shape
    for fila in L["resp"][:12]:
        for x, y in fila:
            px, py = _px(x, y)
            ang = np.linspace(0, 2 * np.pi, 24, endpoint=False)
            xs = np.clip((px + R * np.cos(ang)).astype(int), 0, W - 1)
            ys = np.clip((py + R * np.sin(ang)).astype(int), 0, H - 1)
            borde = osc[ys, xs].mean()
            fuera = osc[np.clip((py + 1.7 * R * np.sin(ang)).astype(int), 0, H - 1),
                        np.clip((px + 1.7 * R * np.cos(ang)).astype(int), 0, W - 1)].mean()
            tot += borde - fuera
    return tot


def _leer_nueva(img, sel, n_preg, modelos, modo):
    L = HL.layout(n_preg, modelos, modo)
    mejor = None
    for giro in range(4):
        h = _enderezar(img, sel, giro)
        osc = _oscuridad(cv2.cvtColor(h, cv2.COLOR_BGR2GRAY), sigma=40)
        p = _parece_hoja(osc, L)
        if mejor is None or p > mejor[0]:
            mejor = (p, h, osc)
    _, hoja, osc = mejor
    R = HL.R_RESP * PX_MM
    resp, dudas, centros = [], {}, []
    for i, fila in enumerate(L["resp"]):
        pts = [_px(x, y) for x, y in fila]
        centros.append(pts)
        m = [_medir(osc, px, py, R) for px, py in pts]
        r, mot = _clasificar([a for a, _ in m], [b for _, b in m])
        resp.append(r)
        if mot:
            dudas[i] = mot
    # modelo
    modelo, mod_mot = (modelos[0] if modelos else "A"), None
    if L["modo"] == "generica":
        m = [_medir(osc, *_px(x, y), R, anillo=False)[0] for x, y in L["modelo"]]
        r, mot = _clasificar(m + [0] * (4 - len(m)), [0] * 4)
        if r.upper() in LETRAS[:len(m)] and not mot:
            modelo = L["modelos"][LETRAS.index(r)]
        else:
            modelo = L["modelos"][LETRAS.index(r.upper())] if r.upper() in LETRAS[:len(m)] else None
            mod_mot = "no se ha marcado el modelo" if r == " " else f"modelo dudoso ({mot})"
    elif L["modo"] == "por_modelo":
        f = []
        for x, y in L["modelo"]:
            x0, y0 = _px(x + 0.8, y + 2.2)
            x1, y1 = _px(x + 4.2, y + 0.8)
            f.append(float(osc[int(y0):int(y1), int(x0):int(x1)].mean()))
        k = int(np.argmax(f))
        modelo = LETRAS[k] if f[k] > 0.4 else None
        if modelo not in (modelos or []):
            mod_mot = "no se reconoce el modelo impreso"
    # DNI / NIE
    Rd = HL.R_DNI * PX_MM
    cif, dni_mot = [], None
    for col in L["dni"]["cifras"]:
        s = [_medir(osc, *_px(x, y), Rd, anillo=False)[0] for x, y in col]
        o = np.argsort(s)[::-1]
        if s[o[0]] >= 0.35 and s[o[1]] < 0.6 * s[o[0]]:
            cif.append(str(int(o[0])))
        elif s[o[0]] < 0.22:
            cif.append("")
        else:
            cif.append("?")
    s = [_medir(osc, *_px(x, y), Rd, anillo=False)[0] for x, y in L["dni"]["nie"]]
    o = np.argsort(s)[::-1]
    nie = "XYZ"[int(o[0])] if s[o[0]] >= 0.35 and s[o[1]] < 0.6 * s[o[0]] else ""
    if nie:                          # NIE: X/Y/Z + 7 cifras (la octava columna no cuenta)
        cif = cif[:7]
    num = "".join(cif)
    if "?" in num:
        dni_mot = "alguna cifra del DNI no se lee bien"
    elif nie and len(num) < 7:
        dni_mot = "NIE incompleto"
    elif not nie and num and len(num) < 8:
        dni_mot = "DNI incompleto"
    elif not num:
        dni_mot = "no ha rellenado el DNI"
    dni = (nie + num) if nie else num
    # correcciones escritas
    corr = False
    for x, y in L["correcciones"]:
        for bx, bw in ((x + 8, 9), (x + 23, 7)):
            x0, y0 = _px(bx + 1, y + 5)
            x1, y1 = _px(bx + bw - 1, y + 1)
            if (osc[int(y0):int(y1), int(x0):int(x1)] > 0.35).mean() > 0.03:
                corr = True
    # recortes para la revisión
    rec = {}
    y_top, y_bot = _px(0, 258)[1], _px(0, 240)[1]
    rec["nombre"] = jpg(hoja[int(y_top):int(y_bot), int(_px(18, 0)[0]):int(_px(192, 0)[0])], 900)
    y_top, y_bot = _px(0, 238)[1], _px(0, 172)[1]
    rec["dni"] = jpg(hoja[int(y_top):int(y_bot), int(_px(18, 0)[0]):int(_px(86, 0)[0])], 420)
    if L["modo"] != "unico":
        rec["modelo"] = jpg(hoja[int(_px(0, 288)[1]):int(_px(0, 259)[1]), int(_px(136, 0)[0]):int(_px(188, 0)[0])], 300)
    if corr:
        rec["correcciones"] = jpg(hoja[int(_px(0, 39)[1]):int(_px(0, 24)[1]), int(_px(18, 0)[0]):int(_px(192, 0)[0])], 900)
    vis = hoja.copy()
    _dibujar(vis, centros, resp, dudas, R)
    y0 = int(_px(0, 166)[1]); y1 = int(_px(0, min(p[0][1] for p in L["resp"]) - 5)[1])
    rec["rejilla"] = jpg(vis[y0:y1, int(_px(16, 0)[0]):int(_px(192, 0)[0])], 900)
    for i in range(len(centros)):        # todas las filas (para cambiar cualquier respuesta, no solo las dudosas)
        rec[f"p{i}"] = _fila_jpg(hoja, centros[i], R)
    return {"ok": True, "tipo": "nueva", "resp": resp, "dudas": dudas, "modelo": modelo, "modelo_motivo": mod_mot,
            "dni": dni or "", "dni_motivo": dni_mot, "correcciones": corr, "img": rec}


def _fila_jpg(img, fila, R, ancho=520):
    """Recorte de una fila de respuestas, con las letras A B C D debajo de cada círculo."""
    xs = [int(x) for x, _ in fila]; ys = [int(y) for _, y in fila]
    x0, x1 = max(0, min(xs) - int(3.2 * R)), min(img.shape[1], max(xs) + int(2.6 * R))
    y0, y1 = max(0, min(ys) - int(2.4 * R)), min(img.shape[0], max(ys) + int(2.4 * R))
    sub = img[y0:y1, x0:x1].copy()
    banda = np.full((int(2.0 * R), sub.shape[1], 3), 255, np.uint8)
    for j, x in enumerate(xs):
        tam = max(0.45, R / 20)
        (tw, th), _ = cv2.getTextSize(LETRAS[j], cv2.FONT_HERSHEY_SIMPLEX, tam, 2)
        cv2.putText(banda, LETRAS[j], (x - x0 - tw // 2, int(1.5 * R)), cv2.FONT_HERSHEY_SIMPLEX, tam, (60, 60, 60), 2)
    return jpg(np.vstack([sub, banda]), ancho)


def _dibujar(vis, centros, resp, dudas, R):
    for i, fila in enumerate(centros):
        for j, (x, y) in enumerate(fila):
            r = resp[i]
            if i in dudas:
                col = (0, 0, 230) if r.upper() == LETRAS[j] else (0, 150, 255)
            elif r == LETRAS[j]:
                col = (0, 160, 0)
            else:
                col = (205, 205, 205)
            cv2.circle(vis, (int(x), int(y)), int(R * 1.2), col, 2)


# ── hojas antiguas (burbujas al final del examen) ────────────────────────────
def _candidatos(gris):
    g = cv2.GaussianBlur(gris, (5, 5), 0)
    th = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 41, 10)
    cs, _ = cv2.findContours(th, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in cs:
        x, y, w, h = cv2.boundingRect(c)
        if 10 <= w <= 60 and 10 <= h <= 60 and 0.75 < w / h < 1.33:
            a, per = cv2.contourArea(c), cv2.arcLength(c, True)
            if per and 4 * np.pi * a / (per * per) > 0.6:
                out.append((x + w / 2, y + h / 2, (w + h) / 4))
    if not out:
        return np.zeros((0, 3))
    p = np.array(out)
    R = np.median(p[:, 2])
    p = p[(p[:, 2] > 0.6 * R) & (p[:, 2] < 1.5 * R)]
    keep = []
    for q in p[np.argsort(-p[:, 2])]:
        if all(np.hypot(q[0] - k[0], q[1] - k[1]) > 0.8 * R for k in keep):
            keep.append(q)
    return np.array(keep)


def _grupos(v, gap):
    o = np.argsort(v)
    gr, act = [], [o[0]]
    for a, b in zip(o[:-1], o[1:]):
        if v[b] - v[a] > gap:
            gr.append(act); act = []
        act.append(b)
    gr.append(act)
    return gr


def _rejilla(p, n_preg):
    """Centros (n_preg × 4): dos tablas; filas y columnas ajustadas por rectas (toleran giro y perspectiva)."""
    R = np.median(p[:, 2])
    half = (n_preg + 1) // 2
    comp = np.array([((np.abs(p[:, 1] - q[1]) < 0.8 * R).sum() - 1) for q in p])
    p = p[comp >= 3]
    if len(p) < 6:
        return None, "no se encuentran las filas de respuestas"
    gr = [p[g] for g in _grupos(p[:, 1], 1.2 * R)]
    gr = [f for f in gr if len(f) >= 2]
    ysg = np.array([f[:, 1].mean() for f in gr])
    if len(ysg) < 3:
        return None, "no se encuentran las filas de respuestas"
    dif = np.diff(ysg)
    ok_ = (dif > 2.5 * R) & (dif < 6 * R)
    gap = np.median(dif[ok_]) if ok_.any() else np.median(dif)
    mejor = None
    for i in range(len(ysg)):
        cad, pos = [i], 0
        for j in range(i + 1, len(ysg)):
            k = (ysg[j] - ysg[cad[-1]]) / gap
            if abs(k - round(k)) < 0.3 and 1 <= round(k) <= 3 and pos + round(k) < half:
                pos += int(round(k)); cad.append(j)
            elif round(k) > 3 or pos + round(k) >= half:
                break
        if pos == half - 1:
            reales = sum(min(len(gr[c]), 8) for c in cad)
            if mejor is None or reales > mejor[0]:
                mejor = (reales, cad)
    if mejor is None:
        return None, f"no se reconocen las {half} filas de respuestas"
    y0 = ysg[mejor[1][0]]
    xs = np.sort(p[:, 0])
    gaps = np.diff(xs)
    corte = xs[np.argmax(gaps)] + gaps.max() / 2
    tablas = []
    for lado, nfil in ((p[p[:, 0] < corte], half), (p[p[:, 0] >= corte], n_preg - half)):
        if nfil == 0:
            continue
        if len(lado) < 4:
            return None, "no se encuentra una de las dos columnas de respuestas"
        filas = [lado[g] for g in _grupos(lado[:, 1], 1.2 * R)]
        slots = [None] * nfil
        for f in filas:
            if len(f) < 2:
                continue
            kf = (f[:, 1].mean() - y0) / gap
            k = int(round(kf))
            if 0 <= k < nfil and abs(kf - k) < 0.4 and (slots[k] is None or len(f) > len(slots[k])):
                slots[k] = f
        if sum(f is not None for f in slots) < max(3, nfil // 2):
            return None, "no se reconocen las filas de una de las columnas"
        todos = np.vstack([f for f in slots if f is not None])
        cols = [todos[g] for g in _grupos(todos[:, 0], 1.0 * R)]
        cols = sorted([c for c in cols if len(c) >= max(3, nfil // 3)], key=lambda c: c[:, 0].mean())
        if len(cols) < 4:
            return None, "no se reconocen las cuatro opciones"
        cols = cols[-4:]
        fc = [np.polyfit(c[:, 1], c[:, 0], 1) for c in cols]
        ff = [None] * nfil
        for i, f in enumerate(slots):
            if f is not None:
                ff[i] = (np.polyfit(f[:, 0], f[:, 1], 1) if len(f) >= 3 and np.ptp(f[:, 0]) > R
                         else np.array([0.0, f[:, 1].mean()]))
        conocidas = [i for i in range(nfil) if ff[i] is not None]
        pend = np.median([ff[i][0] for i in conocidas])
        for i in range(nfil):
            if ff[i] is None:
                a_ = max([c for c in conocidas if c < i], default=None)
                b_ = min([c for c in conocidas if c > i], default=None)
                if a_ is not None and b_ is not None:
                    t = (i - a_) / (b_ - a_); ff[i] = (1 - t) * ff[a_] + t * ff[b_]
                else:
                    ref = a_ if a_ is not None else b_
                    ff[i] = np.array([pend, ff[ref][1] + (i - ref) * gap])
        cen = np.zeros((nfil, 4, 2))
        for i, (d, c) in enumerate(ff):
            for j, (b, a) in enumerate(fc):
                y = c + d * a
                for _ in range(3):
                    x = a + b * y
                    y = c + d * x
                cen[i, j] = (x, y)
        tablas.append(cen)
    return np.vstack(tablas), R


def _leer_antigua(img, n_preg, modelos):
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    p = _candidatos(gris)
    if len(p) < n_preg * 2:
        return {"ok": False, "msg": "no se encuentran los círculos de la hoja"}
    cen, R = _rejilla(p, n_preg)
    if cen is None:
        return {"ok": False, "msg": R}
    osc = _oscuridad(gris)
    resp, dudas = [], {}
    for i in range(n_preg):
        m = [_medir(osc, x, y, R) for x, y in cen[i]]
        r, mot = _clasificar([a for a, _ in m], [b for _, b in m])
        resp.append(r)
        if mot:
            dudas[i] = mot
    rec = {}
    top = int(cen[:, :, 1].min() - 5.5 * R)
    x0, x1 = int(max(0, cen[:, :, 0].min() - 6 * R)), int(cen[:, :, 0].max() + 6 * R)
    rec["nombre"] = jpg(img[max(0, top - int(14 * R)):max(1, top - int(1.5 * R)), x0:x1], 900)
    vis = img.copy()
    _dibujar(vis, cen, resp, dudas, R)
    y0, y1 = int(max(0, cen[:, :, 1].min() - 3 * R)), int(cen[:, :, 1].max() + 3 * R)
    rec["rejilla"] = jpg(vis[y0:y1, int(max(0, cen[:, :, 0].min() - 4 * R)):int(cen[:, :, 0].max() + 3 * R)], 900)
    for i in range(n_preg):
        rec[f"p{i}"] = _fila_jpg(img, cen[i], R)
    modelo = modelos[0] if len(modelos or []) == 1 else None
    return {"ok": True, "tipo": "antigua", "resp": resp, "dudas": dudas, "modelo": modelo,
            "modelo_motivo": None if modelo else "esta hoja no indica el modelo: elígelo",
            "dni": "", "dni_motivo": "hoja sin DNI para rellenar: identifica al alumno", "correcciones": False, "img": rec}


# ── entrada ──────────────────────────────────────────────────────────────────
def leer(img, n_preg: int, modelos: list, modo: str = "generica") -> dict:
    """Lee una hoja (nueva o antigua). modo: el de la hoja nueva ('generica' o 'por_modelo')."""
    try:
        sel = _marcas(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
        if sel is not None:
            return _leer_nueva(img, sel, n_preg, modelos, modo)
        return _leer_antigua(img, n_preg, modelos)
    except Exception as e:      # una hoja que no se puede leer no debe parar las demás
        return {"ok": False, "msg": f"no se ha podido leer ({e})"}


LETRA_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"


def letra_dni(doc: str) -> str:
    """Letra de control de un DNI (8 cifras) o NIE (X/Y/Z + 7 cifras)."""
    d = str(doc or "").upper()
    if len(d) == 8 and d.isdigit():
        return LETRA_DNI[int(d) % 23]
    if len(d) == 8 and d[0] in "XYZ" and d[1:].isdigit():
        return LETRA_DNI[int("XYZ".index(d[0]) * 10 ** 7 + int(d[1:])) % 23]
    return ""


def doc_clave(doc: str) -> str:
    """Documento normalizado para comparar con la lista (sin la letra final)."""
    d = "".join(ch for ch in str(doc or "").upper() if ch.isalnum())
    if len(d) == 9 and d[-1].isalpha():
        d = d[:-1]
    return d


# Fecha del archivo al cargarse (ver _recarga.py)
import os as _os_mt
_MTIME = _os_mt.path.getmtime(__file__)
