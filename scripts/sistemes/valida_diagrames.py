"""Comprova que els diagrames d'una fitxa de sistema siguin caramboles possibles.

Coordenades en diamants: x 0..8 al llarg de la banda llarga, y 0..4 al llarg de la
curta, (0,0) al racó de baix a l'esquerra. b1 és la blanca (la que tira), b2 la
groga i b3 la vermella. `traca` és el camí del centre de la blanca.

    python scripts/sistemes/valida_diagrames.py fitxa.json [fitxa2.json ...]

ERROR vol dir que el dibuix és impossible o no és una carambola. AVÍS vol dir que
és sospitós però pot ser correcte (per exemple, l'efecte contrari inverteix el
sentit en rebotar). Surt amb codi 1 si hi ha cap ERROR.
"""

import json
import math
import sys

R = 0.08  # radi d'una bola, en diamants
TOL_BANDA = 0.12  # un punt a menys d'això d'una banda és un contacte amb la banda
TOC = 2 * R + 0.1  # el centre de la blanca toca una bola si hi passa a menys d'això


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def dist_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    llarg = dx * dx + dy * dy
    t = 0.0 if llarg == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / llarg))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy), t


def banda(p):
    d = {"esquerra": p[0], "dreta": 8 - p[0], "baix": p[1], "dalt": 4 - p[1]}
    k = min(d, key=d.get)
    return k if d[k] <= TOL_BANDA else None


def es_punt(p):
    return isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p)


def revisa(d):
    errors, avisos = [], []
    boles = d.get("boles") or {}
    if not all(es_punt(boles.get(k)) for k in ("b1", "b2", "b3")):
        return ["falten les posicions de les boles"], []
    t = d.get("traca") or []
    if len(t) < 2 or not all(es_punt(p) for p in t):
        return ["la traça de la blanca és buida o mal formada"], []

    for k in ("b1", "b2", "b3"):
        x, y = boles[k]
        if not (R - 0.03 <= x <= 8 - R + 0.03 and R - 0.03 <= y <= 4 - R + 0.03):
            errors.append(f"{k} és fora de la taula o dins la banda ({x}, {y})")
    for k1, k2 in (("b1", "b2"), ("b1", "b3"), ("b2", "b3")):
        if dist(boles[k1], boles[k2]) < 2 * R - 0.02:
            errors.append(f"{k1} i {k2} se superposen")
    if dist(t[0], boles["b1"]) > 0.05:
        errors.append("la traça no surt de la posició de b1")
    for p in t:
        if not (-0.01 <= p[0] <= 8.01 and -0.01 <= p[1] <= 4.01):
            errors.append(f"la traça surt de la taula a {p}")
            break
    for clau in ("traca2",):
        for p in d.get(clau) or []:
            if es_punt(p) and not (-0.01 <= p[0] <= 8.01 and -0.01 <= p[1] <= 4.01):
                errors.append(f"{clau} surt de la taula a {p}")
                break

    # Ordre dels contactes al llarg de la traça.
    events = []
    for j, (a, c) in enumerate(zip(t, t[1:])):
        for k in ("b2", "b3"):
            dd, tt = dist_segment(boles[k], a, c)
            if dd <= TOC:
                events.append((j + tt, k))
        if j + 1 < len(t) - 1 and banda(c):
            events.append((j + 1, "banda"))
    events.sort()
    primer = {}
    for pos, k in events:
        if k != "banda" and k not in primer:
            primer[k] = pos
    # Un xoc desvia la blanca: el contacte ha de ser un vèrtex de la traça, no un
    # punt del mig d'un segment que passa per sobre la bola.
    for k, pos in primer.items():
        j = int(pos)
        if j >= len(t) - 1:
            continue
        dd, tt = dist_segment(boles[k], t[j], t[j + 1])
        if 0.05 < tt < 0.95 and dd < 2 * R - 0.02:
            errors.append(
                f"la blanca travessa {k} en línia recta: el xoc ha de ser un vèrtex de la traça "
                f"(a 0,16 del centre de {k}) i la blanca hi ha de canviar de direcció"
            )
        elif 0.05 < tt < 0.95:
            avisos.append(
                f"la blanca frega {k} de passada sense desviar-se: només val si l'exemple és un toc "
                f"finíssim a propòsit; si no, posa {k} on la blanca hi xoqui de debò"
            )
    falten = [k for k in ("b2", "b3") if k not in primer]
    if falten:
        errors.append(f"la blanca no toca {' ni '.join(falten)}: no és carambola")
    else:
        p2 = max(primer.values())
        bandes = sum(1 for pos, k in events if k == "banda" and pos < p2)
        if bandes < 3:
            errors.append(f"només {bandes} bandes abans de tocar la segona bola (calen 3)")
        if dist(t[-1], boles[min(primer, key=lambda k: -primer[k])]) > TOC:
            avisos.append("la traça continua després de tocar la segona bola")

    # Rebots a les bandes.
    for j in range(1, len(t) - 1):
        k = banda(t[j])
        if not k:
            continua = min(dist(t[j], boles["b2"]), dist(t[j], boles["b3"]))
            if continua > TOC + 0.05:
                errors.append(f"la blanca gira al mig del drap a {t[j]}, sense banda ni bola")
            elif continua < 0.05:
                avisos.append(f"el gir de {t[j]} és al centre d'una bola: la blanca hi ha de quedar a dos radis")
            else:
                a, b, c = t[j - 1], t[j], t[j + 1]
                gir = abs(
                    (math.degrees(math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(b[1] - a[1], b[0] - a[0])) + 180)
                    % 360
                    - 180
                )
                if gir < 8:
                    avisos.append(
                        f"a {b} la blanca toca una bola i només es desvia {gir:.0f}°: és un toc finíssim; "
                        "només val si l'exemple ho vol així i el text ho diu"
                    )
            continue
        a, b, c = t[j - 1], t[j], t[j + 1]
        vin = (b[0] - a[0], b[1] - a[1])
        vout = (c[0] - b[0], c[1] - b[1])
        if k in ("esquerra", "dreta"):
            perp_in, perp_out, par_in, par_out = vin[0], vout[0], vin[1], vout[1]
        else:
            perp_in, perp_out, par_in, par_out = vin[1], vout[1], vin[0], vout[0]
        if perp_in * perp_out > 0:
            errors.append(f"a {b} la blanca travessa la banda {k} en lloc de rebotar")
            continue
        if j + 1 < len(t) - 1 and banda(t[j + 1]) == k:
            errors.append(f"dos contactes seguits a la banda {k} ({b} i {t[j + 1]})")
        ain = math.degrees(math.atan2(abs(par_in), abs(perp_in) + 1e-9))
        aout = math.degrees(math.atan2(abs(par_out), abs(perp_out) + 1e-9))
        if par_in * par_out < 0 and min(ain, aout) > 12:
            avisos.append(f"a {b} (banda {k}) la blanca inverteix el sentit: només amb efecte contrari")
        if abs(ain - aout) > 45:
            avisos.append(f"a {b} (banda {k}) l'angle passa de {ain:.0f}° a {aout:.0f}°")
    return errors, avisos


def main() -> int:
    hi_ha_errors = False
    for cami in sys.argv[1:]:
        fitxa = json.loads(open(cami, encoding="utf-8").read())
        print(f"== {fitxa['id']}")
        for i, e in enumerate(fitxa["exemples"], 1):
            d = e.get("diagrama")
            if not d or not (d.get("boles") or {}).get("b1"):
                print(f"  exemple {i}: sense diagrama")
                continue
            errors, avisos = revisa(d)
            if not errors and not avisos:
                print(f"  exemple {i}: correcte")
            for m in errors:
                print(f"  exemple {i}: ERROR {m}")
            for m in avisos:
                print(f"  exemple {i}: AVÍS {m}")
            hi_ha_errors |= bool(errors)
    return 1 if hi_ha_errors else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
