"""Ancien total de 8 600 compteurs remplacé partout ; une valeur choisie par l'utilisateur est conservée."""
import pandas as pd

from tests.test_qualite_sauvegarde import base, _page  # noqa: F401
from utils import parc_compteurs as PC, storage
from utils.parametres import memoriser, valeur


def _champ(at, mot):
    return next(n for n in at.number_input if mot in n.label)


def test_ancienne_valeur_enregistree_remplacee(base):
    memoriser("recettes", "parc", 8600)
    at = _page("18_")
    assert not at.exception and _champ(at, "parc de référence").value == 36331
    _champ(at, "parc de référence").set_value(30000).run()
    assert _champ(_page("18_"), "parc de référence").value == 30000


def test_suit_un_nouvel_export(base):
    PC.retenir(pd.DataFrame({"x": range(40000)}), "Export Holley du 05/01/2027 rattaché")
    assert PC.reference_recettes() == 40000 and valeur("compteurs", "parc_holley")["date"] == "05/01/2027"


def test_plaidoyer(base):
    def ligne(v, s):
        return pd.DataFrame([{"Indicateur": PC.LIBELLE, "Indicator": "x", "Valeur": v, "Unité": "compteurs", "Source": s, "Date": "2026", "Statut": "Validé"}])
    storage.enregistrer("plaidoyer_references", ligne(8600.0, "Rapport institutionnel 2026"))
    at = _page("20_")
    assert not at.exception
    r = storage.charger("plaidoyer_references").set_index("Indicateur").loc[PC.LIBELLE]
    assert r["Valeur"] == 36331 and "Holley" in r["Source"] and r["Statut"] == "Provisoire"
    perso = ligne(35000.0, "Comptage du service")
    assert PC.corriger_references(perso) is perso
    assert not [w for w in at.warning if "supérieurs aux compteurs installés" in w.value]


def test_plus_d_ancien_total_dans_les_pages(base):
    from utils.plaidoyer import REFERENCES_DEFAUT
    from utils.plaidoyer_textes import TEXTES_DEFAUT
    assert all(v != 8600 for _a, _b, v, *_ in REFERENCES_DEFAUT)
    assert all(a not in t for a in PC._PHRASES for paire in TEXTES_DEFAUT.values() for t in paire)
