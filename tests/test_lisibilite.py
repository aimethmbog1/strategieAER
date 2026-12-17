"""Contraste (WCAG 2.2 AA : 4,5 pour 1) des pastilles à texte blanc, titre de premier niveau, et téléchargement lourd préparé au clic."""
import re
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent


def contraste(a: str, b: str = "#FFFFFF") -> float:
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def test_pastilles_du_data_center():
    from dc.ui import COULEURS, COULEURS_SYSTEME
    for nom, c in {**COULEURS, **COULEURS_SYSTEME}.items():
        assert contraste(c) >= 4.5, (nom, c, round(contraste(c), 2))


def test_tuiles_de_la_gmao():
    t = next((RACINE / "vues").glob("23_*.py")).read_text(encoding="utf-8")
    blocs = re.findall(r"🚨.*?#5D6D7E", t, re.S) + [l for l in t.splitlines() if "Mes infos BI" in l or '"Nouvelle": "#' in l or '"Att. pièces": "#' in l]
    couleurs = {c for b in blocs for c in re.findall(r"#[0-9A-Fa-f]{6}", b)}
    assert len(couleurs) >= 8
    for c in couleurs:
        assert contraste(c) >= 4.5, (c, round(contraste(c), 2))


@pytest.mark.parametrize("p", ["00_*.py"])
def test_titre_de_premier_niveau(p):
    assert "<h1>" in next((RACINE / "vues").glob(p)).read_text(encoding="utf-8")
    assert "<h1>" in (RACINE / "dc/ui.py").read_text(encoding="utf-8")


def test_le_classeur_de_12_mo_est_prepare_au_clic():
    t = next((RACINE / "vues").glob("27_*.py")).read_text(encoding="utf-8")
    assert "lambda c=contenu: c" in t and 'complet", contenu' not in t
