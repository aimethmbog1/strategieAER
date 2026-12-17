"""Sauvegarde et restauration de toute la base : registres, archives des centrales, tables du Data Center et journal.

La sauvegarde est une archive ZIP : `manifeste.json` (liste, dates, empreintes), un fichier par registre et par table, et `lecture.xlsx` pour
consulter les registres sans l'application. Le contenu des registres est recopié tel quel, sans conversion. Chaque fichier est vérifié par son
empreinte avant toute restauration : une archive abîmée est refusée en entier."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime

import pandas as pd
import streamlit as st
from sqlalchemy import DateTime, delete, func, insert, select, text

from .storage import REGISTRES, _depuis_json, _eng, ecrire_journal, lire_journal

FORMAT = 2
NOM_MAX = 80


def _dc():
    from dc import modele
    return modele.meta


def _tables_dc(cx) -> list:
    from sqlalchemy import inspect
    presentes = set(inspect(cx).get_table_names())
    return [t for t in _dc().sorted_tables if t.name in presentes]


def _valeur(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _lecture(registres: dict[str, str]) -> bytes:
    """Classeur de consultation : les registres de texte et de nombres, sans les fichiers déposés."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame({"Contenu": ["Copie de lecture. Pour restaurer, utilisez l'archive ZIP complète dans Administration."]}).to_excel(xw, sheet_name="A lire", index=False)
        for i, (nom, brut) in enumerate(registres.items(), 1):
            try:
                d = _depuis_json(brut)
                for c in d.columns:
                    if isinstance(d[c].dtype, pd.DatetimeTZDtype):
                        d[c] = d[c].dt.tz_localize(None)
                if "b64" not in d.columns:
                    d.head(100_000).to_excel(xw, sheet_name=f"{i}_{nom}"[:31], index=False)
            except Exception:  # noqa: BLE001 — la copie de lecture est un confort, les données exactes sont dans l'archive
                continue
    return buf.getvalue()


def creer() -> bytes:
    buf, entrees, lisibles = io.BytesIO(), [], {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z, _eng().connect() as cx:
        def ajouter(chemin, contenu: str, **infos):
            b = contenu.encode("utf-8")
            z.writestr(chemin, b)
            entrees.append({"chemin": chemin, "sha256": hashlib.sha256(b).hexdigest(), **infos})

        for (nom,) in cx.execute(text("SELECT nom FROM aer_registres ORDER BY nom")).fetchall():
            contenu, maj, auteur = cx.execute(text("SELECT contenu, maj, auteur FROM aer_registres WHERE nom = :n"), {"n": nom}).fetchone()
            ajouter(f"registres/{nom}.json", contenu, type="registre", nom=nom, maj=maj, auteur=auteur)
            if len(contenu) < 20_000_000 and '"name":"b64"' not in contenu[:3000]:
                lisibles[nom] = contenu
        for t in _tables_dc(cx):
            lignes = [{k: _valeur(v) for k, v in r.items()} for r in cx.execute(select(t)).mappings()]
            ajouter(f"data_center/{t.name}.json", json.dumps(lignes, ensure_ascii=False), type="table", nom=t.name, lignes=len(lignes))
        from cible import base as cible
        for nom, contenu in cible.exporter(cx).items():
            ajouter(f"nouvelle_base/{nom}.json", contenu, type="cible", nom=nom, lignes=len(json.loads(contenu)))
        j = lire_journal(1_000_000)
        ajouter("journal.json", j.to_json(orient="records", force_ascii=False, date_format="iso"), type="journal", nom="journal", lignes=len(j))
        z.writestr("lecture.xlsx", _lecture(lisibles))
        z.writestr("manifeste.json", json.dumps({"format": FORMAT, "application": "AER — stratégie de déploiement", "cree_le": datetime.now().isoformat(timespec="seconds"),
                                                 "entrees": entrees}, ensure_ascii=False, indent=1))
    return buf.getvalue()


def examiner(contenu: bytes) -> dict:
    """Vérifie l'archive et rend son manifeste ; ValueError si elle est incomplète, modifiée ou étrangère à l'application."""
    try:
        z = zipfile.ZipFile(io.BytesIO(contenu))
        man = json.loads(z.read("manifeste.json"))
        entrees = man["entrees"]
    except Exception as exc:  # noqa: BLE001
        raise ValueError("ce fichier n'est pas une sauvegarde de l'application.") from exc
    if man.get("format") != FORMAT:
        raise ValueError(f"format de sauvegarde inconnu ({man.get('format')}).")
    from cible import base as cible
    tables = {t.name for t in _dc().sorted_tables}
    for x in entrees:
        try:
            b = z.read(x["chemin"])
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"fichier manquant ou illisible dans l'archive : {x['chemin']}.") from exc
        if hashlib.sha256(b).hexdigest() != x["sha256"]:
            raise ValueError(f"le fichier {x['chemin']} a été modifié ou abîmé : rien n'a été restauré.")
        if x["type"] == "cible" and x["nom"] not in {*cible.TABLES, "securite.journal"}:
            raise ValueError(f"élément inconnu : {x['nom']}.")
        if x["type"] == "table" and x["nom"] not in tables or x["type"] == "registre" and not 0 < len(x["nom"]) <= NOM_MAX:
            raise ValueError(f"élément inconnu : {x['nom']}.")
    return man


def contenu_lisible(man: dict) -> pd.DataFrame:
    return pd.DataFrame([{"Élément": REGISTRES.get(x["nom"], x["nom"]), "Type": {"registre": "Registre", "table": "Data Center", "journal": "Journal (consultation)", "cible": "Nouvelle base"}[x["type"]],
                          "Enregistré le": x.get("maj", ""), "Par": x.get("auteur", ""), "Lignes": x.get("lignes")} for x in man["entrees"]])


def restaurer(contenu: bytes, registres: bool = True, data_center: bool = True) -> dict[str, int]:
    """Remplace les éléments présents dans l'archive, en une seule opération : en cas d'erreur, la base reste comme avant.
    Les registres créés depuis la sauvegarde et absents de l'archive sont conservés. Le journal n'est jamais remplacé."""
    from .auth import utilisateur
    man, z = examiner(contenu), zipfile.ZipFile(io.BytesIO(contenu))
    u, maj = utilisateur() or {}, datetime.now().isoformat(timespec="microseconds")
    faits = {"registres": 0, "tables": 0}
    from cible import base as cible
    nouvelle = {x["nom"]: z.read(x["chemin"]).decode("utf-8") for x in man["entrees"] if x["type"] == "cible"}
    if registres and nouvelle and cible.disponible():
        cible.migrer()
    with _eng().begin() as cx:
        if registres:
            faits["tables"] += cible.importer(cx, nouvelle) if nouvelle else 0
            for x in (x for x in man["entrees"] if x["type"] == "registre"):
                cx.execute(text("DELETE FROM aer_registres WHERE nom = :n"), {"n": x["nom"]})
                cx.execute(text("INSERT INTO aer_registres (nom, contenu, maj, auteur) VALUES (:n, :c, :m, :a)"),
                           {"n": x["nom"], "c": z.read(x["chemin"]).decode("utf-8"), "m": maj, "a": u.get("login", "?")})
                faits["registres"] += 1
        if data_center:
            lus = {x["nom"]: json.loads(z.read(x["chemin"])) for x in man["entrees"] if x["type"] == "table"}
            tables = [t for t in _tables_dc(cx) if t.name in lus]
            for t in reversed(tables):
                cx.execute(delete(t))
            for t in tables:
                dates = {c.name for c in t.columns if isinstance(c.type, DateTime)}
                lignes = [{k: datetime.fromisoformat(v) if k in dates and v else v for k, v in r.items() if k in t.columns} for r in lus[t.name]]
                if lignes:
                    cx.execute(insert(t), lignes)
                pk = list(t.primary_key.columns)
                if cx.dialect.name == "postgresql" and len(pk) == 1 and pk[0].type.python_type is int:
                    cx.execute(text("SELECT setval(pg_get_serial_sequence(:t, :c), :v, true)"), {"t": t.name, "c": pk[0].name, "v": cx.execute(select(func.max(pk[0]))).scalar() or 1})
                faits["tables"] += 1
    ecrire_journal(u.get("login", "?"), u.get("role", ""), "Restauration d'une sauvegarde", f"sauvegarde du {man['cree_le']} : {faits['registres']} registre(s), {faits['tables']} table(s)")
    garder = {"auth_user"}
    for k in [k for k in st.session_state if k not in garder and (str(k) in REGISTRES or str(k).startswith("_") or str(k).startswith(("file_", "pvp_")))]:
        st.session_state.pop(k, None)  # aucune copie de session ne doit survivre à la restauration
    return faits
