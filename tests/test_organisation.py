"""Personnel, antennes et équipes : règles de gestion, puis parcours complet de la page dans une base jetable."""
import io
from pathlib import Path

import openpyxl
import pytest
from streamlit.testing.v1 import AppTest

from utils import organisation as O
from utils.data import load_workbook_data

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def data():
    return load_workbook_data((RACINE / "data.xlsx").read_bytes())


@pytest.fixture
def vierge(data):
    return O.etat_depart(data.equipes_rows, data.unassigned)


ZONES = {"NORD": ["nord"], "EXTRÊME-NORD": ["extremenord"], "ADAMAOUA": ["adamaoua"], "NORD-OUEST": ["nordouest", "ouest"], "SUD-OUEST": ["sudouest", "littoral"],
         "EST": ["est"], "DIRECTION GÉNÉRALE": ["centre"], "SUD": ["sud"]}


@pytest.fixture
def e(vierge, data):
    """Répartition d'essai, confirmée, avec ses équipes placées."""
    n, err = O.definir_repartition(vierge, {_ant(vierge, a): z for a, z in ZONES.items()}, True)
    assert not err
    return O.placer_equipes(n, O.proposer_equipes(n, data.sites))


def _id(e, morceau):
    return next(i for i, p in e["personnel"].items() if morceau.lower() in O.nom_complet(p).lower())


def _ant(e, nom):
    return next(i for i, a in e["antennes"].items() if a["nom"] == nom)


def test_rien_n_est_place_d_office(vierge, data):
    assert len(vierge["antennes"]) == 8 and len(vierge["equipes"]) == 14 and not vierge["zones"] and not vierge["affectations"]
    assert all(not q["antenne"] for q in vierge["equipes"].values()) and (O.rattacher(data.sites, vierge["zones"]) == "").all()
    O.synthese_antennes(vierge, data.sites), O.points_attention(vierge, data.sites), O.proposer_affectations(vierge)


def test_zones_d_office_de_la_premiere_version_retirees(e):
    ancien = {**e, "meta": {"zones_validees": False}, "zones": {**e["zones"], "littoral|moungo": _ant(e, "NORD-OUEST")}}
    pid = _id(e, "DJAWOE")
    ancien, _ = O.affecter(ancien, [{"equipe": "E-01", "poste": "Ingénieur", "pid": pid}])
    n = O.retirer_zones_d_office(ancien)
    assert n["zones"] == {"littoral|moungo": _ant(e, "NORD-OUEST")} and all(not q["antenne"] for q in n["equipes"].values())
    assert pid in n["affectations"]  # ce que l'utilisateur a saisi est gardé
    valide = {**ancien, "meta": {"zones_validees": True}}
    assert O.retirer_zones_d_office(valide)["zones"] == ancien["zones"] and O.retirer_zones_d_office(e) == e


def test_modifier_plusieurs_profils_tout_ou_rien(e):
    a, b = _id(e, "DJAWOE"), _id(e, "MBELE")
    d, _ = O.affecter(e, [{"equipe": "E-01", "poste": "Ingénieur", "pid": a}])
    fiche = lambda i, **x: {c: d["personnel"][i][c] for c in ("nom", "prenom", "profil", "statut")} | x  # noqa: E731
    n, err, lib = O.modifier_agents(d, {a: fiche(a, profil=O.CHEF), b: fiche(b, profil="Technicien")})
    assert not err and lib == ["DJAWOE Samuel"] and n["personnel"][b]["profil"] == "Technicien" and a not in n["affectations"]
    n, err, _ = O.modifier_agents(d, {b: fiche(b, profil="Technicien"), a: fiche(a, nom="")})
    assert err and n is d


def test_modifier_l_affectation(e):
    a, b, t = _id(e, "DJAWOE"), _id(e, "ABBA Ilyassa"), _id(e, "WABILA")
    fiche = lambda i, aff, **x: {**e["personnel"][i], "affectation": aff, **x}  # noqa: E731
    p1, p2 = {"equipe": "E-01", "poste": "Ingénieur"}, {"equipe": "E-02", "poste": "Ingénieur"}
    assert len(O.tous_les_postes(e)) == 64 and len(O.tous_les_postes(e, "Technicien")) == 28 and not O.tous_les_postes(e, "Cadre")
    d, err, _ = O.modifier_agents(e, {a: fiche(a, p1), b: fiche(b, p2)})
    assert not err and O.titulaire(d, "E-01", "Ingénieur") == a
    x, err, _ = O.modifier_agents(d, {a: fiche(a, p2), b: fiche(b, p1)})  # échange
    assert not err and O.titulaire(x, "E-01", "Ingénieur") == b and O.titulaire(x, "E-02", "Ingénieur") == a
    assert O.modifier_agents(d, {a: fiche(a, p2)})[1]  # occupé : refusé
    x, err, lib = O.modifier_agents(d, {a: fiche(a, p2)}, remplacer=True)
    assert not err and lib == [O.nom_complet(e["personnel"][b])] and not O.titulaire(x, "E-01", "Ingénieur")
    assert O.modifier_agents(d, {a: fiche(a, p1), b: fiche(b, p1)}, remplacer=True)[1]  # deux agents pour un poste
    assert O.modifier_agents(d, {t: fiche(t, p1)}, remplacer=True)[1]  # profil incompatible
    x, err, _ = O.modifier_agents(d, {t: fiche(t, {"equipe": "E-03", "poste": "Ingénieur"}, profil="Ingénieur")})
    assert not err and x["affectations"][t]["equipe"] == "E-03"  # profil et poste changés ensemble
    x, err, lib = O.modifier_agents(d, {a: fiche(a, {})})
    assert not err and a not in x["affectations"] and not lib


def test_depart_huit_antennes_quatorze_equipes_499_sites(e, data):
    assert len(e["antennes"]) == 8 and len(e["equipes"]) == 14 and len(e["personnel"]) == 63 and not e["affectations"]
    s = O.synthese_antennes(e, data.sites)
    assert s["Sites"].sum() == 499 and round(s["Puissance (kWc)"].sum(), 1) == 32821.6 and s["Équipes"].sum() == 14 and (s["Équipes"] >= 1).all()
    assert O.NON_RATTACHE not in set(s["Antenne"])
    assert O.separer_nom("YANGAI Bekolo Emmanuel") == ("YANGAI", "Bekolo Emmanuel")
    assert e["personnel"][_id(e, "TAGNE")]["profil"] == O.CHEF  # un chef d'antenne ne compte pas comme ingénieur d'équipe
    assert O.depuis_table(O.vers_table(e)) == e


def test_un_agent_un_seul_poste(e):
    q1, q2 = list(e["equipes"])[:2]
    a, b, t, chef = _id(e, "DJAWOE"), _id(e, "ABBA Ilyassa"), _id(e, "WABILA"), _id(e, "NGUONAM")
    n, err = O.affecter(e, [{"equipe": q1, "poste": "Ingénieur", "pid": a}, {"equipe": q2, "poste": "Ingénieur", "pid": a}])
    assert err and n is e
    for pid in (t, chef):  # mauvais profil, chef d'antenne compris
        assert O.affecter(e, [{"equipe": q1, "poste": "Ingénieur", "pid": pid}])[1]
    assert O.affecter(e, [{"antenne": _ant(e, "NORD"), "pid": a}])[1]
    n, err = O.affecter(e, [{"equipe": q1, "poste": "Ingénieur", "pid": a}, {"equipe": q2, "poste": "Ingénieur", "pid": b}])
    assert not err
    n, err = O.affecter(n, [{"equipe": q2, "poste": "Ingénieur", "pid": a}])  # déplacement : l'ancien poste se libère, l'occupant aussi
    assert not err and O.titulaire(n, q2, "Ingénieur") == a and not O.titulaire(n, q1, "Ingénieur") and b not in n["affectations"]
    assert a not in O.candidats(n, "Ingénieur") and a in O.candidats(n, "Ingénieur", deja_affectes=True)
    n2, _, _ = O.enregistrer_agent(n, {"nom": "DJAWOE", "prenom": "Samuel", "profil": "Chef de service"}, a)
    assert a not in n2["affectations"]  # changement de profil : le poste est libéré
    n3, _, _ = O.enregistrer_agent(n, {"nom": "DJAWOE", "prenom": "Samuel", "profil": "Ingénieur", "statut": "Inactif"}, a)
    assert a not in n3["affectations"] and a not in O.candidats(n3, "Ingénieur", deja_affectes=True)


def test_proposition_sans_doublon_et_sans_toucher_aux_postes_pourvus(e):
    q = next(iter(e["equipes"]))
    pid = _id(e, "SIJOCK")
    d, _ = O.affecter(e, [{"equipe": q, "poste": "Ingénieur", "pid": pid}])
    n, lignes = O.proposer_affectations(d)
    assert O.titulaire(n, q, "Ingénieur") == pid and lignes["Agent"].is_unique
    postes = [(a.get("equipe"), a.get("poste"), a.get("antenne")) for a in n["affectations"].values()]
    assert len(postes) == len(set(postes))
    assert all(n["personnel"][i]["profil"] == O.POSTES[a["poste"]] for i, a in n["affectations"].items())
    b = O.besoins_terrain(n).set_index("Profil")
    assert b.loc["Ingénieur", ["Postes requis", "Agents actifs", "À recruter"]].tolist() == [14, 8, 6]
    assert b.at["Technicien", "Postes vacants"] == 0 and b.at["Technicien", "Postes requis"] == 28


def test_zones_exclusives_le_niveau_fin_l_emporte(e, data):
    s = data.sites
    so, no = _ant(e, "SUD-OUEST"), _ant(e, "NORD-OUEST")
    z = {_ant(e, a): list(c) for a, c in ZONES.items()}
    avant = O.rattacher(s, e["zones"]).value_counts()
    n, err = O.definir_repartition(e, {**z, no: ["nordouest", "ouest", "littoral|moungo"]})
    apres = O.rattacher(s, n["zones"]).value_counts()
    assert not err and apres[no] == avant[no] + 8 and apres[so] == avant[so] - 8 and apres.sum() == 499
    assert e["meta"]["zones_validees"] and not n["meta"]["zones_validees"]  # un brouillon n'est pas une confirmation
    assert O.definir_repartition(e, {**z, no: ["nordouest", "littoral"]})[1]  # littoral dans deux antennes : refusé
    # deux écritures d'un même département ne font qu'un territoire ; Sa'a et Soa restent distincts
    t = O.territoires(s)
    assert (t["niveau"] == "Département").sum() == 55 and t.set_index("cle").at["nord|benoue", "sites"] == 12
    assert {"centre|lekie|saa", "centre|mefouetafamba|soa"} <= set(t["cle"])


def test_un_territoire_pris_retire_ses_subdivisions(e, data):
    s, a = data.sites, _ant(e, "NORD")
    total = O.sites_libres(s, {})
    assert total["littoral"] == 42 and total["littoral|moungo"] == 8
    x = O.sites_libres(s, {"littoral": a})
    assert not any(c.startswith("littoral") for c in x) and x["ouest"] == 39 and not any(c.startswith("littoral") for c in x if "|" in c)
    x = O.sites_libres(s, {"littoral|moungo": a})
    assert x["littoral"] == 34 and not any(c.startswith("littoral|moungo") for c in x) and "littoral|nkam" in x
    tous = {c: a for c in total if c.startswith("littoral|") and c.count("|") == 1}
    assert "littoral" not in O.sites_libres(s, tous)  # tous ses départements pris : la région n'est plus proposée


def test_creation_homonymes_et_suppression_d_antenne(e, data):
    assert O.enregistrer_agent(e, {"nom": "Djawoé", "prenom": "SAMUEL", "profil": "Ingénieur"})[2]
    assert O.homonymes(e, "MATEKE", "Christian Blondel EPONGO")[0] or O.homonymes(e, "MATEKE", "Christian Blondel EPONGO")[1]
    n, pid, err = O.enregistrer_agent(e, {"nom": "ESSAI", "prenom": "Un", "profil": "Ingénieur", "matricule": "M1"})
    assert not err and pid == "P-064" and O.enregistrer_agent(n, {"nom": "AUTRE", "prenom": "Deux", "profil": "Ingénieur", "matricule": "M1"})[2]
    assert O.enregistrer_antenne(e, "nord", "Antenne")[2]
    n, _ = O.affecter(e, [{"antenne": _ant(e, "EST"), "pid": _id(e, "NGUONAM")}])
    n = O.supprimer_antenne(n, _ant(e, "EST"))
    assert not n["affectations"] and (O.rattacher(data.sites, n["zones"]) == "").sum() == 49 and len(n["equipes"]) == 14
    assert any("sans antenne" in x for x in O.points_attention(n, data.sites))


def test_repartition_des_equipes_garde_les_membres(e):
    d, _ = O.proposer_affectations(e)
    nombres = {i: sum(q["antenne"] == i for q in d["equipes"].values()) for i in d["antennes"]}
    nombres[_ant(d, "DIRECTION GÉNÉRALE")] -= 1
    nombres[_ant(d, "EST")] += 1
    n = O.placer_equipes(d, nombres)
    assert {i: sum(q["antenne"] == i for q in n["equipes"].values()) for i in n["antennes"]} == nombres
    assert n["affectations"] == d["affectations"] and sum(n["equipes"][i] != d["equipes"][i] for i in n["equipes"]) == 1


@pytest.fixture
def page(monkeypatch, tmp_path):
    monkeypatch.chdir(RACINE)
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'org.sqlite'}")
    return lambda: AppTest.from_file(str(next((RACINE / "vues").glob("3_*.py"))), default_timeout=240).run()


def _clic(at, mot):
    next(b for b in list(at.button) if mot in b.label).click()
    at.run()
    assert not at.exception, at.exception[0].stack_trace[-5:]


def _etat(at):
    return O.depuis_table(at.session_state[O.REGISTRE])


def test_parcours_de_la_page(page, monkeypatch):
    at = page()
    assert not at.exception, at.exception[0].stack_trace[-5:]
    # 1. création : refus sans profil, puis enregistrement
    v = lambda: at.session_state["_org_v"]  # noqa: E731
    at.text_input(key="org_n_nom_0").set_value("NOUVEAU")
    at.text_input(key="org_n_pre_0").set_value("Agent")
    _clic(at, "Créer l'agent")
    assert at.error and len(_etat(at)["personnel"]) == 63
    at.selectbox(key="org_n_pro_0").set_value("Ingénieur")
    _clic(at, "Créer l'agent")
    e = _etat(at)
    pid = next(i for i, p in e["personnel"].items() if p["nom"] == "NOUVEAU")
    assert v() == 1 and "NOUVEAU Agent" in at.success[0].value
    # 2. aucune zone d'office ; l'utilisateur compose puis confirme
    assert not e["zones"] and not e["meta"]["zones_validees"]
    ids = {a["nom"]: i for i, a in e["antennes"].items()}
    bouton = lambda mot: next(b for b in at.button if mot in b.label)  # noqa: E731
    assert bouton("Confirmer la répartition").disabled
    for nom, zones in ZONES.items():
        if nom != "SUD":
            at.multiselect(key=f"org_z_{ids[nom]}_Région_{v()}").set_value(zones)
    at.run()
    assert "nord" not in " ".join(at.multiselect(key=f"org_z_{ids['SUD']}_Région_{v()}").options).lower().split(" · ")[0]
    for i in ids.values():  # régions prises : leurs départements et arrondissements ne figurent plus nulle part, seul le Sud reste
        for niv in ("Département", "Arrondissement"):
            opts = at.multiselect(key=f"org_z_{i}_{niv}_{v()}").options
            assert opts and all("Sud" in o and "Sud-Ouest" not in o for o in opts)
    assert bouton("Confirmer la répartition").disabled  # le Sud n'a pas d'antenne
    _clic(at, "Enregistrer le brouillon")
    assert len(_etat(at)["zones"]) == 9 and not _etat(at)["meta"]["zones_validees"]
    at.multiselect(key=f"org_z_{ids['SUD']}_Région_{v()}").set_value(["sud"]).run()
    _clic(at, "Confirmer la répartition souhaitée")
    e = _etat(at)
    assert e["meta"]["zones_validees"] and len(e["zones"]) == 10
    # 3. équipes, puis affectation à la première équipe de l'antenne NORD
    _clic(at, "Calculer selon le nombre de sites")
    e = _etat(at)
    q = next(i for i, x in e["equipes"].items() if x["antenne"] == ids["NORD"])
    at.selectbox(key=f"org_f_{q}_Ingénieur_{v()}").set_value(pid).run()
    _clic(at, "Enregistrer les affectations")
    assert _etat(at)["affectations"][pid] == {"equipe": q, "poste": "Ingénieur"}
    _clic(at, "Appliquer toute la proposition")
    e = _etat(at)
    assert e["affectations"][pid]["equipe"] == q and len(e["affectations"]) == 50
    # 4. profil modifié dans la liste, puis nouvelle antenne
    cle = f"org_l_ed_{v()}__"
    ligne = int(O.table_personnel(e).index[O.table_personnel(e)["N°"] == pid][0])
    at.session_state[cle] = {"edited_rows": {ligne: {"Profil": O.CHEF}}, "added_rows": [], "deleted_rows": []}
    _clic(at, "Enregistrer les modifications")
    e = _etat(at)
    assert e["personnel"][pid]["profil"] == O.CHEF and pid not in e["affectations"] and "Poste libéré" in at.success[0].value
    # fiche individuelle : profil, fonction et affectation ensemble, en prenant le poste d'un autre
    libre = O.libelle_poste(e, {"equipe": q, "poste": "Ingénieur"})
    at.selectbox(key=f"org_i_qui_{v()}").set_value(pid).run()
    at.selectbox(key=f"org_i_pro_{pid}_{v()}").set_value("Ingénieur").run()
    at.text_input(key=f"org_i_fon_{pid}_{v()}").set_value("Chef d'équipe").run()
    at.selectbox(key=f"org_i_aff_{pid}_Ingénieur_{v()}").set_value(libre).run()
    _clic(at, "Enregistrer cet agent")
    e = _etat(at)
    assert e["affectations"][pid] == {"equipe": q, "poste": "Ingénieur"} and e["personnel"][pid]["fonction"] == "Chef d'équipe"
    # tableau : l'affectation se change aussi, « Non affecté » libère le poste
    t = O.table_personnel(e)
    at.session_state[f"org_l_ed_{v()}__"] = {"edited_rows": {int(t.index[t["N°"] == pid][0]): {"Affectation": "Non affecté"}}, "added_rows": [], "deleted_rows": []}
    _clic(at, "Enregistrer les modifications")
    assert pid not in _etat(at)["affectations"]
    at.text_input(key=f"org_a_nom_+_{v()}").set_value("Littoral")
    _clic(at, "Créer l'antenne")
    e = _etat(at)
    assert "LITTORAL" in {a["nom"] for a in e["antennes"].values()} and len(e["zones"]) == 10
    # 5. tout est relu par une autre session
    at2 = page()
    assert not at2.exception and _etat(at2) == e


def test_dossier_excel(page, monkeypatch):
    recus = {}
    monkeypatch.setattr("streamlit.download_button", lambda label, d, *a, **kw: recus.__setitem__(kw.get("key"), d))
    at = page()
    assert not at.exception
    wb = openpyxl.load_workbook(io.BytesIO(recus["org_dossier"]()))
    assert wb.sheetnames == ["Antennes", "Équipes et postes", "Postes à pourvoir", "Besoins", "Personnel", "Coordination et support", "Sites par antenne"]
    assert wb["Équipes et postes"].max_row == wb["Postes à pourvoir"].max_row and wb["Sites par antenne"].max_row > 499


def test_consultation_seule(page, monkeypatch):
    monkeypatch.setattr("utils.auth.role", lambda: "lecteur")
    at = page()
    assert not at.exception and next(b for b in at.button if "Créer l'agent" in b.label).disabled


# ----------------------------------------------------------------------------- affecter une antenne
def test_affecter_avec_changement_de_profil(e):
    pid = _id(e, "DJAWOE")
    choix = [{"antenne": _ant(e, "SUD"), "pid": pid}]
    assert O.affecter(e, choix)[1], "refusé sans accord"
    n, err = O.affecter(e, choix, True)
    assert not err and n["personnel"][pid]["profil"] == O.CHEF and e["personnel"][pid]["profil"] == "Ingénieur"


def test_proposition_limitee_a_une_antenne(e):
    a = _ant(e, "NORD")
    _, l = O.proposer_affectations(e, a)
    assert len(l) and set(l["Antenne"]) == {"NORD"}


def test_onglet_affecter_une_antenne(page):
    at = page()
    v = lambda: at.session_state["_org_v"]  # noqa: E731
    e = _etat(at) if O.REGISTRE in at.session_state else None
    a = next(o for o in [_ant(e, "NORD")])
    at.selectbox(key="org_f_ant").set_value(a).run()
    assert any("pas encore d'équipe" in i.value for i in at.info)
    at.number_input(key=f"org_une_n_{a}_{v()}").set_value(2)
    _clic(at, "Enregistrer le nombre")
    e = _etat(at)
    eq = [i for i, q in e["equipes"].items() if q["antenne"] == a]
    assert len(eq) == 2 and at.selectbox(key="org_f_ant").value == a, "l'antenne choisie reste affichée"
    k = lambda i, p: f"org_f_{i}_{p}_{v()}"  # noqa: E731
    # un agent choisi disparaît des autres listes
    tech = at.selectbox(key=k(eq[0], "Technicien 1")).options[1]
    at.selectbox(key=k(eq[0], "Technicien 1")).select_index(1).run()
    for i, p in ((eq[0], "Technicien 2"), (eq[1], "Technicien 1"), (eq[1], "Technicien 2")):
        assert tech not in at.selectbox(key=k(i, p)).options
    assert not _etat(at)["affectations"], "rien n'est enregistré avant le bouton"
    # compléter : les postes vacants se remplissent, le choix fait à la main est gardé
    choisi = at.selectbox(key=k(eq[0], "Technicien 1")).value
    _clic(at, "Compléter avec les agents libres")
    assert at.selectbox(key=k(eq[0], "Technicien 1")).value == choisi
    assert all(at.selectbox(key=k(i, p)).value for i in eq for p in O.POSTES) and not at.selectbox(key=k(a, O.CHEF)).value
    # chef d'un autre profil, après accord explicite
    assert len(at.selectbox(key=k(a, O.CHEF)).options) == 3
    at.toggle(key="org_f_autre").set_value(True).run()
    chef = next(i for i, p in _etat(at)["personnel"].items() if p["profil"] == "Cadre" and p["statut"] == "Actif")
    at.selectbox(key=k(a, O.CHEF)).set_value(chef).run()
    _clic(at, "Enregistrer les affectations")
    n = _etat(at)
    assert len(n["affectations"]) == 9 and n["affectations"][chef] == {"antenne": a} and n["personnel"][chef]["profil"] == O.CHEF
    # déplacer un agent vers une autre antenne libère son ancien poste ; annuler remet l'état enregistré
    b = _ant(n, "SUD")
    at.toggle(key="org_f_autre").set_value(False).run()
    at.selectbox(key="org_f_ant").set_value(b).run()
    assert chef not in [x for x in at.selectbox(key=k(b, O.CHEF)).options]
    at.toggle(key="org_f_depl").set_value(True).run()
    at.selectbox(key=k(b, O.CHEF)).set_value(chef).run()
    _clic(at, "Annuler les choix")
    assert not at.selectbox(key=k(b, O.CHEF)).value
    at.selectbox(key=k(b, O.CHEF)).set_value(chef).run()
    _clic(at, "Enregistrer les affectations")
    assert _etat(at)["affectations"][chef] == {"antenne": b} and not O.titulaire(_etat(at), antenne=a)
