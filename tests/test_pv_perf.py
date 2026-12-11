"""Tests du module « Analyse de performance des centrales » (exports SmartLogger HistoryData).

Les données sont SYNTHÉTIQUES (aucun export réel dans le dépôt public) mais respectent le format et la physique d'un
site isolé Huawei : PV → bus AC ← PCS ↔ batterie, avec arrêt du PV quand la batterie est pleine.
Lancer : pytest -q tests/test_pv_perf.py
"""
import io
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from utils import pv_perf as P  # noqa: E402

PERTE_FIXE = 0.4      # kW consommés en permanence par le stockage (côté DC)
ETA_CH = 0.94         # rendement du PCS à la charge
CAPA = 60.0           # kWh utiles de la batterie synthétique


def _profil(jours: int = 60, debut: str = "2026-01-01", trou=("2026-01-20 00:00", "2026-01-21 12:00")) -> pd.DataFrame:
    idx = pd.date_range(debut, periods=jours * 24, freq="h")
    soleil = P.ciel_clair_kwh_par_kwc(idx, 2.9, 11.15, 1.0) * 54 * 0.8 * 0.6
    conso = 1.0 + 1.5 * ((idx.hour >= 18) & (idx.hour <= 22)) + 0.01 * np.arange(len(idx)) / 24
    soc, rows = 20.0, []
    for t, pv_pot, c in zip(idx, soleil, conso):
        surplus = pv_pot - c
        if surplus > 0 and soc < CAPA - 1:
            ch_ac = min(surplus, (CAPA - soc) / ETA_CH, 20.0)
            pv, pin, pout = c + ch_ac, ch_ac, 0.0
            ess_ch, ess_dis = ch_ac * ETA_CH, PERTE_FIXE
        else:  # batterie pleine ou nuit : le PV s'arrête, la batterie alimente
            pv, pin, pout = 0.0, 0.0, c
            ess_ch, ess_dis = 0.0, c + PERTE_FIXE
        soc = min(CAPA, max(0.0, soc + ess_ch - ess_dis))
        rows.append((t, round(pv, 2), round(pin, 2), round(pout, 2), round(ess_ch, 2), round(ess_dis, 2)))
    H = pd.DataFrame(rows, columns=["t", "pv", "pcs_in", "pcs_out", "ess_ch", "ess_dis"]).set_index("t")
    if trou:
        H = H[(H.index < trou[0]) | (H.index >= trou[1])]
    return H


def _csv_long(H: pd.DataFrame, gran: str) -> str:
    sig = [("Inverter(COM1-1)", "Rendement Énergie", "pv"), ("Inverter(COM1-1)", "Alimentation fournie par le réseau", None),
           ("PCS(Net.8.129)", "Rendement Énergie", "pcs_out"), ("PCS(Net.8.129)", "Alimentation fournie par le réseau", "pcs_in"),
           ("ESS(Net.8.128)/CMU", "Énergie chargée", "ess_ch"), ("ESS(Net.8.128)/CMU", "Énergie déchargée", "ess_dis"),
           ("ESS(Net.8.128)/ESU-1", "Énergie chargée", "ess_ch"), ("ESS(Net.8.128)/ESU-1", "Énergie déchargée", "ess_dis")]
    X = H if gran == "1 H" else H.resample({"1 Jour": "D", "1 Mois": "MS"}[gran]).sum()
    X = X.assign(sl_yield=X["pv"] + X["pcs_out"], sl_grid=X["pcs_in"])
    sig += [("SmartLogger", "Rendement Énergie", "sl_yield"), ("SmartLogger", "Alimentation fournie par le réseau", "sl_grid")]
    lignes, n = ["﻿N°,Appareil,Période statistique,Heure début statistique,Nom du signal,Valeur,Unité,"], 0
    for t, r in X.iterrows():
        for app, nom, col in sig:
            n += 1
            v = 0.0 if col is None else r[col]
            lignes.append(f"{n}, {app}, {gran}, {t:%Y-%m-%d %H:%M:%S}, {nom}, {v:.2f}, kWh")
        if gran == "1 H" and t.hour == 3:  # doublon « Aucune donnée » comme le vrai SmartLogger
            n += 1
            lignes.append(f"{n}, SmartLogger, 1 H, {t:%Y-%m-%d %H:%M:%S}, Rendement Énergie, Aucune donnée, kWh")
    return "\n".join(lignes)


def _alarmes() -> str:
    l = ["﻿N°,Gravité,Appareil,Nom d'alarme,ID alarme,Date déb. alarme,Heure de fin,ID motif,Armoire,"]
    for i, d in enumerate(pd.date_range("2026-01-02", periods=30, freq="D")):
        l.append(f"{i + 1}, Majeur, ESS(Net.8.128)/CMU, Défaillance de l'évacuation d'air, 3849, {d:%Y-%m-%d} 02:10:20, {d:%Y-%m-%d} 02:11:20, 1, --")
    l.append("99, Majeur, Inverter(COM1-1), Coupure de courant du réseau, 2032, 2026-01-15 15:15:21, , 1, --")
    return "\n".join(l)


@pytest.fixture(scope="module")
def archive() -> bytes:
    H = _profil()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("perfmg_hour.csv", _csv_long(H, "1 H"))
        z.writestr("perfmg_day.csv", _csv_long(H, "1 Jour"))
        z.writestr("perfmg_month.csv", _csv_long(H, "1 Mois"))
        z.writestr("alarmg_major.csv", _alarmes())
        z.writestr("alarmg_warning.csv", "﻿N°,Gravité,Appareil,Nom d'alarme,ID alarme,Date déb. alarme,Heure de fin,ID motif,Armoire,")
        z.writestr("grid_adjust_run_log.csv", "﻿N°,Heure,Type de planification,Mode de planification,Source déclenchement,Contenu,\n"
                   + "\n".join(f"{i}, 2026-01-10 0{i}:00:00, , ,  , System Reboot" for i in range(1, 5)))
        z.writestr("usrmg_user_log.csv", "﻿N°,Nom d'utilisateur,Heure fonct.,Source opération,Paramètres,\n"
                   '1,"\tinstaller", 2026-01-10 09:00:00, WEB,"\tInverter(COM1-1):Power off"\n'
                   '2,"\tinstaller", 2026-01-10 09:05:00, WEB,"\tLogin IP: 192.0.2.1"')
        bb = io.BytesIO()
        with zipfile.ZipFile(bb, "w") as z2:
            z2.writestr("Xdr_6T0000000001_20260110020855", b"\x00\x01")
        z.writestr("BlackBox_TEST_20260301000000.zip", bb.getvalue())
    return buf.getvalue()


@pytest.fixture(scope="module")
def exp(archive):
    return P.charger_archive(archive, "test.zip")


SITE = P.Site(nom="Test", pc_kwc=54, pac_kw=50, lat=2.9, lon=11.15, batterie_kwh=CAPA)


def test_lecture(exp):
    assert {"pv", "pcs_in", "pcs_out", "ess_ch", "ess_dis", "sl_yield", "sl_grid", "conso"} <= set(exp.H.columns)
    assert exp.stats_lecture["heure"]["doublons"] > 0 and exp.stats_lecture["heure"]["doublons_divergents"] == 0
    assert len(exp.alarmes) == 31 and int(exp.alarmes["en_cours"].sum()) == 1
    assert exp.journal["categorie"].tolist() == ["Mise hors tension", "Connexion / session"]
    assert exp.boite_noire["numero_serie"].iloc[0] == "6T0000000001"
    # l'ESU (mêmes énergies que la CMU) n'est pas ajouté : pas de double compte
    assert exp.H["ess_ch"].sum() == pytest.approx(_profil()["ess_ch"].sum(), abs=0.05)


def test_grille_et_trous(exp):
    q = P.qualite(exp.H)
    assert q["heures_attendues"] == 60 * 24
    assert q["heures_presentes"] == 60 * 24 - 36
    assert q["trous"].iloc[0]["duree_h"] == 36


def test_bilans_physiques(exp):
    cb = P.controles_bilan(exp.H).set_index("contrôle")
    assert cb.loc["SmartLogger Rendement = PV + sortie PCS", "verdict"] == "conforme"
    assert cb.loc["SmartLogger « réseau » = entrée PCS", "verdict"] == "conforme"
    assert cb.loc["Consommation calculée ≥ 0", "verdict"] == "conforme"
    ca = P.coherence_agregats(exp)
    assert (ca["taux"] == 1).all()


def test_moyennes_sur_jours_complets(exp):
    k = P.indicateurs(exp.H, SITE)
    D = P.journalier(exp.H)
    assert k["jours_complets"] == int(D["complet"].sum()) == 58     # 2 jours amputés par le trou de 36 h
    assert k["pv_jour"] == pytest.approx(D.loc[D["complet"], "pv"].mean())
    # une fenêtre de 24 h à cheval sur deux dates n'est jamais divisée par 2
    H24 = exp.H.loc["2026-01-05 12:00":"2026-01-06 11:00"]
    assert P.indicateurs(H24, SITE)["pv_total"] == pytest.approx(H24["pv"].sum())
    assert k["productible"] == pytest.approx(k["pv_jour"] / 54)


def test_consommation_reconstituee(exp):
    H = exp.H.dropna(subset=["pv"])
    ref = _profil().loc[H.index]
    attendu = ref["pv"] + ref["pcs_out"] - ref["pcs_in"]
    assert np.allclose(H["conso"], attendu.clip(lower=0), atol=0.02)


def test_pertes_fixes_retrouvees(exp):
    fx = P.ajuster_pertes_fixes(exp.H)
    assert fx["perte_fixe_kw"] == pytest.approx(PERTE_FIXE, abs=0.03)
    assert fx["r2"] > 0.95


def test_bridage_detecte(exp):
    X = P.classer_heures(exp.H, SITE)
    arrets = X[X["classe"] == "arret_jour"]
    assert len(arrets) > 50
    assert ((arrets.index.hour >= 10) & (arrets.index.hour <= 16)).mean() > 0.8
    assert X["non_valorise"].sum() > 0
    assert X["non_valorise_bas"].sum() <= X["non_valorise"].sum() <= X["non_valorise_max"].sum() + 1e-6


def test_ciel_clair_physique():
    idx = pd.date_range("2026-03-21", periods=24, freq="h")
    cs = P.ciel_clair_kwh_par_kwc(idx, 4.0, 11.5, 1.0)
    assert cs[(idx.hour < 5) | (idx.hour > 19)].max() == 0
    assert 5.5 < cs.sum() < 8.5                          # ciel clair équatorial : ~6,5–7,5 kWh/m²/j
    assert 11 <= cs.idxmax().hour <= 12


def test_alarmes_recurrentes(exp):
    A = P.analyse_alarmes(exp.alarmes)
    r = A["recurrence"].set_index("nom")
    assert bool(r.loc["Défaillance de l'évacuation d'air", "recurrent"])
    assert r.loc["Défaillance de l'évacuation d'air", "heure_modale"].startswith("02")


def test_ruptures_et_anomalies():
    s = pd.Series(np.r_[np.full(40, 20.0), np.full(40, 35.0)] + np.random.default_rng(0).normal(0, 1, 80),
                  index=pd.date_range("2026-01-01", periods=80, freq="D"))
    r = P.ruptures(s)
    assert len(r) >= 1 and abs((r[0] - pd.Timestamp("2026-02-10")).days) <= 2
    s2 = s.copy(); s2.iloc[60] = 2
    an = P.anomalies_journalieres(s2)
    assert pd.Timestamp("2026-03-02") in an.index


def test_diagnostic(exp):
    c = P.diagnostic(exp, exp.H, SITE)
    titres = {x["titre"] for x in c}
    assert "Onduleur PV à l'arrêt en plein jour" in titres
    assert "Alarmes répétitives à heure fixe" in titres
    assert "Consommation propre du stockage élevée" in titres
    assert "« Alimentation fournie par le réseau » = charge de la batterie" in titres
    assert "Redémarrages en série du SmartLogger" in titres
    import re
    assert not any(re.search(r"\d\.\d", (x["constat"] + x["preuves"]).replace("Net.8.128", "")) for x in c)  # virgule décimale


def test_exports(exp):
    c = P.diagnostic(exp, exp.H, SITE)
    x = P.classeur_excel(exp, exp.H, SITE, c)
    assert x[:2] == b"PK" and len(x) > 10000
    w = P.rapport_word(exp, exp.H, SITE, c)
    assert w[:2] == b"PK" and len(w) > 10000


def test_archive_invalide():
    with pytest.raises(ValueError):
        P.charger_archive(b"pas un zip", "x.zip")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("readme.txt", "rien")
    with pytest.raises(ValueError):
        P.charger_archive(buf.getvalue(), "vide.zip")


@pytest.mark.parametrize("page", sorted(p.name for p in (RACINE / "vues").glob("[45][0-9]_pv_*.py")))
def test_pages_avec_export(page, archive, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    at = AppTest.from_file(str(RACINE / "vues" / page), default_timeout=180)
    at.session_state["pvp_lib"] = {"Test — test.zip": archive}
    at.session_state["pvp_sites"] = pd.DataFrame([{"fichier": "Test — test.zip", "site": "Test", "pc_kwc": 54, "region": "Sud",
                                                   "menages": 100, "batterie_kwh": 73, "date_mes": "2026-01-01"}]).astype(str)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]


SITE_COMPLET = P.Site(nom="Test", pc_kwc=54, lat=2.9, lon=11.15, batterie_kwh=CAPA / 0.82, soc_min=0.10, soc_max=0.92,
                      menages=100, region="Sud", departement="Dja-et-Lobo", arrondissement="Test", phase="Phase 3",
                      tranche="T1", date_mes="2026-01-01", tarif_fcfa=100)


def test_consignes_batterie():
    j = P.lire_journal_utilisateurs(pd.DataFrame({
        "Nom d'utilisateur": ["installer"] * 3, "Heure fonct.": ["2025-12-10 14:54:57"] * 3, "Source opération": ["WEB"] * 3,
        "Paramètres": ["2 SOC->10 ChargePercent->70", "1 SOC->92 ChargePercent->0", "SmartLogger32767-End-of-charge SOC (off-grid): 92"]}))
    c = P.consignes_batterie(j)
    assert c["fin_de_charge"] == 0.92 and c["seuil_bas_probable"] == 0.10


def test_mise_en_service(exp):
    ms = P.mise_en_service(exp)
    assert ms["premiere_production"] == pd.Timestamp("2026-01-01")


def test_simulation_nuit_exacte():
    prof = pd.Series(2.0, index=range(24))
    r = P.simuler_nuit(prof, energie_depart=10.0, perte_fixe=0.5, rendement=1.0, heure_depart=17, heure_reprise=7)
    assert r["autonomie_h"] == pytest.approx(4.0)          # 10 kWh / 2,5 kWh par heure
    assert r["heure_extinction"] == "21:00" and not r["tient_la_nuit"]
    r2 = P.simuler_nuit(prof, 100.0, 0.5, 1.0, 17, 7)
    assert r2["tient_la_nuit"] and r2["marge_au_matin_kwh"] == pytest.approx(100 - 14 * 2.5)
    assert r2["heure_extinction"] == "09:00" and r2["jour_extinction"] == 2   # 40 h après 17 h : surlendemain 9 h


def test_autonomie_et_accueil(exp):
    au = P.autonomie(exp.H, SITE_COMPLET)
    assert au["capacite_utile_kwh"] == pytest.approx(CAPA, rel=1e-6)
    assert au["perte_fixe_kw"] == pytest.approx(PERTE_FIXE, abs=0.03)
    assert au["jours_batterie_pleine"] > 0 and 0 < au["soc_depart"] <= 1.0
    plus = P.autonomie(exp.H, SITE_COMPLET, menages_en_plus=100)
    assert plus["besoin_nuit_dc_kwh"] > au["besoin_nuit_dc_kwh"]
    ca = P.capacite_accueil(exp.H, SITE_COMPLET)
    assert ca["contrainte"] in ca["limites"]


def test_raccordements_detecte_la_croissance():
    H = _profil(jours=120, trou=None)
    # saut de consommation au 60e jour (nouveaux branchements)
    saut = H.index >= "2026-03-01"
    H.loc[saut, "pcs_out"] = H.loc[saut, "pcs_out"] * 1.6
    H = P.ajouter_derives(H)
    rc = P.raccordements(H, SITE_COMPLET)
    hausses = rc[rc["variation_pct"] > 0.08]
    assert any(abs((d - pd.Timestamp("2026-03-01")).days) <= 3 for d in hausses["debut"])
    assert rc["menages_estimes"].iloc[-1] == SITE_COMPLET.menages


def test_economie(exp):
    ec = P.economie(exp.H, SITE_COMPLET)
    assert ec["recettes_theoriques_fcfa"] == pytest.approx(ec["energie_servie_kwh"] * 100)
    assert ec["co2_evite_t"] > 0


def test_autonomie_depend_des_abonnes(exp):
    a1 = P.autonomie(exp.H, SITE_COMPLET, soc_depart=1.0)
    a2 = P.autonomie(exp.H, SITE_COMPLET, soc_depart=1.0, abonnes=200)
    assert a1["abonnes"] == 100 and a2["abonnes"] == 200
    assert a2["profil"].sum() == pytest.approx(2 * a1["profil"].sum())
    assert a2["conso_par_abonne_j"] == pytest.approx(a1["conso_par_abonne_j"])
    assert a2["autonomie_h"] < a1["autonomie_h"]
    assert a2["perte_fixe_kw"] == a1["perte_fixe_kw"]          # la consommation propre ne dépend pas des abonnés
    A = P.autonomie_selon_abonnes(exp.H, SITE_COMPLET, [50, 100, 200, 400])
    assert A["autonomie_h"].is_monotonic_decreasing


def test_bibliotheque_enregistrer_consulter_ecraser(archive, monkeypatch, tmp_path):
    """Enregistrement d'une centrale, d'une seconde, puis écrasement de la première : la fiche est conservée, l'archive
    remplacée, et tout est relu depuis la base dans une nouvelle session."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)

    def scenario():
        import io as _io
        import zipfile as _zf
        import streamlit as st
        from utils import pv_perf_ui as U
        etape = st.session_state.get("etape", 0)
        z = st.session_state["zip"]
        if etape == 0:
            for k in U.liste_centrales():
                U.supprimer_centrale(k)
            U.enregistrer_centrale("Centrale A", z, {"site": "Centrale A", "region": "Sud", "menages": 50, "tranche": "T1"}, "a.zip")
            U.enregistrer_centrale("Centrale B", z, {"site": "Centrale B", "region": "Est"}, "b.zip")
            st.session_state["r0"] = U.liste_centrales()
            st.session_state["exist"] = U.centrale_existante("centrale-a")
            # nouvel export (même contenu + un fichier en plus) qui écrase A
            buf = _io.BytesIO()
            with _zf.ZipFile(_io.BytesIO(z)) as src, _zf.ZipFile(buf, "w") as dst:
                for i in src.infolist():
                    dst.writestr(i, src.read(i))
                dst.writestr("note.txt", "v2")
            st.session_state["z2"] = buf.getvalue()
            U.enregistrer_centrale("Centrale A", buf.getvalue(), {}, "a_v2.zip")
        else:
            st.session_state["fiche_A"] = U.fiche_courante("Centrale A")
            st.session_state["contenu_A"] = U.contenu_archive("Centrale A")
            st.session_state["r1"] = U.liste_centrales()

    at = AppTest.from_function(scenario, default_timeout=120)
    at.session_state["zip"] = archive
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["r0"] == ["Centrale A", "Centrale B"]
    assert at.session_state["exist"] == "Centrale A"
    z2 = at.session_state["z2"]
    # nouvelle session : tout vient de la base
    at2 = AppTest.from_function(scenario, default_timeout=120)
    at2.session_state["zip"] = archive
    at2.session_state["etape"] = 1
    at2.run()
    assert not at2.exception, [e.value for e in at2.exception]
    f = at2.session_state["fiche_A"]
    assert at2.session_state["r1"] == ["Centrale A", "Centrale B"]
    assert at2.session_state["contenu_A"] == z2                      # archive écrasée
    assert f["nom_fichier"] == "a_v2.zip" and f["tranche"] == "T1" and f["menages"] == "50"   # fiche conservée
    assert f["remplacements"] == "1" and f["res_debut"] == "2026-01-01"


def test_migration_ancien_registre(archive, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)

    def scenario():
        import pandas as _pd
        import streamlit as st
        from utils import pv_perf_ui as U
        from utils.storage import charger_fichiers, enregistrer, enregistrer_fichiers
        if st.session_state.get("etape", 0) == 0:
            enregistrer_fichiers("pv_perf_archives", [{"fichier": "Ancienne — x.zip", "contenu": st.session_state["zip"]}])
            enregistrer("pv_perf_sites", _pd.DataFrame([{"fichier": "Ancienne — x.zip", "site": "Ancienne", "region": "Sud"}]))
        else:
            st.session_state["avant"] = U.liste_centrales()
            st.session_state["lu"] = U.contenu_archive("Ancienne — x.zip") is not None
            U.enregistrer_centrale("Ancienne — x.zip", None, {"menages": 10})
            st.session_state["ancien_vide"] = charger_fichiers("pv_perf_archives") == []
            st.session_state["nouveau"] = len(charger_fichiers(U._registre_zip("Ancienne — x.zip"))) == 1

    at = AppTest.from_function(scenario, default_timeout=120)
    at.session_state["zip"] = archive
    at.run()
    at2 = AppTest.from_function(scenario, default_timeout=120)
    at2.session_state["zip"] = archive
    at2.session_state["etape"] = 1
    at2.run()
    assert not at2.exception, [e.value for e in at2.exception]
    assert "Ancienne — x.zip" in at2.session_state["avant"] and at2.session_state["lu"]
    assert at2.session_state["ancien_vide"] and at2.session_state["nouveau"]


# ============================================================================================ journaux 5 minutes
def _journaux_synthetiques(jours: int = 12) -> list[tuple[str, bytes]]:
    """5 archives .tar.gz au format Huawei : SOC qui monte jusqu'à 92 % puis PV arrêté, coupure chaque nuit à 02:05,
    ventilateurs à l'arrêt, une entrée MPPT inutilisée, phase 1 plus chargée. Capacité réelle : 80 kWh pour 100 %."""
    import tarfile
    idx = pd.date_range("2026-11-01", periods=jours * 288, freq="5min")
    soc, cap = 50.0, 80.0
    rows = []
    for t in idx:
        h = t.hour + t.minute / 60
        soleil = max(0.0, np.sin((h - 6) / 12 * np.pi)) if 6 <= h <= 18 else 0.0
        charge = 1.0 + (1.5 if 18 <= h <= 22 else 0)
        pv_pot = 30 * soleil
        coupe = (t.hour == 2 and t.minute == 5)
        if coupe:
            pv, pbat, charge_r = 0.0, 0.0, 0.0
        elif pv_pot > charge and soc < 92:
            pv, pbat, charge_r = pv_pot, -(pv_pot - charge), charge
        else:
            pv, pbat, charge_r = 0.0, charge + 0.4, charge
        soc = float(np.clip(soc - pbat * 5 / 60 / cap * 100, 5, 93))
        rows.append((t, soc, pv, pbat, charge_r, coupe))
    D = pd.DataFrame(rows, columns=["t", "soc", "pv", "pbat", "load", "coupe"]).set_index("t")
    e_dch = (D["pbat"].clip(lower=0) * 5 / 60).cumsum() + 1000
    e_ch = (-D["pbat"].clip(upper=0) * 5 / 60).cumsum() + 1200

    def tgz(nom, entete, lignes):
        txt = "\n".join(entete + lignes).encode("utf-8")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            ti = tarfile.TarInfo(nom); ti.size = len(txt); tf.addfile(ti, io.BytesIO(txt))
        return (nom.replace(".csv", ".tar.gz"), buf.getvalue())
    it = list(D.iloc[::-1].itertuples())
    sl = tgz("1024A6299073_x.csv", ['"#SmartLogger SN:\t1024A6299073"', "#Time,DST,PF,Ppv_in(kW),P(kW),Q(kVar),Ppv_out(kW),Pload(kW),Pbat(kW),SOC(%)"],
             [f"{r.Index:%Y-%m-%d %H:%M:%S},0,0.9,{r.pv:.3f},{r.load:.3f},1.2,{r.pv:.3f},-0.001,{r.pbat:.3f},{round(r.soc)}," for r in it])
    pcs = tgz("6T2499037754_x.csv", ['"#SmartLogger SN:\t1024A6299073"', '"#PCS SN:\t6T2499037754"',
                                     "#Time,DST,Uac1(V),Uac2(V),Uac3(V),Iac1(A),Iac2(A),Iac3(A),Status,Error,Temp(degC),cos(phi),Pac(kW),Qac(kVar),fac(Hz)"],
              [f"{r.Index:%Y-%m-%d %H:%M:%S},0,{0 if r.coupe else 400},{0 if r.coupe else 400},{0 if r.coupe else 400},"
               f"{0 if r.coupe else 6 + 2 * r.load},{0 if r.coupe else 4},{0 if r.coupe else 3},{1 if r.coupe else 515},0,40,0.8,{r.pbat:.3f},1.2,{0 if r.coupe else 50}," for r in it])
    cmu = tgz("102498596542_x.csv", ['"#SmartLogger SN:\t1024A6299073"', '"#Cmu SN:\t102498596542"',
                                     "#Time,DST,batCompTmp1(degC),batCompHumi1(%),dewPTemp(degC),soc(%),accumCharge(kWh),accumDischarge(kWh),chrgDischrgPwr(kW),ailChrgCap(kWh),ailDischrgCap(kWh),tcueFanSpeed1(RPM)"],
              [f"{r.Index:%Y-%m-%d %H:%M:%S},0,{31 + (r.Index.hour % 8) * 0.5},{58},{23},{round(r.soc)},{e_ch[r.Index]:.2f},{e_dch[r.Index]:.2f},{-r.pbat:.3f},"
               f"{(100 - r.soc) * 0.96:.3f},{r.soc * 0.96:.3f},{1200 + r.Index.minute * 10 if r.Index.hour == 3 else 0}," for r in it])
    inv = tgz("ES24A0068241_x.csv", ['"#SmartLogger SN:\t1024A6299073"', '"#INV SN:\tES24A0068241"',
                                     '#Time,DST,"\tUpv1(V)","\tUpv2(V)","\tUpv3(V)","\tUpv4(V)","\tIpv1(A)","\tIpv2(A)","\tIpv3(A)","\tIpv4(A)",Pac(kW),Pdc(kW),Temp(degC),InvEfficient(%),"\tMPPT1 Edc Total(kWh)","\tMPPT2 Edc Total(kWh)"'],
              [f"{r.Index:%Y-%m-%d %H:%M:%S},0,{(760 if r.pv > 0 else (880 if 7 <= r.Index.hour <= 17 else 0))},{(760 if r.pv > 0 else (880 if 7 <= r.Index.hour <= 17 else 0))},0,0,"
               f"{r.pv / 0.76 / 1:.2f},0,0,0,{r.pv:.3f},{r.pv / 0.975:.3f},45,97.5,{5000 + e_ch[r.Index]:.1f},0," for r in it])
    dc = tgz("DCDC__x.csv", ['"#DCDC SN:\t"', "#Time,DST,Running status,ISO IR(megohm),Battery voltage(V),Battery current(A),Bus voltage(V),Bus current(A),Internal temperature(degC)"],
             [f"{r.Index:%Y-%m-%d %H:%M:%S},0,512,4.9,{340 + 0.2 * r.soc - 0.17 * (r.pbat * 1000 / 355):.1f},{-r.pbat * 1000 / 355:.1f},715,1,45," for r in it])
    return [sl, pcs, cmu, inv, dc]


@pytest.fixture(scope="module")
def journaux():
    return _journaux_synthetiques()


def test_journaux_lecture_et_analyses(journaux):
    from utils import pv_logs as L
    J = L.charger_journaux(journaux)
    assert set(J.appareils) == {"logger", "pcs", "cmu", "onduleur", "dcdc"} and not J.avertissements
    T = L.tableau_commun(J)
    b = L.bridage_confirme(T, 90)
    assert b["arret_plein"] > 0 and b["upv_median_arret"] > b["upv_median_production"]
    cap = L.capacite_reelle(T)
    assert cap["cap_bms_kwh"] == pytest.approx(96, abs=0.5)
    assert cap["cap_bilan_kwh"] == pytest.approx(80, rel=0.08)          # capacité réelle de la batterie synthétique
    m = L.mesures_pour_autonomie(T, "auto", 0.0, 1.0, 10)
    assert m["choix"] == "bilan"                                        # le bilan reproduit mieux les nuits que le BMS
    c = L.coupures(T)
    assert c["recurrente"] and c["heure_modale"] == "02:05" and c["nombre"] >= 10
    assert (c["evenements"]["cause_probable"] == "arrêt du PCS avec batterie disponible").all()
    th = L.thermique(T)
    assert th["part_ventil"] < 0.05 and th["t_moy"] > 30
    ch = L.chaines(J)
    assert ch["mppt_inactifs"] == ["MPPT2"]
    ph = L.phases(T)
    assert ph["desequilibre_median"] > 0.3 and max(ph["part_phase_max"], key=ph["part_phase_max"].get) == "pcs_i1"
    N = L.nuits(T)
    assert len(N) >= 10 and {"soc_soir", "soc_matin", "soc_min"} <= set(N.columns)
    C, Li = L.liaisons(T)
    assert len(Li) > 5 and any("ventilation inopérante" in a for a in L.liaisons_attendues_absentes(Li))
    titres = {x["titre"] for x in L.diagnostic_journaux(J, T, SITE_COMPLET)}
    assert {"Bridage du PV confirmé par l'état de charge", "Coupures courtes du réseau des abonnés à heure fixe",
            "Armoire batterie chaude et ventilation presque à l'arrêt", "Entrée(s) MPPT jamais utilisée(s)",
            "Capacité réelle de la batterie mesurée"} <= titres


def test_autonomie_avec_mesures(exp, journaux):
    from utils import pv_logs as L
    T = L.tableau_commun(L.charger_journaux(journaux))
    m = L.mesures_pour_autonomie(T, "bilan")
    au = P.autonomie(exp.H, SITE_COMPLET, mesures=m)
    assert au["capacite_utile_kwh"] == pytest.approx(m["cap100_kwh"] * (SITE_COMPLET.soc_max - SITE_COMPLET.soc_min))
    assert au["soc17_mesure_pct"] == pytest.approx(m["soc17_median"]) and "journaux" in au["source_capacite"]


def test_page_journaux(archive, journaux, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    for page in ("52_pv_Journaux_5_minutes.py", "49_pv_Autonomie_et_extinction.py", "41_pv_Synthese_et_diagnostic.py"):
        at = AppTest.from_file(str(RACINE / "vues" / page), default_timeout=180)
        at.session_state["pvp_lib"] = {"Test": archive}
        at.session_state["pvp_logs"] = {"Test": journaux}
        at.session_state["pvp_sites"] = pd.DataFrame([{"fichier": "Test", "site": "Test", "pc_kwc": 54, "region": "Sud", "menages": 100}]).astype(str)
        at.run()
        assert not at.exception, (page, [e.value for e in at.exception])
        assert not at.error, (page, [e.value for e in at.error])
