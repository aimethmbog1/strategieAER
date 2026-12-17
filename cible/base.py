"""Nouvelle base relationnelle : création des tables par migrations numérotées, dans la base PostgreSQL déjà utilisée par l'application.

Sans PostgreSQL (essai local avec SQLite), `disponible()` est faux et rien n'est créé : l'application fonctionne comme avant."""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import text

DOSSIER = Path(__file__).resolve().parent / "migrations"
VERROU = 2026121701
# ordre des dépendances ; le journal et les migrations ne se restaurent pas
TABLES = ["ref.region", "ref.departement", "ref.arrondissement", "ref.ortho_departement", "ref.ortho_arrondissement", "ref.lieux_distincts", "ref.site",
          "ref.antenne", "ref.decoupage", "ref.decoupage_site", "qualite.comparaison"]


def moteur():
    from utils.storage import _eng
    return _eng()


def disponible() -> bool:
    try:
        return moteur().dialect.name == "postgresql"
    except Exception:  # noqa: BLE001
        return False


def version(cx) -> int:
    if not cx.execute(text("SELECT to_regclass('public.cible_migration')")).scalar():
        return 0
    return cx.execute(text("SELECT coalesce(max(numero), 0) FROM public.cible_migration")).scalar()


def creee() -> bool:
    if not disponible():
        return False
    with moteur().connect() as cx:
        return version(cx) > 0


def migrer() -> list[int]:
    """Applique les migrations manquantes, toutes ou aucune. Deux appels simultanés s'attendent."""
    faites = []
    with moteur().begin() as cx:
        cx.execute(text("SELECT pg_advisory_xact_lock(:v)"), {"v": VERROU})
        cx.execute(text("CREATE TABLE IF NOT EXISTS public.cible_migration (numero int PRIMARY KEY, fichier text NOT NULL, appliquee_le timestamptz NOT NULL DEFAULT now())"))
        deja = version(cx)
        for f in sorted(DOSSIER.glob("*.sql")):
            n = int(f.name[:3])
            if n > deja:
                cx.exec_driver_sql(f.read_text(encoding="utf-8").replace("%", "%%"))
                cx.execute(text("INSERT INTO public.cible_migration (numero, fichier) VALUES (:n, :f)"), {"n": n, "f": f.name})
                faites.append(n)
    return faites


def tracer(cx, qui: str, action: str, objet: str, avant=None, apres=None) -> None:
    cx.execute(text("INSERT INTO securite.journal (qui, action, objet, avant, apres) VALUES (:q, :a, :o, CAST(:av AS jsonb), CAST(:ap AS jsonb))"),
               {"q": qui or "?", "a": action, "o": objet, "av": None if avant is None else json.dumps(avant, ensure_ascii=False, default=str),
                "ap": None if apres is None else json.dumps(apres, ensure_ascii=False, default=str)})


# ----------------------------------------------------------------------------- sauvegarde
def exporter(cx) -> dict[str, str]:
    """{table: lignes en JSON}, vide si la nouvelle base n'existe pas."""
    if cx.dialect.name != "postgresql" or not version(cx):
        return {}
    return {t: cx.execute(text(f"SELECT coalesce(json_agg(x), '[]')::text FROM {t} x")).scalar() for t in [*TABLES, "securite.journal"]}


def importer(cx, contenu: dict[str, str]) -> int:
    """Remplace le contenu des tables. Le journal de la sauvegarde n'est pas réinjecté : celui de la base reste intact."""
    if cx.dialect.name != "postgresql" or not version(cx):
        return 0
    presentes = [t for t in TABLES if t in contenu]
    for t in reversed(presentes):
        cx.execute(text(f"DELETE FROM {t}"))
    for t in presentes:
        cx.execute(text(f"INSERT INTO {t} SELECT * FROM json_populate_recordset(CAST(NULL AS {t}), CAST(:j AS json))"), {"j": contenu[t]})
        seq = cx.execute(text("SELECT pg_get_serial_sequence(:t, 'id') WHERE EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema || '.' || table_name = :t AND column_name = 'id')"), {"t": t}).scalar()
        if seq:
            cx.execute(text(f"SELECT setval(:s, coalesce((SELECT max(id) FROM {t}), 1), (SELECT count(*) > 0 FROM {t}))"), {"s": seq})
    return len(presentes)
