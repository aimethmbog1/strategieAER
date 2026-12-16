"""Un clic pendant un chargement interrompt le script à n'importe quel accès à la session : l'exécution suivante doit s'en remettre."""
import pandas as pd
import pytest

from utils import personnel, storage


class Interruption(BaseException):
    """Comme RerunException : n'est pas rattrapée par « except Exception »."""


class Session(dict):
    """Session qui s'interrompt au n-ième accès, comme Streamlit le fait quand l'utilisateur clique."""
    reste = None

    def _acces(self):
        if self.reste is not None:
            self.reste -= 1
            if self.reste < 0:
                self.reste = None
                raise Interruption

    def __getitem__(self, k):
        self._acces()
        return super().__getitem__(k)

    def __setitem__(self, k, v):
        self._acces()
        super().__setitem__(k, v)

    def __contains__(self, k):
        self._acces()
        return super().__contains__(k)

    def get(self, k, d=None):
        self._acces()
        return super().get(k, d)

    def pop(self, k, *d):
        self._acces()
        return super().pop(k, *d)


EQ = pd.DataFrame({"Nom": ["A"], "Rôle": ["Chauffeur"], "Antenne": ["X"]})
POOL = pd.DataFrame({"Nom": ["B"], "Profil": ["Autre"]})


@pytest.mark.parametrize("stocke", [False, True], ids=["classeur", "base"])
def test_personnel_repris_apres_interruption(monkeypatch, stocke):
    base = {"personnel_signature": pd.DataFrame({"signature": [personnel._signature(EQ, POOL)]}), "personnel_equipes": EQ.assign(Nom="DEPLACE"),
            "personnel_unassigned": POOL, "personnel_mouvements": None} if stocke else {}
    monkeypatch.setattr(personnel, "charger", lambda nom: base.get(nom))
    interruptions = 0
    for n in range(30):
        s = Session()
        monkeypatch.setattr(personnel.st, "session_state", s)
        s.reste = n
        try:
            personnel.get_effective_roster(EQ, POOL)
        except Interruption:
            interruptions += 1
        s.reste = None
        eq, pool = personnel.get_effective_roster(EQ, POOL)
        assert eq["Nom"].tolist() == (["DEPLACE"] if stocke else ["A"]) and pool["Nom"].tolist() == ["B"]
        assert len(personnel.get_mouvements()) == 0
    assert interruptions >= 4


@pytest.mark.parametrize("deja_lu", [False, True], ids=["premiere_lecture", "version_plus_recente"])
def test_registre_garde_sa_protection_apres_interruption(monkeypatch, deja_lu):
    neuf = pd.DataFrame({"a": [2]})
    monkeypatch.setattr(storage, "_charger_versionne", lambda nom: (neuf.copy(), "v2", True))
    monkeypatch.setattr(storage, "versions", lambda: {"reg": ("v2", "autre")})
    monkeypatch.setattr(storage.st, "toast", lambda *a, **k: None)
    interruptions = 0
    for n in range(40):
        s = Session()
        monkeypatch.setattr(storage.st, "session_state", s)
        if deja_lu:
            vieux = pd.DataFrame({"a": [1]})
            s.update({"reg": vieux, "_empreinte_reg": storage._empreinte(vieux), "_version_reg": "v1", "_vu_reg": 0, "_visite": 1})
        s.reste = n
        try:
            storage.session_ou_stockage("reg", pd.DataFrame)
        except Interruption:
            interruptions += 1
        s.reste = None
        s["_visite"] = s.get("_visite", 0) + 1
        assert storage.session_ou_stockage("reg", pd.DataFrame)["a"].tolist() == [2], n
        assert storage._version_attendue("reg") == "v2" and not storage._modifie_localement("reg"), n
    assert interruptions >= 4
