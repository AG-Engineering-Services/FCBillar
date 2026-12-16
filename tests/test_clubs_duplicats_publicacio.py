"""Un club, una fila a la taula `clubs` del núvol.

L'auditoria del 16/12/2026 va trobar al núvol les mateixes grafies dues vegades
(«BC OLESA» i «C.B.OLESA», «VILANOVA» i «C.B.VILANOVA», tres «DANY-ELLS»...) i
files que no són clubs («Descans», la federació). La publicació ha de portar
cada fitxa duplicada al club oficial, no pujar els que no són clubs, i tot el
que apunti a una fitxa vella ha de passar a la nova abans que es retiri.
"""

from __future__ import annotations

from typing import Any

import pytest

from fcbillar import cloud_sync
from fcbillar.clubs import ALIES, canonic, es_club, mateix_club
from fcbillar.db.migrations import ensure_schema
from tests.test_publish_lliga_retirada import ClientFals, TaulaFalsa


@pytest.mark.parametrize(
    "vell, oficial",
    [
        ("C.B.OLESA", "BC OLESA"),
        ("VILANOVA", "C.B.VILANOVA"),
        ("Vilanova zona 1", "C.B.VILANOVA"),
        ("Tarragona Z1", "C.B.TARRAGONA"),
        ("DANY-ELLS", "DANY-ELLS C.B."),
        ("DANY'ELLS", "DANY-ELLS C.B."),
        ("L'AMISTAT", "MOLLERUSSA"),
        ("2000 CERDANYOLA", "C.B.2000 CERDANYOLA"),
        ("FOMENT MOLINS", "S.B.F.MOLINS"),
    ],
)
def test_les_grafies_duplicades_van_a_l_oficial(vell: str, oficial: str) -> None:
    assert canonic(vell) == oficial
    assert mateix_club(vell, oficial)


def test_descans_i_la_federacio_no_son_clubs() -> None:
    assert not es_club("Descans")
    assert not es_club("FEDERACIO CATALANA DE BILLAR")


def test_els_destins_son_estables() -> None:
    for oficial in set(ALIES.values()):
        assert canonic(oficial) == oficial


def _bd(tmp_path):
    c = ensure_schema(tmp_path / "t.db")
    for cid, nom in (
        (46, "BC OLESA"),
        (293, "C.B.OLESA"),
        (32, "C.B.VILANOVA"),
        (33, "FEDERACIO CATALANA DE BILLAR"),
        (34, "Descans"),
        (35, "VILANOVA"),
        (36, "C.B.BANYOLES"),
    ):
        c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (?,?,?)", (cid, nom, nom))
    return c


def test_destins_de_club(tmp_path) -> None:
    c = _bd(tmp_path)
    d = cloud_sync._destins_de_club(c)
    assert d == {
        "C.B.OLESA": ("BC OLESA", "BC OLESA"),
        "VILANOVA": ("C.B.VILANOVA", "C.B.VILANOVA"),
        "FEDERACIO CATALANA DE BILLAR": None,
        "Descans": None,
    }
    assert cloud_sync._club_fcb_publicat(d, "C.B.OLESA") == "BC OLESA"
    assert cloud_sync._club_fcb_publicat(d, "Descans") is None
    assert cloud_sync._club_fcb_publicat(d, "C.B.BANYOLES") == "C.B.BANYOLES"
    assert cloud_sync._club_fcb_publicat(d, None) is None


def test_un_alies_sense_l_oficial_a_la_taula_no_es_toca(tmp_path) -> None:
    """Val més un duplicat que un club penjat de res."""
    c = ensure_schema(tmp_path / "t.db")
    c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (1, 'C.B.OLESA', 'C.B.OLESA')")
    assert cloud_sync._destins_de_club(c) == {}


class _TaulaAmbUpdate(TaulaFalsa):
    def update(self, valors: dict, **_k: Any) -> _TaulaAmbUpdate:
        self._accio = "update"
        self._valors = valors
        return self

    def execute(self) -> Any:
        if self._accio == "update":
            for f in self._m.get(self._nom, []):
                if all(p(f) for p in self._filtres):
                    f.update(self._valors)
            return type("Res", (), {"data": [], "count": 0})()
        return super().execute()


class _Client(ClientFals):
    def table(self, nom: str) -> TaulaFalsa:
        return _TaulaAmbUpdate(self._m, nom)


def test_el_nuvol_reapunta_i_retira_els_duplicats(tmp_path, monkeypatch) -> None:
    c = _bd(tmp_path)
    c.execute("INSERT INTO players (id, fcb_id, nom, club_id) VALUES (1, '7', 'J', 293)")
    c.commit()
    c.close()
    monkeypatch.setenv("FCBILLAR_BD_FRESCA", "1")
    magatzem: dict[str, list[dict]] = {
        "clubs": [
            {"fcb_id": n, "nom": n}
            for n in ("BC OLESA", "C.B.OLESA", "VILANOVA", "C.B.VILANOVA", "Descans")
        ],
        "lliga_standings": [{"club_fcb_id": "VILANOVA", "equip": "VILANOVA"}],
        "lliga_player_rankings": [{"club_fcb_id": "C.B.OLESA", "jugador": "X"}],
        "lliga4m_standings": [{"club_fcb_id": "Descans", "equip": "Descans"}],
    }
    monkeypatch.setattr(cloud_sync, "get_client", lambda: _Client(magatzem))
    cloud_sync.publish_rankings(db_path=tmp_path / "t.db")

    assert {f["fcb_id"] for f in magatzem["clubs"]} == {
        "BC OLESA",
        "C.B.VILANOVA",
        "C.B.BANYOLES",
    }
    assert magatzem["lliga_standings"][0]["club_fcb_id"] == "C.B.VILANOVA"
    assert magatzem["lliga_player_rankings"][0]["club_fcb_id"] == "BC OLESA"
    assert magatzem["lliga4m_standings"][0]["club_fcb_id"] is None
    jugador = next(f for f in magatzem["players"] if f["fcb_id"] == "7")
    assert jugador["club_fcb_id"] == "BC OLESA"


def test_des_de_la_bd_local_no_es_reapunta_res(tmp_path, monkeypatch) -> None:
    c = _bd(tmp_path)
    c.commit()
    c.close()
    monkeypatch.delenv("FCBILLAR_BD_FRESCA", raising=False)
    magatzem: dict[str, list[dict]] = {
        "clubs": [{"fcb_id": "VILANOVA", "nom": "VILANOVA"}],
        "lliga_standings": [{"club_fcb_id": "VILANOVA", "equip": "VILANOVA"}],
    }
    monkeypatch.setattr(cloud_sync, "get_client", lambda: _Client(magatzem))
    cloud_sync.publish_rankings(db_path=tmp_path / "t.db")
    assert magatzem["lliga_standings"][0]["club_fcb_id"] == "VILANOVA"
