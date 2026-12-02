"""Page 27 — Tableau de bord des compteurs : chaque carte de statistique ouvre son détail."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

RACINE = Path(__file__).resolve().parent.parent
PAGE = next(str(p) for p in (RACINE / "vues").glob("27_*.py"))
CARTES = ["retenus", "rattaches", "proposes", "non_rattaches", "prefixe", "equipees", "sans_compteur", "puissance",
          "prevus", "realisation"]


@pytest.fixture(scope="module")
def page():
    import os
    os.chdir(RACINE)
    os.environ["AER_AUTH_DISABLED"] = "1"
    return AppTest.from_file(PAGE, default_timeout=180).run()


@pytest.mark.parametrize("carte", CARTES)
def test_carte_ouvre_le_detail(page, carte):
    titre = next(b.label for b in page.button if b.key == f"kpib_{carte}").split("  \n")[0]
    page.button(key=f"kpib_{carte}").click().run()
    assert not page.exception, [e.value for e in page.exception]
    assert any(s.value.startswith(titre + " :") for s in page.subheader), f"détail de « {titre} » absent"
