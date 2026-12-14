"""Les files que una publicació ja no porta s'han de retirar del núvol.

Un jugador que passa de `name:X` a la seva llicència canvia de clau: l'upsert
n'escriu la nova i la vella es queda, i la mateixa posició surt dues vegades.
I `open_partides` no cau en cascada quan s'esborra un open: el novembre del 2026
n'hi havia 2.286 files de 42 opens que ja no existien.
"""

from __future__ import annotations

from fcbillar import cloud_sync
from tests.test_publish_lliga_retirada import ClientFals, TaulaFalsa


class _Taula(TaulaFalsa):
    def order(self, camp: str, **_k):
        self._ordre = [*getattr(self, "_ordre", []), camp]
        return self


class _Client(ClientFals):
    def table(self, nom: str):
        return _Taula(self._m, nom)


def _prog(*_a):
    return None


def test_retira_el_que_ja_no_es_publica_nomes_de_la_seva_lliga() -> None:
    m = {
        "lliga_player_rankings": [
            {"lliga_id": 38, "divisio_id": 1, "grup_id": 2, "player_fcb_id": "name:X"},
            {"lliga_id": 38, "divisio_id": 1, "grup_id": 2, "player_fcb_id": "381"},
            {"lliga_id": 36, "divisio_id": 1, "grup_id": 2, "player_fcb_id": "name:X"},
        ]
    }
    n = cloud_sync._retira_el_que_no_es_publica(
        _Client(m),
        "lliga_player_rankings",
        ("divisio_id", "grup_id", "player_fcb_id"),
        {(1, 2, "381")},
        _prog,
        abast={"lliga_id": 38},
    )
    assert n == 1
    assert {(f["lliga_id"], f["player_fcb_id"]) for f in m["lliga_player_rankings"]} == {
        (38, "381"),
        (36, "name:X"),
    }


def test_no_retira_res_si_sobra_massa() -> None:
    m = {"t": [{"k": i} for i in range(100)]}
    n = cloud_sync._retira_el_que_no_es_publica(_Client(m), "t", ("k",), {(0,)}, _prog)
    assert n == 0 and len(m["t"]) == 100


def test_no_retira_res_si_no_s_ha_publicat_res() -> None:
    m = {"t": [{"k": 1}]}
    assert cloud_sync._retira_el_que_no_es_publica(_Client(m), "t", ("k",), set(), _prog) == 0
    assert m["t"] == [{"k": 1}]


def test_podar_un_open_s_endu_les_seves_partides() -> None:
    m = {
        # L'open 3161 ja no és a `opens` del núvol: només en queden les partides.
        "opens": [{"open_id": 1}],
        "open_classifications": [{"open_id": 3161, "player_fcb_id": "a"}],
        "open_partides": [
            {"open_id": 1, "fase_id": 1, "ordre": 1},
            {"open_id": 3161, "fase_id": 1, "ordre": 1},
            {"open_id": 3161, "fase_id": 1, "ordre": 2},
        ],
    }
    assert cloud_sync._prune_orphan_opens(_Client(m), {1}, _prog) == 1
    assert m["open_partides"] == [{"open_id": 1, "fase_id": 1, "ordre": 1}]
    assert m["opens"] == [{"open_id": 1}]
    assert m["open_classifications"] == []


def test_podar_opens_no_retira_res_sense_opens_locals() -> None:
    m = {"opens": [], "open_partides": [{"open_id": 5, "fase_id": 1, "ordre": 1}]}
    assert cloud_sync._prune_orphan_opens(_Client(m), set(), _prog) == 0
    assert len(m["open_partides"]) == 1


def test_podar_opens_no_retira_res_si_sobra_massa() -> None:
    m = {
        "opens": [],
        "open_partides": [{"open_id": i, "fase_id": 1, "ordre": 1} for i in range(50)],
    }
    assert cloud_sync._prune_orphan_opens(_Client(m), {1000}, _prog) == 0
    assert len(m["open_partides"]) == 50
