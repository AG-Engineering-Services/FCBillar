"""Prova de marcadors en directe: lectura de la miniatura de YouTube de cada billar."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image

from fcb_opens import marcadors_directe as md

FIXTURES = Path(__file__).parent / "fixtures" / "marcadors"


def test_grup_del_titol() -> None:
    assert md.grup_del_titol("X OPEN SANT ADRIÀ/ PPP/ Grupo R/ E. Corominas VS M. Lozano") == "R"
    assert md.grup_del_titol("X OPEN SANT ADRIÀ/ PPP/ Grupo AE/ L. Villar VS Y. Mancipe") == "AE"
    assert md.grup_del_titol("X OPEN SANT ADRIÀ/ PPP/ G-F/ TORRICOS VS MARTÍNEZ") == "F"
    assert md.grup_del_titol("Liga Cat. 3Bandas/HONOR/ GB/ Sant Adrià vs Monforte") is None


def test_nom_complet_dins_del_grup() -> None:
    grup = ["COROMINAS FRANCH, ESTEVE", "LOZANO HERRERO, MANUEL", "LIMONES VILLALBA, ANTONIO"]
    assert md.nom_complet("LOZANO FH", grup) == "LOZANO HERRERO, MANUEL"
    assert md.nom_complet("YANEZ", ["YÁÑEZ ACUÑA, ENRIQUE", "CASTILLO ALGAR, JUAN CARLOS"]) == (
        "YÁÑEZ ACUÑA, ENRIQUE"
    )
    # Dos del mateix cognom al grup: no s'endevina.
    assert md.nom_complet("LOZANO", ["LOZANO HERRERO, MANUEL", "LOZANO VILLEGAS, MAURICIO"]) is None


def test_fila_per_al_grup_i_partida_acabada() -> None:
    grups = {"U": ("PRE-PRÈVIA", ["YÁÑEZ ACUÑA, ENRIQUE", "CASTILLO ALGAR, JUAN CARLOS"])}
    lectura = md.Lectura(
        billar=1,
        video_id="qpeVVadI3Og",
        titol="X OPEN SANT ADRIÀ/ PPP/ Grupo U/ JC. Castillo VS  E. Yáñez",
        estat="joc",
        nom_a="YANEZ",
        nom_b="CASTILLO",
        car_a=20,
        car_b=7,
        entrades=33,
    )
    fila = md.fila_per_al_grup(lectura, 223, grups)
    assert fila["group_label"] == "Grup U" and fila["phase"] == "PRE-PRÈVIA"
    assert (fila["player_a"], fila["car_a"], fila["car_b"]) == ("YÁÑEZ ACUÑA, ENRIQUE", 20, 7)
    assert not fila["finished"]
    lectura.car_a = 30
    assert md.fila_per_al_grup(lectura, 223, grups)["finished"]
    # Títol d'un grup que no és de l'open: manen els noms del marcador.
    lectura.titol = "X OPEN SANT ADRIÀ/ PPP/ Grupo Q/ altres"
    assert md.fila_per_al_grup(lectura, 223, grups)["group_label"] == "Grup U"
    # Ni els noms ni el títol porten a cap grup de l'open: no es desa.
    lectura.nom_a = lectura.nom_b = ""
    assert md.fila_per_al_grup(lectura, 223, grups) is None


def test_estat_de() -> None:
    base = {"escalfament": False, "pausa": False, "grafica": False, "car_a": 3, "car_b": 6}
    assert md.estat_de(base) == "joc"
    assert md.estat_de({**base, "pausa": True}) == "pausa"
    assert md.estat_de({**base, "escalfament": True}) == "escalfament"
    assert md.estat_de({**base, "car_a": None, "car_b": None}) == "sense_marcador"
    assert md.estat_de({**base, "grafica": True}) == "acabada"


def test_grups_del_payload() -> None:
    payload = {
        "phases": [
            {
                "label": "PRE-PRÈVIA",
                "groups": [{"label": "Grup R", "standings": [{"player_name": "A"}]}],
            }
        ]
    }
    assert md.grups_del_payload(payload) == {"R": ("PRE-PRÈVIA", ["A"])}


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="cal tesseract-ocr")
def test_llegeix_miniatures_reals() -> None:
    # Sant Adrià 2026-11-29. Billar 1: Yáñez 20 - Castillo 7, 33 entrades; el nom
    # del jugador sense torn és gris. Billar 4: Corominas 16 - Lozano H. 8 en pausa,
    # amb les entrades tapades pel quadre vermell.
    joc = md.llegeix_marcador((FIXTURES / "billar1_joc.jpg").read_bytes())
    assert (joc["nom_a"], joc["car_a"], joc["car_b"], joc["entrades"]) == ("YANEZ", 20, 7, 33)
    assert joc["nom_b"] == "CASTILLO" and md.estat_de(joc) == "joc"
    pausa = md.llegeix_marcador((FIXTURES / "billar4_pausa.jpg").read_bytes())
    assert (pausa["nom_a"], pausa["car_a"], pausa["car_b"]) == ("COROMINAS", 16, 8)
    assert md.estat_de(pausa) == "pausa"


def test_hi_ha_partida_prevista_segons_l_horari() -> None:
    from datetime import UTC, datetime

    from fcbillar.cloud_sync import hi_ha_partida_prevista

    def payload(jugades: int, data: str, hora: str = "16:00", ko: list | None = None) -> dict:
        grup = {
            "n_matches_played": jugades,
            "n_matches_total": 3,
            "schedule": {"date": data, "billar": 1, "matches": [{"type": "2-3", "time": hora}]},
        }
        return {"phases": [{"groups": [grup], "ko_matches": ko or []}]}

    # 29/11/2026 a les 16:30 a Barcelona (15:30 UTC): partida de les 16:00 en joc.
    ara = datetime(2026, 11, 29, 15, 30, tzinfo=UTC)
    assert hi_ha_partida_prevista([payload(1, "2026-11-29")], ara)
    # A les 23:00 ja no; ni un grup d'un altre dia, ni un grup acabat.
    assert not hi_ha_partida_prevista(
        [payload(1, "2026-11-29")], datetime(2026, 11, 29, 22, tzinfo=UTC)
    )
    assert not hi_ha_partida_prevista([payload(1, "2026-11-30")], ara)
    assert not hi_ha_partida_prevista([payload(3, "2026-11-29")], ara)
    assert not hi_ha_partida_prevista([], ara)
    # Sense horari, o amb una eliminatòria pendent: per si de cas, sí.
    sense = payload(1, "2026-11-29")
    del sense["phases"][0]["groups"][0]["schedule"]
    assert hi_ha_partida_prevista([sense], ara)
    assert hi_ha_partida_prevista(
        [payload(3, "2026-11-29", ko=[{"punts_a": 0, "punts_b": 0}])], ara
    )


def test_xifres_del_marcador_sense_tesseract() -> None:
    # Tesseract confonia el 5 d'aquest rètol: un 5 sortia 3 i un 25, 29 o 295.
    def xifres(nom: str) -> tuple:
        im = Image.open(FIXTURES / nom).convert("RGB")
        return tuple(md._numero(im.crop(md.ZONES[c])) for c in ("car_a", "car_b", "entrades"))

    assert xifres("billar2_cinc.jpg") == (5, 15, 25)
    assert xifres("billar4_vint-i-cinc.jpg") == (25, 15, 24)
    assert xifres("billar1_joc.jpg") == (20, 7, 33)
    # En pausa, el quadre vermell tapa les entrades i no ha d'afegir xifres.
    assert xifres("billar4_pausa.jpg")[:2] == (16, 8)


def test_grafica_de_final_es_partida_acabada() -> None:
    camps = md.llegeix_marcador((FIXTURES / "billar3_grafica.jpg").read_bytes())
    assert md.estat_de(camps) == "acabada" and camps["car_a"] is None


def test_el_grup_surt_dels_noms_si_el_titol_no_s_ha_canviat() -> None:
    grups = {
        "R": ("PRE-PRÈVIA", ["COROMINAS FRANCH, ESTEVE", "LIMONES VILLALBA, ANTONIO"]),
        "U": ("PRE-PRÈVIA", ["YÁÑEZ ACUÑA, ENRIQUE", "DEIBIS FERNÁNDEZ, YHOJAN"]),
    }
    # El títol diu un grup, i al billar ja hi juguen dos jugadors d'un altre.
    lectura = md.Lectura(
        billar=4,
        video_id="x",
        titol="X OPEN SANT ADRIÀ/ PPP/ Grupo R/ E. Corominas VS M. Lozano",
        estat="joc",
        nom_a="DEIBIS",
        nom_b="YANEZ",
        car_a=3,
        car_b=2,
        entrades=4,
    )
    assert md.grup_del_titol_o_dels_noms(lectura, grups) == "U"
    # Noms il·legibles: el del títol.
    lectura.nom_a = lectura.nom_b = ""
    assert md.grup_del_titol_o_dels_noms(lectura, grups) == "R"


def test_nom_illegible_es_dedueix_del_titol() -> None:
    # Grup U de Sant Adrià: el marcador llegia Yáñez però no Deibis, en gris.
    grups = {
        "U": (
            "PRE-PRÈVIA",
            ["DEIBIS FERNÁNDEZ, YHOJAN", "YÁÑEZ ACUÑA, ENRIQUE", "CASTILLO ALGAR, JUAN CARLOS"],
        )
    }
    lectura = md.Lectura(
        billar=1,
        video_id="T24G2Undeb4",
        titol="X OPEN SANT ADRIÀ/ PPP/ Grupo U/ Y DeibisVS  E. Yáñez",
        estat="joc",
        nom_a="",
        nom_b="YANEZ",
        car_a=14,
        car_b=18,
        entrades=15,
    )
    fila = md.fila_per_al_grup(lectura, 223, grups)
    assert (fila["player_a"], fila["player_b"]) == (
        "DEIBIS FERNÁNDEZ, YHOJAN",
        "YÁÑEZ ACUÑA, ENRIQUE",
    )


def test_nom_illegible_amb_el_cognom_escurcat_al_titol() -> None:
    # Grup X de Sant Adrià: «J. Pelegrí» al títol, PELEGRÍN al grup; el marcador
    # llegia «BF PGRN I» (en gris, durant la pausa).
    grups = {
        "X": (
            "PRE-PRÈVIA",
            ["CAMPOS GONZÁLEZ, JºMª", "PELEGRÍN MARTÍNEZ, JORGE", "SANTOS PÉREZ, JOAN"],
        )
    }
    lectura = md.Lectura(
        billar=4,
        video_id="tI68hixdw4w",
        titol="X OPEN SANT ADRIÀ/ PP/ Grupo X/ J. Mª Campos VS J. Pelegrí",
        estat="pausa",
        nom_a="CAMPOS",
        nom_b="BF PGRN I",
        car_a=8,
        car_b=8,
        entrades=None,
    )
    fila = md.fila_per_al_grup(lectura, 223, grups)
    assert fila["player_b"] == "PELEGRÍN MARTÍNEZ, JORGE"


def test_el_video_en_directe_es_recorda_mentre_dura_la_partida(monkeypatch) -> None:
    from datetime import UTC, datetime, timedelta

    crides: list[str] = []
    monkeypatch.setattr(
        md, "emissio_en_directe", lambda c, y: crides.append(c) or ("nou", "títol nou")
    )
    monkeypatch.setattr(md, "miniatura", lambda v: b"")
    camps = {
        "escalfament": False,
        "pausa": False,
        "grafica": False,
        "car_a": 12,
        "car_b": 9,
        "entrades": 20,
        "nom_a": "A",
        "nom_b": "B",
    }
    monkeypatch.setattr(md, "llegeix_marcador", lambda img: dict(camps))
    fa_un_minut = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    def anterior(**kw):
        base = dict(
            billar=1,
            video_id="vell",
            titol="títol vell",
            estat="joc",
            car_a=10,
            car_b=8,
            entrades=18,
            llistat=fa_un_minut,
        )
        return md.Lectura(**{**base, **kw})

    # En joc: el mateix vídeo, sense mirar el canal.
    x = md._llegeix_billar(1, "canal", anterior(), {}, "yt-dlp", None, lambda *a: None)
    assert x.video_id == "vell" and crides == []
    # Partida acabada (50 entrades) o a l'escalfament: es torna a mirar el canal.
    for previa in (anterior(entrades=50), anterior(estat="escalfament")):
        x = md._llegeix_billar(1, "canal", previa, {}, "yt-dlp", None, lambda *a: None)
        assert x.video_id == "nou"
    assert crides == ["canal", "canal"]


def test_partida_ko_es_casa_pels_dos_noms():
    """Setzens de Sant Adrià (2026-12-08): la Fase Final no té grups."""
    payload = {
        "phases": [
            {"kind": "group", "label": "PRÈVIA", "groups": [{"label": "Grup P", "standings": []}]},
            {
                "kind": "ko",
                "label": "Fase Final (K.O.)",
                "ko_matches": [
                    {"player_a": f"A{i}, X", "player_b": f"B{i}, Y", "is_played": False}
                    for i in range(15)
                ]
                + [
                    {
                        "player_a": "PRATS PERI, IVÁN",
                        "player_b": "COROMINAS FRANCH, ESTEVE",
                        "is_played": False,
                    }
                ],
            },
        ]
    }
    grups = md.grups_del_payload(payload)
    lectura = md.Lectura(
        billar=1,
        video_id="v",
        titol="X OPEN SANT ADRIÀ / Setzens / Prats vs Corominas",
        estat="joc",
        nom_a="COROMINAS",
        nom_b="PRATS",
        car_a=12,
        car_b=9,
        entrades=20,
    )
    fila = md.fila_per_al_grup(lectura, 223, grups)
    assert fila["group_label"] == "SETZENS"
    assert fila["phase"] == "SETZENS"
    assert (fila["player_a"], fila["player_b"]) == ("COROMINAS FRANCH, ESTEVE", "PRATS PERI, IVÁN")


def test_ko_mana_sobre_grups_acabats_i_no_acaba_a_30():
    """Un Pérez i un Sánchez d'un grup acabat de la prèvia no han de fer ambigu el
    marcador dels setzens (Sant Adrià, 2026-12-08), i 36–18 encara es juga."""
    payload = {
        "phases": [
            {
                "kind": "group",
                "label": "PRÈVIA",
                "groups": [
                    {
                        "label": "Grup C",
                        "standings": [
                            {"player_name": "PÉREZ LÓPEZ, JOAN"},
                            {"player_name": "SÁNCHEZ RUIZ, PERE"},
                        ],
                        "matches": [{"is_played": True}],
                    }
                ],
            },
            {
                "kind": "ko",
                "label": "SETZENS",
                "ko_matches": [
                    {"player_a": "PÉREZ ZORRILLA, RAFAEL", "player_b": "SÁNCHEZ GALLEGO, JOEL"}
                ],
            },
        ]
    }
    lectura = md.Lectura(
        billar=2,
        video_id="v",
        titol="X OPEN SANT ADRIÀ/ 16ens / R. Zorrilla VS J. Sánchez",
        estat="joc",
        nom_a="PEREZ",
        nom_b="SANCHEZ G",
        car_a=36,
        car_b=18,
        entrades=30,
    )
    fila = md.fila_per_al_grup(lectura, 223, md.grups_del_payload(payload))
    assert (fila["player_a"], fila["player_b"]) == (
        "PÉREZ ZORRILLA, RAFAEL",
        "SÁNCHEZ GALLEGO, JOEL",
    )
    assert fila["finished"] is False


GRUPS_LLINARS = {
    "A": ("PRÈVIA", ["TORRENTS CASAS, SERGI", "MARTÍN TOVAR, FRANCISCO", "BUITRAGO, IKER"]),
    "G": ("PRÈVIA", ["JOSÉ TORRISCO, ENRIQUE", "JUSTICIA RODRÍGUEZ, EMILIO", "RODRIGUEZ, EDUARD"]),
}


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="cal tesseract-ocr")
def test_llegeix_el_marcador_de_llinars() -> None:
    def camps(nom: str) -> dict:
        return md.llegeix_marcador_llinars((FIXTURES / nom).read_bytes())

    joc = camps("llinars_joc.jpg")
    assert (joc["car_a"], joc["car_b"], joc["entrades"], md.estat_de(joc)) == (6, 1, 3, "joc")
    billar2 = camps("llinars_billar2.jpg")
    assert (billar2["car_a"], billar2["car_b"], billar2["entrades"]) == (1, 1, 3)
    descans = camps("llinars_descans.jpg")
    assert (descans["car_a"], descans["car_b"], md.estat_de(descans)) == (13, 0, "pausa")
    assert md.estat_de(camps("llinars_escalfament.jpg")) == "escalfament"
    assert md.estat_de(camps("llinars_transicio.jpg")) == "sense_marcador"

    # Al títol, Torrents va primer; al marcador, Martín és a l'esquerra.
    lectura = md.Lectura(
        1,
        "x",
        "II TORNEIG 600 - GRUP A - SERGI TORRENTS vs FRANCISCO MARTÍN",
        "joc",
        **{k: joc[k] for k in ("nom_a", "nom_b", "car_a", "car_b", "entrades")},
    )
    f = md.fila("LLINARS", lectura, 225, GRUPS_LLINARS)
    assert f is not None
    assert (f["player_a"], f["car_a"]) == ("MARTÍN TOVAR, FRANCISCO", 6)
    assert (f["player_b"], f["car_b"]) == ("TORRENTS CASAS, SERGI", 1)
    assert f["group_label"] == "Grup A" and not f["finished"]


def test_fila_pel_titol_de_llinars() -> None:
    titol = "II TORNEIG 600 - GRUP G - EDUARD RODRIGUEZ vs EMILIO JUSTICIA"

    def fila(nom_a: str, nom_b: str, car_a: int = 3, grup: str = titol) -> dict | None:
        lectura = md.Lectura(1, "x", grup, "joc", nom_a, nom_b, car_a, 5, 9)
        return md.fila("LLINARS", lectura, 225, GRUPS_LLINARS)

    f = fila("EDUARD RODRIGUEZ", "EMILIO JUSTICIA")
    assert f is not None and f["player_a"] == "RODRIGUEZ, EDUARD"
    f = fila("EDUARD RODRIGUEZ", "EMILIO JUSTICIA", car_a=25)
    assert f is not None and f["finished"]
    # Sense saber qui és a l'esquerra, o amb una lectura impossible, cap fila.
    assert fila("", "") is None
    assert fila("EDUARD RODRIGUEZ", "EMILIO JUSTICIA", car_a=40) is None
    assert fila("EDUARD RODRIGUEZ", "EMILIO JUSTICIA", grup="II TORNEIG 600") is None


def test_llinars_conserva_el_que_no_es_llegeix(monkeypatch: pytest.MonkeyPatch) -> None:
    titol = "II TORNEIG 600 - GRUP G - EDUARD RODRIGUEZ vs EMILIO JUSTICIA"
    camps = {"pausa": False, "escalfament": False, "grafica": False, "nom_a": "", "nom_b": ""}
    monkeypatch.setattr(md, "fotograma_del_tros", lambda *a: b"")
    previa = md.Lectura(1, "x", titol, "joc", "EMILIO JUSTICIA", "", 4, 10, 16, esquerra=2)

    def llegeix(**k: int | None) -> md.Lectura | None:
        monkeypatch.setattr(md, "llegeix_marcador_llinars", lambda jpg: {**camps, **k})
        return md._llegeix_emissio(1, "x", titol, previa, "yt-dlp", None, lambda *a: None)

    # Noms il·legibles: el costat de la lectura anterior, amb les xifres noves.
    x = llegeix(car_a=4, car_b=11, entrades=17)
    assert x is not None and x.esquerra == 2
    f = md.fila("LLINARS", x, 225, GRUPS_LLINARS)
    assert f is not None and (f["player_b"], f["car_b"]) == ("RODRIGUEZ, EDUARD", 11)
    # Una xifra il·legible: la lectura anterior sencera.
    assert llegeix(car_a=None, car_b=11, entrades=17) == previa


def test_l_enllac_es_demana_un_cop_i_es_respecta_el_bloqueig(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    crides: list[str] = []
    respostes = {
        "a": SimpleNamespace(returncode=0, stdout="https://x/llista\n", stderr=""),
        "b": SimpleNamespace(returncode=1, stdout="", stderr="confirm you're not a bot"),
    }

    def run(cmd: list[str], **k: object) -> SimpleNamespace:
        vid = cmd[-1].split("=")[-1]
        crides.append(vid)
        return respostes[vid]

    monkeypatch.setattr(md.subprocess, "run", run)
    enllacos: dict[str, str] = {}
    for _ in range(3):
        assert md._enllac("a", "yt-dlp", None, enllacos) == "https://x/llista"
    assert crides == ["a"]
    for _ in range(3):
        with pytest.raises(RuntimeError):
            md._enllac("b", "yt-dlp", None, enllacos)
    assert crides == ["a", "b"]
    # Amb la pausa posada, les emissions que ja tenen enllaç es continuen llegint.
    assert md._enllac("a", "yt-dlp", None, enllacos) == "https://x/llista"


def test_la_pantalla_final_no_es_llegeix_com_a_marcador() -> None:
    titol = "II TORNEIG 600 - GRUP G - EDUARD RODRIGUEZ vs EMILIO JUSTICIA"

    def lectura(nom_a: str, nom_b: str, *xifres: int) -> md.Lectura:
        return md.Lectura(1, "x", titol, "joc", nom_a, nom_b, *xifres)

    previa = lectura("EMILIO JUSTICIA", "EDUARD RODRIGUEZ", 19, 24, 42)
    assert md._es_pantalla_final(lectura("LJA", "SE", 9, 9, 9), previa)
    # Una correcció de l'àrbitre, amb els noms al seu lloc.
    assert not md._es_pantalla_final(
        lectura("EMILIO JUSTICIA", "EDUARD RODRIGUEZ", 19, 23, 42), previa
    )
    # El compte avança i els noms no es llegeixen: partida normal.
    assert not md._es_pantalla_final(lectura("", "", 20, 24, 43), previa)


def test_llinars_casa_pels_noms_encara_que_la_lletra_sigui_d_un_altre_grup() -> None:
    grups = {
        "H": ("PRÈVIA", ["YÁÑEZ ACUÑA, ENRIQUE", "GARCIA, JOAN", "SERRA, JOAQUIM"]),
        "N": ("PRÈVIA", ["ALBERICH, VICENTE", "RALITA ROS, JOAN", "BADIA LÓPEZ, JOAQUIM"]),
    }
    titol = "II TORNEIG 600 - GRUP H - JOAN RALITA vs JOAQUIM BADIA"
    x = md.Lectura(1, "x", titol, "joc", "JOAQUIM BADIA", "JOAN RALITA", 3, 5, 9)
    f = md.fila("LLINARS", x, 225, grups)
    assert f is not None
    assert (f["group_label"], f["player_b"], f["car_b"]) == ("Grup N", "RALITA ROS, JOAN", 5)


def test_un_403_amb_l_enllac_acabat_de_demanar_fa_esperar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    demanats: list[str] = []

    def run(cmd: list[str], **k: object) -> SimpleNamespace:
        demanats.append(cmd[-1])
        return SimpleNamespace(returncode=0, stdout="https://x/llista\n", stderr="")

    def curl(*a: object) -> bytes:
        raise RuntimeError("curl: (22) The requested URL returned error: 403")

    monkeypatch.setattr(md.subprocess, "run", run)
    monkeypatch.setattr(md, "_curl", curl)
    enllacos: dict[str, str] = {}
    for _ in range(3):
        with pytest.raises(RuntimeError):
            md.fotograma_del_tros("a", enllacos=enllacos)
    assert len(demanats) == 1
    # Un enllaç que ja servia i ha caducat no fa esperar ningú.
    enllacos = {"a": "https://x/vella"}
    with pytest.raises(RuntimeError):
        md.fotograma_del_tros("a", enllacos=enllacos)
    assert enllacos == {}


def test_sense_imatge_surt_la_partida_sense_xifres(monkeypatch: pytest.MonkeyPatch) -> None:
    def falla(*a: object, **k: object) -> bytes:
        raise RuntimeError("curl: (22) The requested URL returned error: 403")

    monkeypatch.setattr(md, "fotograma_del_tros", falla)
    titol = "II TORNEIG 600 - GRUP H - VICENTE ALBERICH vs JOAN RALITA"
    grups = {"N": ("PRÈVIA", ["ALBERICH, VICENTE", "RALITA ROS, JOAN", "BADIA, JOAQUIM"])}

    def llegeix(previa: md.Lectura | None) -> md.Lectura | None:
        return md._llegeix_emissio(1, "x", titol, previa, "yt-dlp", None, lambda *a: None, {})

    primera = llegeix(None)
    assert primera is not None and primera.estat == "sense_imatge"
    f = md.fila("LLINARS", primera, 225, grups)
    assert f is not None
    assert (f["group_label"], f["player_a"], f["player_b"]) == (
        "Grup N",
        "ALBERICH, VICENTE",
        "RALITA ROS, JOAN",
    )
    assert (f["car_a"], f["car_b"], f["entrades"], f["finished"]) == (None, None, None, False)
    # La marca de temps s'ha de renovar: si no, la pàgina l'amagaria als 12 minuts.
    segona = llegeix(primera)
    assert segona is not None and segona is not primera
    # Una lectura bona recent val més que cap xifra.
    bona = md.Lectura(1, "x", titol, "joc", car_a=3, car_b=5, entrades=9)
    assert llegeix(bona) is bona
