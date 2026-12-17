"""Étape 1 : sites, lieux et antennes dans la nouvelle base.

Le classeur et la page « Personnel, antennes et équipes » restent la source. `synchroniser` les recopie dans les tables, `comparer` vérifie que
la copie donne exactement les mêmes sites, les mêmes totaux et les mêmes antennes. Les pages ne lisent pas encore la nouvelle base."""
from __future__ import annotations

import difflib
import json

import pandas as pd
from sqlalchemy import text

from utils import organisation as O
from utils import referentiel as R
from utils.tranches import tranche_des_sites

from .base import moteur, tracer

DOMAINE = "referentiel"
JOURS_REQUIS = 7
COLONNES = ["Phase", "N°", "Nom du site", "Région", "Département", "Arrondissement", "Puissance (kWc)", "Latitude (N)", "Longitude (E)"]


def _q(cx, sql: str, **p):
    return cx.execute(text(sql), p)


def _f(v):
    return None if pd.isna(v) else float(v)


# ============================================================================= découpages attendus
def decoupages(e: dict, sites: pd.DataFrame) -> list[dict]:
    """Suite des découpages en antennes, sans trou ni chevauchement : celui du classeur, puis chaque version publiée.
    Deux versions de la même date : seule la dernière a été en vigueur."""
    lignes = [{"reference": "CLASSEUR", "source": R.CLASSEUR, "du": None, "motif": "Organisation du classeur avant toute publication", "par": "Classeur", "version": None}]
    for i, v in sorted(e.get("versions", {}).items(), key=lambda x: (x[1]["du"], x[0])):
        if lignes[-1]["du"] == v["du"]:
            lignes.pop()
        lignes.append({"reference": i, "source": v["source"], "du": v["du"], "motif": v["note"], "par": v["par"] or "Non précisé", "version": v})
    for k, x in enumerate(lignes):
        x["au"] = lignes[k + 1]["du"] if k + 1 < len(lignes) else None
        x["antennes"] = R.antennes_des_sites(sites, x.pop("version")).astype(str)
    return lignes


# ============================================================================= copie
def synchroniser(sites: pd.DataFrame, e: dict, par: str) -> dict[str, int]:
    """Recopie tout, en une seule opération. Relancer sans changement n'écrit rien. Aucun site ni découpage n'est effacé."""
    s = sites.reset_index(drop=True)
    s = s.assign(_phase=s["Phase"].astype(str).str.extract(r"(\d+)")[0].astype(int), _tranche=tranche_des_sites(s))
    if s.duplicated(["_phase", "N°"]).any():
        raise ValueError("deux sites portent le même numéro dans la même phase : corrigez le classeur.")
    bilan = {"sites ajoutés": 0, "sites modifiés": 0, "sites retirés du classeur": 0, "découpages ajoutés": 0, "rattachements modifiés": 0}
    with moteur().begin() as cx:
        _q(cx, "SELECT pg_advisory_xact_lock(:v)", v=2026121702)
        # --- lieux : une orthographe connue mène à son lieu ; une nouvelle est rapprochée du même nom, aux accents et tirets près
        reg = {n: i for i, n in _q(cx, "SELECT id, nom FROM ref.region")}
        dep = {(r, v): d for r, v, d in _q(cx, "SELECT region_id, variante, departement_id FROM ref.ortho_departement")}
        arr = {(d, v): a for d, v, a in _q(cx, "SELECT departement_id, variante, arrondissement_id FROM ref.ortho_arrondissement")}
        dep_k, arr_k = {(r, O.k(v)): d for (r, v), d in dep.items()}, {(d, O.k(v)): a for (d, v), a in arr.items()}
        freq_d, freq_a = s.groupby(["Région", "Département"]).size(), s.groupby(["Région", "Département", "Arrondissement"]).size()
        for r in s["Région"].unique():
            if r not in reg:
                reg[r] = _q(cx, "INSERT INTO ref.region (nom) VALUES (:n) RETURNING id", n=r).scalar()
        for (r, d) in freq_d.sort_values(ascending=False, kind="stable").index:  # l'orthographe la plus fréquente donne le nom provisoire
            if (reg[r], d) not in dep:
                c = (reg[r], O.k(d))
                if c not in dep_k:
                    dep_k[c] = _q(cx, "INSERT INTO ref.departement (region_id, nom) VALUES (:r, :n) RETURNING id", r=reg[r], n=d).scalar()
                dep[(reg[r], d)] = dep_k[c]
                _q(cx, "INSERT INTO ref.ortho_departement VALUES (:r, :v, :d)", r=reg[r], v=d, d=dep_k[c])
        for (r, d, a) in freq_a.sort_values(ascending=False, kind="stable").index:
            di = dep[(reg[r], d)]
            if (di, a) not in arr:
                c = (di, O.k(a))
                if c not in arr_k:
                    arr_k[c] = _q(cx, "INSERT INTO ref.arrondissement (departement_id, nom) VALUES (:d, :n) RETURNING id", d=di, n=a).scalar()
                arr[(di, a)] = arr_k[c]
                _q(cx, "INSERT INTO ref.ortho_arrondissement VALUES (:d, :v, :a)", d=di, v=a, a=arr_k[c])
        # --- sites
        champs = ["tranche", "nom", "arrondissement_id", "departement_source", "arrondissement_source", "puissance_kwc", "latitude", "longitude", "actif"]
        connus = {(x["phase"], x["numero"]): dict(x) for x in _q(cx, "SELECT * FROM ref.site").mappings()}
        ids, vus = [], set()
        for _, l in s.iterrows():
            c = (int(l["_phase"]), int(l["N°"]))
            v = {"tranche": l["_tranche"] or None, "nom": l["Nom du site"], "arrondissement_id": arr[(dep[(reg[l["Région"]], l["Département"])], l["Arrondissement"])],
                 "departement_source": l["Département"], "arrondissement_source": l["Arrondissement"], "puissance_kwc": _f(l["Puissance (kWc)"]),
                 "latitude": _f(l["Latitude (N)"]), "longitude": _f(l["Longitude (E)"]), "actif": True}
            vus.add(c)
            x = connus.get(c)
            if x is None:
                ids.append(_q(cx, f"INSERT INTO ref.site (phase, numero, {', '.join(champs)}) VALUES (:phase, :numero, {', '.join(':' + k for k in champs)}) RETURNING id", phase=c[0], numero=c[1], **v).scalar())
                bilan["sites ajoutés"] += 1
                continue
            ids.append(x["id"])
            diff = {k: v[k] for k in champs if x[k] != v[k]}
            if diff:
                _q(cx, f"UPDATE ref.site SET {', '.join(f'{k} = :{k}' for k in diff)}, modifie_le = now() WHERE id = :id", id=x["id"], **diff)
                tracer(cx, par, "Site modifié", f"Phase {c[0]} n°{c[1]}", {k: x[k] for k in diff}, diff)
                bilan["sites modifiés"] += 1
        for c, x in connus.items():
            if c not in vus and x["actif"]:
                _q(cx, "UPDATE ref.site SET actif = false, modifie_le = now() WHERE id = :id", id=x["id"])
                tracer(cx, par, "Site absent du classeur", f"Phase {c[0]} n°{c[1]}", {"nom": x["nom"]})
                bilan["sites retirés du classeur"] += 1
        # --- antennes et découpages
        ant = {n: i for i, n in _q(cx, "SELECT id, nom FROM ref.antenne")}
        deja = {r: i for i, r in _q(cx, "SELECT id, reference FROM ref.decoupage")}
        attendus = decoupages(e, s)
        for ref in set(deja) - {x["reference"] for x in attendus}:  # publiée puis remplacée le même jour, ou base restaurée à un état antérieur
            _q(cx, "DELETE FROM ref.decoupage_site WHERE decoupage_id = :d", d=deja[ref])
            _q(cx, "DELETE FROM ref.decoupage WHERE id = :d", d=deja[ref])
            tracer(cx, par, "Découpage sans effet retiré", ref)
        for x in attendus:
            p = {"du": x["du"], "au": x["au"]}
            if x["reference"] not in deja:
                deja[x["reference"]] = _q(cx, "INSERT INTO ref.decoupage (reference, periode, source, motif, publie_par) VALUES (:r, daterange(CAST(:du AS date), CAST(:au AS date)), :s, :m, :p) RETURNING id",
                                          r=x["reference"], s=x["source"], m=x["motif"], p=x["par"], **p).scalar()
                tracer(cx, par, "Découpage ajouté", x["reference"], None, {**p, "motif": x["motif"]})
                bilan["découpages ajoutés"] += 1
            else:
                _q(cx, "UPDATE ref.decoupage SET periode = daterange(CAST(:du AS date), CAST(:au AS date)) WHERE id = :d AND periode <> daterange(CAST(:du AS date), CAST(:au AS date))", d=deja[x["reference"]], **p)
            for n in sorted(set(x["antennes"]) - set(ant) - {O.NON_RATTACHE}):
                ant[n] = _q(cx, "INSERT INTO ref.antenne (nom) VALUES (:n) RETURNING id", n=n).scalar()
            avant = dict(tuple(l) for l in _q(cx, "SELECT site_id, antenne_id FROM ref.decoupage_site WHERE decoupage_id = :d", d=deja[x["reference"]]))
            voulu = {i: ant[n] for i, n in zip(ids, x["antennes"]) if n != O.NON_RATTACHE}
            change = [{"d": deja[x["reference"]], "s": i, "a": a} for i, a in voulu.items() if avant.get(i) != a]
            retire = [i for i in avant if i not in voulu and i in set(ids)]
            if change:
                cx.execute(text("INSERT INTO ref.decoupage_site VALUES (:d, :s, :a) ON CONFLICT (decoupage_id, site_id) DO UPDATE SET antenne_id = excluded.antenne_id"), change)
            if retire:
                _q(cx, "DELETE FROM ref.decoupage_site WHERE decoupage_id = :d AND site_id = ANY(:s)", d=deja[x["reference"]], s=retire)
            if avant and (change or retire):
                tracer(cx, par, "Rattachements modifiés", x["reference"], None, {"modifiés": len(change), "retirés": len(retire)})
                bilan["rattachements modifiés"] += len(change) + len(retire)
        if any(bilan.values()):
            tracer(cx, par, "Copie du référentiel", DOMAINE, None, bilan)
    return bilan


# ============================================================================= lecture
def lire_sites(jour=None, orthographe_validee: bool = False) -> pd.DataFrame:
    """Sites actifs, avec les colonnes du classeur et l'antenne en vigueur ce jour-là (aujourd'hui par défaut, heure de Douala)."""
    j = (pd.Timestamp.now(tz="Africa/Douala") if jour is None else pd.Timestamp(jour)).date()
    d, a = ("d.nom", "a.nom") if orthographe_validee else ("s.departement_source", "s.arrondissement_source")
    with moteur().connect() as cx:
        return pd.DataFrame(_q(cx, f"""SELECT 'Phase ' || s.phase AS "Phase", s.numero AS "N°", s.nom AS "Nom du site", r.nom AS "Région", {d} AS "Département", {a} AS "Arrondissement",
            s.puissance_kwc AS "Puissance (kWc)", s.latitude AS "Latitude (N)", s.longitude AS "Longitude (E)", coalesce(s.tranche, '') AS "Tranche", coalesce(n.nom, :nr) AS "Antenne proposée"
            FROM ref.site s JOIN ref.arrondissement a ON a.id = s.arrondissement_id JOIN ref.departement d ON d.id = a.departement_id JOIN ref.region r ON r.id = d.region_id
            LEFT JOIN ref.antenne_des_sites(:j) x ON x.site_id = s.id LEFT JOIN ref.antenne n ON n.id = x.antenne_id WHERE s.actif ORDER BY s.phase, s.numero""", j=j, nr=O.NON_RATTACHE).mappings().all(),
            columns=["Phase", "N°", "Nom du site", "Région", "Département", "Arrondissement", "Puissance (kWc)", "Latitude (N)", "Longitude (E)", "Tranche", "Antenne proposée"])


def lire_decoupages() -> pd.DataFrame:
    with moteur().connect() as cx:
        return pd.DataFrame(_q(cx, """SELECT d.reference AS "Version", d.source AS "Organisation", lower(d.periode) AS "Du", upper(d.periode) - 1 AS "Au", count(DISTINCT x.antenne_id) AS "Antennes", count(x.site_id) AS "Sites",
            d.motif AS "Motif", d.publie_par AS "Publié par" FROM ref.decoupage d LEFT JOIN ref.decoupage_site x ON x.decoupage_id = d.id GROUP BY d.id ORDER BY lower(d.periode) DESC NULLS LAST""").mappings().all(),
            columns=["Version", "Organisation", "Du", "Au", "Antennes", "Sites", "Motif", "Publié par"])


# ============================================================================= comparaison
def comparer(sites: pd.DataFrame, e: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(contrôles, écarts site par site) entre l'application actuelle et la nouvelle base. N'écrit rien."""
    L, E = [], []
    cle = ["Phase", "N°"]
    anc = sites.assign(Tranche=tranche_des_sites(sites))
    neuf = lire_sites()

    def add(nom, a, b, ecarts=None):
        n = (0 if a == b else 1) if ecarts is None else ecarts
        L.append({"Contrôle": nom, "Application": a, "Nouvelle base": b, "Écarts": n, "Résultat": "✅ Identique" if n == 0 else "⚠️ Différent"})

    add("Nombre de sites", len(anc), len(neuf))
    pa, pb = round(float(anc["Puissance (kWc)"].sum()), 3), round(float(neuf["Puissance (kWc)"].sum()), 3)
    add("Puissance totale (kWc)", pa, pb)
    m = anc.merge(neuf, on=cle, how="outer", suffixes=("", " — nouvelle base"), indicator=True)
    for _, r in m[m["_merge"] != "both"].iterrows():
        E.append({"Phase": r["Phase"], "N°": r["N°"], "Champ": "Présence", "Application": "présent" if r["_merge"] == "left_only" else "absent", "Nouvelle base": "absent" if r["_merge"] == "left_only" else "présent"})
    add("Sites présents des deux côtés", len(anc), int((m["_merge"] == "both").sum()), int((m["_merge"] != "both").sum()))
    b = m[m["_merge"] == "both"]
    for c in [*COLONNES[2:], "Tranche"]:
        x, y = b[c], b[f"{c} — nouvelle base"]
        d = b[~((x == y) | (x.isna() & y.isna()))]
        for _, r in d.iterrows():
            E.append({"Phase": r["Phase"], "N°": r["N°"], "Champ": c, "Application": str(r[c]), "Nouvelle base": str(r[f"{c} — nouvelle base"])})
        add("Nom de chaque site" if c == "Nom du site" else f"{c} de chaque site", len(b), len(b) - len(d), len(d))
    for x in decoupages(e, anc.reset_index(drop=True)):
        jour = x["du"] or (pd.Timestamp(x["au"]) - pd.Timedelta(days=1) if x["au"] else pd.Timestamp.now(tz="Africa/Douala").date())
        q = anc[cle].assign(a=x["antennes"].values).merge(lire_sites(jour)[[*cle, "Antenne proposée"]], on=cle, how="left")
        d = q[q["a"] != q["Antenne proposée"]]
        for _, r in d.iterrows():
            E.append({"Phase": r["Phase"], "N°": r["N°"], "Champ": f"Antenne ({x['reference']})", "Application": r["a"], "Nouvelle base": str(r["Antenne proposée"])})
        add(f"Antennes, découpage {x['reference']} au {pd.Timestamp(jour):%d/%m/%Y}", len(q), len(q) - len(d), len(d))
    return pd.DataFrame(L), pd.DataFrame(E, columns=["Phase", "N°", "Champ", "Application", "Nouvelle base"])


def noter_comparaison(controles: pd.DataFrame, par: str) -> None:
    """Garde au plus un résultat conforme par jour, et tous les résultats en écart."""
    n = int(controles["Écarts"].sum())
    with moteur().begin() as cx:
        if n == 0 and _q(cx, "SELECT 1 FROM (SELECT * FROM qualite.comparaison WHERE domaine = :d ORDER BY le DESC, id DESC LIMIT 1) x WHERE conforme AND (le AT TIME ZONE 'Africa/Douala')::date = (now() AT TIME ZONE 'Africa/Douala')::date", d=DOMAINE).scalar():
            return
        _q(cx, "INSERT INTO qualite.comparaison (domaine, par, conforme, ecarts, detail) VALUES (:d, :p, :c, :n, CAST(:j AS jsonb))", d=DOMAINE, p=par or "?", c=n == 0, n=n,
           j=json.dumps(controles.loc[controles["Écarts"] > 0, ["Contrôle", "Écarts"]].to_dict("records"), ensure_ascii=False))


def historique() -> pd.DataFrame:
    with moteur().connect() as cx:
        return pd.DataFrame(_q(cx, """SELECT le AT TIME ZONE 'Africa/Douala' AS "Le", CASE WHEN conforme THEN '✅ Identique' ELSE '⚠️ Différent' END AS "Résultat", ecarts AS "Écarts", par AS "Par"
            FROM qualite.comparaison WHERE domaine = :d ORDER BY le DESC, id DESC""", d=DOMAINE).mappings().all(), columns=["Le", "Résultat", "Écarts", "Par"])


def preparation() -> dict:
    """Jours de comparaison conformes depuis le dernier écart, et temps écoulé : les deux doivent atteindre le minimum avant de basculer."""
    with moteur().connect() as cx:
        r = _q(cx, """WITH depuis AS (SELECT coalesce(max(le), '-infinity') AS t FROM qualite.comparaison WHERE domaine = :d AND NOT conforme)
            SELECT count(DISTINCT (le AT TIME ZONE 'Africa/Douala')::date) AS jours, coalesce(extract(day FROM now() - min(le)), 0)::int AS ecoules
            FROM qualite.comparaison, depuis WHERE domaine = :d AND conforme AND le > depuis.t""", d=DOMAINE).mappings().one()
    return {"jours": r["jours"], "ecoules": r["ecoules"], "pret": r["ecoules"] >= JOURS_REQUIS and r["jours"] >= 3}


# ============================================================================= lieux à trancher
def lieux() -> pd.DataFrame:
    """Un lieu par ligne, avec toutes ses orthographes."""
    with moteur().connect() as cx:
        return pd.DataFrame(_q(cx, """
            SELECT 'Département' AS niveau, d.id, r.nom AS region, '' AS departement, d.nom, d.valide_par, array_agg(o.variante ORDER BY o.variante) AS variantes,
                   (SELECT count(*) FROM ref.site s JOIN ref.arrondissement a ON a.id = s.arrondissement_id WHERE a.departement_id = d.id AND s.actif) AS sites
            FROM ref.departement d JOIN ref.region r ON r.id = d.region_id JOIN ref.ortho_departement o ON o.departement_id = d.id GROUP BY d.id, r.nom
            UNION ALL
            SELECT 'Arrondissement', a.id, r.nom, d.nom, a.nom, a.valide_par, array_agg(o.variante ORDER BY o.variante), (SELECT count(*) FROM ref.site s WHERE s.arrondissement_id = a.id AND s.actif)
            FROM ref.arrondissement a JOIN ref.departement d ON d.id = a.departement_id JOIN ref.region r ON r.id = d.region_id JOIN ref.ortho_arrondissement o ON o.arrondissement_id = a.id GROUP BY a.id, d.nom, r.nom
            ORDER BY 1, 3, 4, 5""").mappings().all(), columns=["niveau", "id", "region", "departement", "nom", "valide_par", "variantes", "sites"])


def a_trancher() -> dict[str, list]:
    """Ce que seule une personne peut décider. Rien n'est fusionné sans elle."""
    l = lieux()
    noms = l[(l["variantes"].map(len) > 1) & l["valide_par"].isna()].to_dict("records")
    with moteur().connect() as cx:
        distincts = {tuple(x) for x in _q(cx, "SELECT a_id, b_id FROM ref.lieux_distincts")}
    a, paires = l[l["niveau"] == "Arrondissement"], []
    for _, g in a.groupby(["region", "departement"]):
        g = g.to_dict("records")
        for i, x in enumerate(g):
            for y in g[i + 1:]:
                if difflib.SequenceMatcher(None, O.k(x["nom"]), O.k(y["nom"])).ratio() > 0.86 and tuple(sorted((x["id"], y["id"]))) not in distincts:
                    paires.append((x, y))
    doubles = [g.to_dict("records") for _, g in a.assign(_k=a["nom"].map(O.k)).groupby(["region", "_k"]) if g["departement"].nunique() > 1]
    return {"noms": noms, "paires": paires, "doubles": doubles}


def retenir_nom(niveau: str, ident: int, nom: str, par: str) -> None:
    table = {"Département": "departement", "Arrondissement": "arrondissement"}[niveau]
    nom = " ".join(str(nom).split())
    if not nom:
        raise ValueError("le nom est vide.")
    with moteur().begin() as cx:
        avant = _q(cx, f"SELECT nom FROM ref.{table} WHERE id = :i", i=ident).scalar()
        _q(cx, f"UPDATE ref.{table} SET nom = :n, valide_par = :p WHERE id = :i", n=nom, p=par or "?", i=ident)
        tracer(cx, par, "Orthographe retenue", f"{niveau} {ident}", {"nom": avant}, {"nom": nom})


def meme_lieu(garder: int, absorber: int, par: str) -> None:
    """Deux noms, un seul arrondissement : les sites et les orthographes rejoignent celui qu'on garde."""
    with moteur().begin() as cx:
        x = {i: (d, n) for i, d, n in _q(cx, "SELECT id, departement_id, nom FROM ref.arrondissement WHERE id IN (:a, :b)", a=garder, b=absorber)}
        if len(x) != 2 or x[garder][0] != x[absorber][0]:
            raise ValueError("les deux arrondissements doivent exister et être dans le même département.")
        n = _q(cx, "UPDATE ref.site SET arrondissement_id = :a, modifie_le = now() WHERE arrondissement_id = :b", a=garder, b=absorber).rowcount
        _q(cx, "UPDATE ref.ortho_arrondissement SET arrondissement_id = :a WHERE arrondissement_id = :b", a=garder, b=absorber)
        _q(cx, "DELETE FROM ref.arrondissement WHERE id = :b", b=absorber)
        _q(cx, "UPDATE ref.arrondissement SET valide_par = :p WHERE id = :a", a=garder, p=par or "?")
        tracer(cx, par, "Arrondissements réunis", f"Arrondissement {garder}", {"absorbé": x[absorber][1]}, {"gardé": x[garder][1], "sites déplacés": n})


def lieux_differents(a: int, b: int, par: str) -> None:
    a, b = sorted((a, b))
    with moteur().begin() as cx:
        _q(cx, "INSERT INTO ref.lieux_distincts (a_id, b_id, decide_par) VALUES (:a, :b, :p) ON CONFLICT DO NOTHING", a=a, b=b, p=par or "?")
        tracer(cx, par, "Lieux déclarés différents", f"Arrondissements {a} et {b}")
