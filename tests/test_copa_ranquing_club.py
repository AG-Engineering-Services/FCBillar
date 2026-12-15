"""El rànquing de jugadors de la Copa: mateix casament de noms que la lliga i amb club.

Cas real (nuvol, edicio 7): l'acta porta `MEJIAS BARCELO, RAFAEL` sense accent. A
`players` hi ha la fitxa numerica 381 (amb accent) i la `name:` creada per la
ingesta, que coincideix lletra per lletra amb l'acta. El casament exacte triava la
`name:` i `club` sortia buit; el de la lliga casa sense accents i prefereix la
numerica.
"""

from __future__ import annotations

import pytest

from fcbillar import cloud_sync
from fcbillar.db.migrations import ensure_schema
from tests.test_publish_lliga_retirada import ClientFals


@pytest.fixture
def entorn(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    conn = ensure_schema(db)
    for pid, fcb, nom in (
        (1, "381", "MEJIAS BARCELÓ, RAFAEL"),
        (2, "name:MEJIAS BARCELO, RAFAEL", "MEJIAS BARCELO, RAFAEL"),
        (3, "7", "PEREZ, JOAN"),
    ):
        conn.execute("INSERT INTO players (id, fcb_id, nom) VALUES (?,?,?)", (pid, fcb, nom))
    conn.execute(
        "INSERT INTO copa_classificacio (edicio_id, jornada, grup_id, equip) VALUES (7,1,1,'X')"
    )
    conn.execute(
        """INSERT INTO copa_encontres (id, edicio_id, jornada, grup_id, enc_id_extern,
               team_a_extern, team_b_extern, equip_local, equip_visitant)
           VALUES (1, 7, 1, 1, 1, 1, 2, 'C.B.MONT-ROIG', 'C.B.BANYOLES')"""
    )
    conn.execute(
        """INSERT INTO copa_partides (encontre_copa_id, ordre, local_nom, local_caramboles,
               visitant_nom, visitant_caramboles, entrades, punts_local, punts_visitant)
           VALUES (1, 1, 'MEJIAS BARCELO, RAFAEL', 24, 'PEREZ, JOAN', 20, 50, 2, 0)"""
    )
    conn.commit()
    conn.close()
    magatzem: dict[str, list[dict]] = {}
    monkeypatch.setattr(cloud_sync, "get_client", lambda: ClientFals(magatzem))
    monkeypatch.setattr(
        cloud_sync,
        "_upsert",
        lambda sb, t, rows, conflict, prog: magatzem.setdefault(t, rows) and len(rows),
    )
    return db, magatzem


def test_una_sola_fila_amb_la_fitxa_numerica_i_el_club(entorn) -> None:
    db, magatzem = entorn
    cloud_sync.publish_copa_player_rankings(db)
    files = {r["player_fcb_id"]: r for r in magatzem["copa_player_rankings"]}
    assert sorted(files) == ["381", "7"]
    assert files["381"]["club"] == "C.B.MONT-ROIG"
    assert files["7"]["club"] == "C.B.BANYOLES"
