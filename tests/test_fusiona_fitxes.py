"""Una fitxa `name:` que és un jugador federat escrit d'una altra manera s'hi fusiona.

Al núvol hi havia CUARTAS CARDENAS (`name:`) i CUARTAS CÁRDENAS (2516), GONZALEZ
TORRUBIA (`name:`) i TORRUBIA GONZÁLEZ (2006): la mateixa persona partida en
dues fitxes, amb les partides repartides entre totes dues.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from fcbillar import cloud_sync
from fcbillar.db.migrations import ensure_schema
from fcbillar.db.repository import Repository, clau_paraules
from fcbillar.models import Game, Player
from tests.test_retirada_sobrants_rankings import _Client, _Taula


@pytest.fixture
def repo(tmp_path: Path) -> Repository:
    return Repository(ensure_schema(tmp_path / "t.db"))


def _partida(a: str, b: str, dia: int) -> Game:
    return Game(
        data_partida=date(2026, 1, dia),
        competicio_nom="OPEN 3 BANDES",
        modalitat_codi_fcb=1,
        player1_fcb_id=a,
        player2_fcb_id=b,
        caramboles1=30,
        caramboles2=20,
        entrades=40,
        guanyador_fcb_id=a,
    )


def test_les_paraules_no_depenen_d_accents_ni_d_ordre() -> None:
    assert clau_paraules("TORRUBIA GONZÁLEZ, JOSÉ") == clau_paraules("gonzalez torrubia, jose")
    assert clau_paraules("CUARTAS CÁRDENAS, MARINO") != clau_paraules("CUARTAS, MARINO")


def test_un_nom_escrit_d_una_altra_manera_troba_la_fitxa_federada(repo: Repository) -> None:
    repo.upsert_player(Player(fcb_id="2006", nom="TORRUBIA GONZÁLEZ, JOSÉ"))
    assert repo.resolve_or_create_player_by_nom("GONZALEZ TORRUBIA, JOSE") == "2006"


def test_dues_fitxes_amb_les_mateixes_paraules_no_en_tria_cap(repo: Repository) -> None:
    repo.upsert_player(Player(fcb_id="1", nom="GARCIA LOPEZ, JOAN"))
    repo.upsert_player(Player(fcb_id="2", nom="LOPEZ GARCIA, JOAN"))
    assert repo.get_player_fcb_id_by_nom("GARCÍA LÓPEZ, JOAN") is None


def test_fusiona_la_provisional_i_s_enduu_les_partides(repo: Repository) -> None:
    repo.upsert_player(Player(fcb_id="9", nom="RIVAL, PERE"))
    provisional = repo.resolve_or_create_player_by_nom("CUARTAS CARDENAS, MARINO")
    assert provisional.startswith("name:")
    repo.upsert_game(_partida(provisional, "9", 3))
    repo.upsert_game(_partida("9", provisional, 4))
    repo.upsert_player(Player(fcb_id="2516", nom="CUARTAS CÁRDENAS, MARINO"))

    assert repo.fusiona_fitxes_provisionals() == [(provisional, "2516")]

    real = repo.get_player_id_by_fcb_id("2516")
    assert repo.get_player_id_by_fcb_id(provisional) is None
    files = repo.conn.execute(
        "SELECT player1_id, player2_id, guanyador_id FROM games ORDER BY data_partida"
    ).fetchall()
    assert files[0][0] == real and files[0][2] == real
    assert files[1][1] == real
    assert repo.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # Una segona passada no troba res més.
    assert repo.fusiona_fitxes_provisionals() == []


def test_sense_fitxa_federada_la_provisional_es_queda(repo: Repository) -> None:
    provisional = repo.resolve_or_create_player_by_nom("NOU, JUGADOR")
    assert repo.fusiona_fitxes_provisionals() == []
    assert repo.get_player_id_by_fcb_id(provisional) is not None


class _TaulaLike(_Taula):
    def like(self, camp: str, patro: str):
        prefix = patro.rstrip("*%")
        self._filtres.append(lambda f: str(f.get(camp, "")).startswith(prefix))
        return self


class _ClientLike(_Client):
    def table(self, nom: str):
        return _TaulaLike(self._m, nom)


def test_al_nuvol_es_retiren_les_provisionals_fusionades(monkeypatch) -> None:
    monkeypatch.setenv("FCBILLAR_BD_FRESCA", "1")
    m = {
        "players": [
            {"fcb_id": "2516"},
            {"fcb_id": "name:CUARTAS CARDENAS, MARINO"},
            {"fcb_id": "name:NOU, JUGADOR"},
        ]
    }
    n = cloud_sync._retira_fitxes_provisionals(
        _ClientLike(m), {"2516", "name:NOU, JUGADOR"}, lambda *_a: None
    )
    assert n == 1
    assert {f["fcb_id"] for f in m["players"]} == {"2516", "name:NOU, JUGADOR"}


def test_des_d_una_bd_vella_no_es_retira_cap_fitxa(monkeypatch) -> None:
    monkeypatch.delenv("FCBILLAR_BD_FRESCA", raising=False)
    m = {"players": [{"fcb_id": "name:A"}, {"fcb_id": "name:B"}]}
    assert cloud_sync._retira_fitxes_provisionals(_ClientLike(m), {"name:A"}, lambda *_a: None) == 0
    assert len(m["players"]) == 2
