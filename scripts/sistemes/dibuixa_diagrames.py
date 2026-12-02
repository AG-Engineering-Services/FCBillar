"""Dibuixa en un PNG els diagrames d'una fitxa, per revisar-los a ull.

    uv run --with matplotlib python scripts/sistemes/dibuixa_diagrames.py fitxa.json sortida.png

Mateix conveni que la web: x 0..8 (banda llarga), y 0..4 (curta), (0,0) a baix a
l'esquerra. Blanca b1, groga b2, vermella b3. La traça de la blanca porta el número
d'ordre de cada contacte perquè es vegi per on passa primer.
"""

import json
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

fitxa = json.loads(open(sys.argv[1], encoding="utf-8").read())
exemples = [(i, e) for i, e in enumerate(fitxa["exemples"], 1) if (e.get("diagrama") or {}).get("boles", {}).get("b1")]
if not exemples:
    sys.exit("La fitxa no té cap diagrama.")

fig, eixos = plt.subplots(len(exemples), 1, figsize=(9, 4.9 * len(exemples)), squeeze=False)
for ax, (i, e) in zip(eixos[:, 0], exemples):
    d = e["diagrama"]
    ax.set_xlim(-0.3, 8.3)
    ax.set_ylim(-0.3, 4.3)
    ax.set_aspect("equal")
    ax.add_patch(plt.Rectangle((0, 0), 8, 4, fc="#2b5d8a", ec="k", lw=2))
    ax.set_xticks(range(9))
    ax.set_yticks(range(5))
    ax.grid(alpha=0.3)
    for clau, color in (("traca", "white"), ("traca2", "gold")):
        t = d.get(clau) or []
        if t:
            ax.plot([p[0] for p in t], [p[1] for p in t], "-", color=color, lw=1.4)
            if clau == "traca":
                for n, p in enumerate(t[1:], 1):
                    ax.annotate(str(n), p, color="#ffd0d0", fontsize=8, xytext=(3, 3), textcoords="offset points")
    for b, color in (("b1", "white"), ("b2", "gold"), ("b3", "red")):
        ax.add_patch(plt.Circle(d["boles"][b], 0.08, fc=color, ec="k", zorder=5))
    ax.set_title(f"{fitxa['id']} · exemple {i}", fontsize=10)
plt.tight_layout()
plt.savefig(sys.argv[2], dpi=80)
