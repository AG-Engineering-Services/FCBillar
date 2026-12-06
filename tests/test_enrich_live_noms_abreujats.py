"""Els noms abreujats del rànquing inicial també troben la fitxa del jugador.

Sant Adrià, desembre del 2026: el PDF del rànquing inicial escriu «HERNÁNDEZ
HDEZ, FRANCESC», i la fitxa és «HERNÁNDEZ HERNÁNDEZ, FRANCESC». El cap de sèrie
es quedava sense fitxa i el rànquing d'opens calculat no li comptava l'open.
"""

from __future__ import annotations

from fcbillar import cloud_sync
from tests.test_publish_lliga_retirada import ClientFals


def test_hdez_casa_amb_hernandez() -> None:
    sb = ClientFals(
        {
            "players": [
                {"nom": "HERNÁNDEZ HERNÁNDEZ, FRANCESC", "fcb_id": "1234"},
                {"nom": "HERNÁNDEZ LÓPEZ, JONATAN", "fcb_id": "5678"},
            ]
        }
    )
    payload = {
        "name": "OPEN TRES BANDES SANT ADRIA",
        "phases": [
            {
                "label": "Fase Final (K.O.)",
                "kind": "ko",
                "groups": [],
                "ko_matches": [],
                "provisional_players": [{"name": "HERNÁNDEZ HDEZ, FRANCESC", "source": "reservat"}],
            }
        ],
        "classification": [],
    }

    cloud_sync._enrich_live_payload(payload, sb, open_name=payload["name"], division_id=223)

    assert payload["player_ids"] == {"HERNÁNDEZ HDEZ, FRANCESC": "1234"}
