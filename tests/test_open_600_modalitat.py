"""L'Open 600 de Llinars: de tres bandes al rànquing, fora del circuit d'opens."""

from fcbillar.avisos import _es_3b
from fcbillar.cloud_sync import _open_modality


def test_compta_com_a_tres_bandes_pero_no_es_del_circuit():
    # Sense modalitat, les partides del 27 i 28/12/2026 no sortien a cap fitxa.
    assert _open_modality("OPEN 600 LLINARS") == "Tres Bandes"
    assert _open_modality("OPEN LLIURE PUNT D'ATAC") == "Lliure"
    assert _open_modality("BIATHLO") == ""
    assert not _es_3b("OPEN 600 LLINARS", "Tres Bandes")
    assert _es_3b("OPEN TRES BANDES SANT ADRIA", "Tres Bandes")
