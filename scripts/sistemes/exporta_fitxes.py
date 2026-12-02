"""Passa les fitxes de sistemes de la biblioteca local a la web.

Les fitxes es redacten fora del repositori (D:/BibliotecaBillar/sistemes), a partir
dels llibres. Aquí només se'n publica la versió reescrita: sense les notes de
redacció ni les fitxes de confiança baixa, que queden amagades fins que es revisin.

    uv run python scripts/sistemes/exporta_fitxes.py [carpeta_sistemes]
"""

import json
import shutil
import sys
from pathlib import Path

ORIGEN = Path(sys.argv[1] if len(sys.argv) > 1 else "D:/BibliotecaBillar/sistemes")
DESTI = Path(__file__).resolve().parents[2] / "web/src/lib/sistemes/dades"

# Títols per mostrar. Els de fonts.json porten notes de catalogació.
LLIBRES = {
    "BM1": ("Billar Metódico, tom I", "José Lazo Blanco, recull de Juan Utrilla"),
    "BM2": ("Billar Metódico, tom II", "José Lazo Blanco, recull de Juan Utrilla"),
    "BM3": ("Billar Metódico, tom III", "José Lazo Blanco, recull de Juan Utrilla"),
    "AC": ("AC Billar", "Blog ACBillar de Còrdova, amb el sistema Tüzül"),
    "ARS": ("Sistemas breves para el billar", "Américo Rui Sousa, comentat per Juan Utrilla"),
    "BMAT": ("Bilardo Matematigi", "Llibre turc, traduït per Juan Utrilla"),
    "3C": ("3 Cushions Billiards", "Juan Utrilla"),
    "MB": ("Maestro del Billar", "Juan Utrilla"),
    "AB1": ("Amazing Billiards, tom I", "Blog coreà adaptat per Juan Utrilla"),
    "AB2": ("Amazing Billiards, tom II", "Blog coreà adaptat per Juan Utrilla"),
    "EJ": ("Ejercicios de billar básico", "José Lazo Blanco"),
    "LAZO": ("Sistemas de billar", "José Lazo Blanco (recull del 2010)"),
    "VIL": ("Billar a tres bandas. Sistemas", "Villora i Serralta, FBCV (1997)"),
    "FCCW": ("Recopilatorio de billar a 3 bandas", "fccw (2026)"),
    "CBV": ("Recopilación sistemas 3 bandas", "José Bonacho, Club Billar Valencia"),
    "NOC": ("Nociones elementales de sistemas", "José Lazo Blanco"),
    "PREP": ("Preparaciones", "José Lazo Blanco"),
    "FITX": ("Fitxes d'entrenament S23-S31", "AM Billiard Academy"),
    "COHEN": ("Notes on the Diamond System", "Cohen i Polster"),
    "USBA": ("The Three Slate System", "Bill Smith, USBA"),
}

CAMPS_INTERNS = ("notes_redaccio", "videos_coreans", "confianca")


def llegeix(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def punt_valid(p) -> bool:
    return isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p)


def main() -> None:
    cataleg = llegeix(ORIGEN / "cataleg-consolidat.json")
    fitxes = {p.stem: llegeix(p) for p in sorted((ORIGEN / "fitxes").glob("*.json"))}
    visibles = {i: f for i, f in fitxes.items() if f.get("confianca") != "baixa"}

    if DESTI.exists():
        shutil.rmtree(DESTI)
    (DESTI / "fitxes").mkdir(parents=True)

    index, usos = [], {}
    for fam in cataleg:
        sistemes = []
        for s in fam["sistemes"]:
            f = visibles.get(s["id"])
            if not f:
                continue
            for font in f["fonts"]:
                usos.setdefault(font["font"], set()).add(f["id"])
            sistemes.append(
                {
                    "id": f["id"],
                    "nom": f["nom"],
                    "alies": f["alies"],
                    "prioritat": f["prioritat"],
                    "resum": f["resum"],
                    "trajectoria": f["trajectoria"],
                    "fonts": sorted({x["font"] for x in f["fonts"]}),
                }
            )
            net = {k: v for k, v in f.items() if k not in CAMPS_INTERNS}
            # Un enllaç a una fitxa amagada es quedaria sense destí.
            net["relacionats"] = [r for r in f["relacionats"] if r in visibles]
            # Alguns exemples són només de càlcul i no porten boles.
            for e in net["exemples"]:
                boles = (e.get("diagrama") or {}).get("boles") or {}
                if not all(punt_valid(boles.get(b)) for b in ("b1", "b2", "b3")):
                    e["diagrama"] = None
            if net["pare"] not in visibles:
                net["pare"] = ""
            net["familia_nom"] = fam["familia"]
            (DESTI / "fitxes" / f"{f['id']}.json").write_text(
                json.dumps(net, ensure_ascii=False), encoding="utf-8"
            )
        index.append(
            {
                "id": fam["grup"],
                "nom": fam["familia"],
                "introduccio": fam["introduccio"],
                "sistemes": sistemes,
            }
        )

    noms = {f["id"]: f["nom"] for f in visibles.values()}
    llibres = [
        {"id": k, "titol": t, "autor": a, "sistemes": sorted(usos[k], key=lambda i: noms[i])}
        for k, (t, a) in LLIBRES.items()
        if k in usos
    ]
    desconeguts = set(usos) - set(LLIBRES)
    if desconeguts:
        sys.exit(f"Fonts sense títol a LLIBRES: {sorted(desconeguts)}")

    (DESTI / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    (DESTI / "llibres.json").write_text(json.dumps(llibres, ensure_ascii=False), encoding="utf-8")
    print(f"{len(visibles)} fitxes publicades, {len(fitxes) - len(visibles)} amagades, "
          f"{len(llibres)} llibres")


if __name__ == "__main__":
    main()
