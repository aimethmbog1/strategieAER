"""Essai du modèle cible sur une base PostgreSQL JETABLE : chargement des données de l'application, totaux, règles et temps de réponse.

    ESSAI_URL=postgresql+psycopg2://utilisateur@localhost:5432/base_vide python architecture/essai_schema.py
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import sqlalchemy as sa

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))
from utils import organisation as O  # noqa: E402
from utils.data import load_workbook_data  # noqa: E402
from utils.recharges import COLONNES_BASE, enrichir, lire_classeur_recharges  # noqa: E402
from utils.tableau_compteurs import lire_classeur  # noqa: E402
from utils.tranches import tranche_des_sites  # noqa: E402

eng = sa.create_engine(os.environ["ESSAI_URL"])
X = lambda cx, q, **p: cx.execute(sa.text(q), p)  # noqa: E731


def charger() -> dict:
    t0 = time.time()
    with eng.connect() as c:
        c.connection.cursor().execute((R / "architecture/schema_cible.sql").read_text(encoding="utf-8"))
        c.connection.commit()
    f1, f2, f3 = (R / p for p in ("data.xlsx", "data/tableau_de_bord_compteurs_AER.xlsx", "data/recharges_datacenter.xlsx"))
    d, cl = load_workbook_data(f1.read_bytes()), lire_classeur(f2.read_bytes())
    s = d.sites.assign(tranche=tranche_des_sites(d.sites).str.extract(r"(\d)")[0])
    rec = enrichir(lire_classeur_recharges(f3.read_bytes())[COLONNES_BASE])
    with eng.begin() as cx:
        imp = {k: X(cx, "INSERT INTO qualite.import(domaine,fichier,empreinte,recu_par,arrete_au,lignes_lues) VALUES(:d,:f,:e,'essai',:a,:n) RETURNING id", d=k, f=f.name,
                    e=hashlib.sha256(f.read_bytes()).hexdigest(), a=a, n=n).scalar() for k, f, a, n in (("sites", f1, None, len(s)), ("compteurs", f2, "2026-12-01", len(cl.compteurs)), ("recharges", f3, None, len(rec)))}
        reg, dep, arr = {}, {}, {}
        for _, r in s.iterrows():
            kr = O.k(r["Région"]); kd = (kr, O.k(r["Département"])); ka = (*kd, O.k(r["Arrondissement"]))
            if kr not in reg:
                reg[kr] = len(reg) + 1; X(cx, "INSERT INTO ref.region VALUES(:i,:n)", i=reg[kr], n=r["Région"])
            if kd not in dep:
                dep[kd] = len(dep) + 1; X(cx, "INSERT INTO ref.departement VALUES(:i,:r,:n)", i=dep[kd], r=reg[kr], n=r["Département"])
            if ka not in arr:
                arr[ka] = len(arr) + 1; X(cx, "INSERT INTO ref.arrondissement VALUES(:i,:d,:n)", i=arr[ka], d=dep[kd], n=r["Arrondissement"])
        site = {}
        for _, r in s.iterrows():
            p = int(str(r["Phase"])[-1]); a = arr[(O.k(r["Région"]), O.k(r["Département"]), O.k(r["Arrondissement"]))]
            site[(p, int(r["N°"]))] = X(cx, "INSERT INTO ref.site(phase,numero,tranche,nom,arrondissement_id,puissance_kwc,latitude,longitude,import_id) VALUES(:p,:n,:t,:m,:a,:k,:la,:lo,:i) RETURNING id",
                p=p, n=int(r["N°"]), t=None if pd.isna(r["tranche"]) else int(r["tranche"]), m=r["Nom du site"], a=a, k=float(r["Puissance (kWc)"]), la=float(r["Latitude (N)"]), lo=float(r["Longitude (E)"]), i=imp["sites"]).scalar()
        dec = X(cx, "INSERT INTO ref.decoupage(periode,motif,publie_par) VALUES('[2024-01-01,)','Organisation du classeur','essai') RETURNING id").scalar()
        ant = {n: X(cx, "INSERT INTO ref.antenne(nom) VALUES(:n) RETURNING id", n=n).scalar() for n in sorted(s["Antenne proposée"].unique())}
        cx.execute(sa.text("INSERT INTO ref.decoupage_site VALUES(:d,:s,:a)"), [{"d": dec, "s": site[(int(str(r["Phase"])[-1]), int(r["N°"]))], "a": ant[r["Antenne proposée"]]} for _, r in s.iterrows()])
        k = cl.compteurs.reset_index(drop=True)
        num = k["N° compteur"].astype(str).where(k["N° compteur"].astype(str).str.contains(r"\d"))
        val = lambda v: None if pd.isna(v) else v  # noqa: E731
        ab = pd.DataFrame({"numero_client": k["N° client"].astype(str), "categorie": k["Type client"]}); ab.to_sql("abonne", cx, schema="commerce", if_exists="append", index=False, method="multi", chunksize=5000)
        ida = dict(cx.execute(sa.text("SELECT numero_client,id FROM commerce.abonne")).fetchall())
        pd.DataFrame({"abonne_id": ab["numero_client"].map(ida), "nom": k["Nom du client"], "adresse_saisie": k["Adresse saisie"]}).to_sql("abonne", cx, schema="prive", if_exists="append", index=False, method="multi", chunksize=5000)
        cp = pd.DataFrame({"numero": num.map(val), "modele": k["Modèle"], "abonne_id": ab["numero_client"].map(ida), "import_id": imp["compteurs"]}); cp.to_sql("compteur", cx, schema="commerce", if_exists="append", index=False, method="multi", chunksize=5000)
        idc = dict(cx.execute(sa.text("SELECT abonne_id,id FROM commerce.compteur")).fetchall())
        m = k["N° site"].notna()
        ra = pd.DataFrame({"compteur_id": ab["numero_client"].map(ida).map(idc)[m], "site_id": [site[(int(p[-1]), int(n))] for p, n in zip(k["Phase"][m], k["N° site"][m])],
                           "regle": k["Statut détaillé"][m], "certitude": k["Statut détaillé"][m].map(lambda x: "Validé" if "validé par l'AER" in x else "Proposé" if x.startswith("Proposé") else "Automatique")})
        cx.execute(sa.text("INSERT INTO commerce.rattachement VALUES(:compteur_id,:site_id,'[2026-12-01,)',:regle,:certitude)"), ra.to_dict("records"))
        for _, r in rec.iterrows():
            dou = "clients identiques à l'énergie" if r["clients"] == r["energie_kwh"] else None
            X(cx, "INSERT INTO commerce.recharge_mensuelle VALUES(:m,:c,:e,:r,:d,:i)", m=r["mois"].date(), c=val(r["clients"]), e=val(r["energie_kwh"]), r=val(r["recettes"]) or 0, d=dou, i=imp["recharges"])
    return {"s": s, "k": k, "rec": rec, "sec": time.time() - t0, "site": site}


def verifier(b: dict) -> None:
    s, k, rec = b["s"], b["k"], b["rec"]
    with eng.connect() as cx:
        q = lambda t: X(cx, t).scalar()  # noqa: E731
        egal = {"Sites": (q("SELECT count(*) FROM ref.site"), len(s)), "kWc": (float(q("SELECT sum(puissance_kwc) FROM ref.site")), round(s["Puissance (kWc)"].sum(), 2)),
                "Compteurs": (q("SELECT count(*) FROM commerce.compteur"), len(k)), "Compteurs sans site": (q("SELECT count(*) FROM commerce.compteur c LEFT JOIN commerce.rattachement r ON r.compteur_id=c.id WHERE r.site_id IS NULL"), int(k["N° site"].isna().sum())),
                "Recettes": (float(q("SELECT sum(recettes_fcfa) FROM commerce.recharge_mensuelle")), float(rec["recettes"].fillna(0).sum())),
                "Sites par antenne": (dict(X(cx, "SELECT antenne,count(*) FROM ref.v_site GROUP BY 1").fetchall()), s["Antenne proposée"].value_counts().to_dict())}
    for n, (a, c) in egal.items():
        assert a == c or (isinstance(a, float) and abs(a - c) < 0.6), (n, a, c)
        print("  identique :", n, "" if isinstance(a, dict) else a)


REFUS = [  # (règle, préparation, requête qui doit être refusée)
    ("Deux découpages en même temps", [], "INSERT INTO ref.decoupage(periode,motif,publie_par) VALUES('[2026-06-01,)','x','x')"),
    ("Un site dans deux antennes", [], "INSERT INTO ref.decoupage_site SELECT decoupage_id,site_id,antenne_id FROM ref.decoupage_site LIMIT 1"),
    ("Un agent sur deux postes", ["INSERT INTO rh.agent(profil) VALUES('Ingénieur')", "INSERT INTO rh.equipe(nom) VALUES('E1'),('E2')", "INSERT INTO rh.poste(type,equipe_id) SELECT 'Ingénieur',id FROM rh.equipe",
                                  "INSERT INTO rh.affectation SELECT min(p.id),min(a.id),'[2026-01-01,)','x' FROM rh.poste p, rh.agent a"], "INSERT INTO rh.affectation SELECT max(p.id),min(a.id),'[2026-06-01,)','x' FROM rh.poste p, rh.agent a"),
    ("Un chef d'antenne dans une équipe", ["INSERT INTO rh.equipe(nom) VALUES('E1')"], "INSERT INTO rh.poste(type,equipe_id) SELECT 'Chef d''antenne',id FROM rh.equipe"),
    ("Le même fichier importé deux fois", [], "INSERT INTO qualite.import(domaine,fichier,empreinte,recu_par,lignes_lues) SELECT domaine,fichier,empreinte,'x',1 FROM qualite.import LIMIT 1"),
    ("Un mois aux clients identiques à l'énergie, sans signalement", [], "INSERT INTO commerce.recharge_mensuelle(mois,clients,energie_kwh,recettes_fcfa) VALUES('2027-01-01',5,5,1)"),
    ("Un chiffre simulé sans hypothèse", ["INSERT INTO qualite.indicateur VALUES('x','x','x','x','x')"], "INSERT INTO qualite.valeur(code,periode,valeur,statut) VALUES('x','[2026-01-01,2027-01-01)',1,'Simulé')"),
    ("Une intervention clôturée sans date de fin", [], "INSERT INTO ops.intervention(site_id,type,description,statut,constatee_le,saisie_le) SELECT min(id),'Corrective','x','Clôturée',now(),now() FROM ref.site"),
    ("Un site hors du Cameroun", [], "UPDATE ref.site SET latitude=45 WHERE id=(SELECT min(id) FROM ref.site)"),
    ("Effacer le journal", ["INSERT INTO securite.journal(qui,action,objet) VALUES('x','x','x')"], "DELETE FROM securite.journal"),
]


def refuser() -> None:
    for nom, avant, interdit in REFUS:
        with eng.connect() as cx:
            for a in avant:
                X(cx, a)
            try:
                X(cx, interdit)
            except sa.exc.DBAPIError as exc:
                d = exc.orig.diag  # une règle de la base, et non une faute dans la requête d'essai
                assert d.sqlstate[:2] == "23" or d.sqlstate == "P0001", (nom, d.message_primary)
                print("  refusé :", nom, "—", d.constraint_name or d.message_primary)
            else:
                raise AssertionError(f"accepté à tort : {nom}")
            finally:
                cx.rollback()


def bascule() -> None:
    """Le passage à un nouveau découpage garde l'ancien consultable à sa date."""
    with eng.connect() as cx:
        X(cx, "UPDATE ref.decoupage SET periode='[2024-01-01,2027-01-01)'")
        n = X(cx, "INSERT INTO ref.antenne(nom) VALUES('ESSAI') RETURNING id").scalar()
        v = X(cx, "INSERT INTO ref.decoupage(periode,motif,publie_par) VALUES('[2027-01-01,)','Essai','x') RETURNING id").scalar()
        X(cx, "INSERT INTO ref.decoupage_site SELECT :v,id,:n FROM ref.site", v=v, n=n)
        f = lambda j: X(cx, "SELECT count(DISTINCT antenne_id),count(*) FROM ref.antenne_des_sites(:j)", j=j).fetchone()  # noqa: E731
        assert tuple(f("2026-12-31")) == (9, 499) and tuple(f("2027-01-01")) == (1, 499)
        cx.rollback()
    print("  bascule : 9 antennes au 31/12/2026, nouveau découpage au 01/01/2027, 499 sites des deux côtés")


def mesurer(b: dict) -> None:
    from utils.storage import _depuis_json, _vers_json
    blob = _vers_json(b["k"])
    with eng.begin() as cx:
        X(cx, "CREATE TABLE public.registre_actuel(contenu text)")
        X(cx, "INSERT INTO public.registre_actuel VALUES(:c)", c=blob)
        X(cx, "ANALYZE")
    with eng.connect() as cx:
        t = time.time(); _depuis_json(X(cx, "SELECT contenu FROM public.registre_actuel").scalar()).groupby("Antenne").size(); a = time.time() - t
        t = time.time(); n = X(cx, "SELECT * FROM commerce.v_compteurs_par_antenne").fetchall(); c = time.time() - t
    print(f"  compteurs par antenne : stockage actuel {a:.2f} s et {len(blob) / 1e6:.1f} Mo lus ; modèle cible {c * 1000:.0f} ms et {len(json.dumps([list(r) for r in n]))} octets")


if __name__ == "__main__":
    b = charger()
    print(f"Chargement : {b['sec']:.0f} s")
    verifier(b); refuser(); bascule(); mesurer(b)
