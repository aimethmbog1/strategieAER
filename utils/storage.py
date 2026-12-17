"""
Stockage durable des registres saisis dans l'application.

Moteur :
  - PostgreSQL (ou toute base SQLAlchemy) si l'adresse est déclarée dans les
    secrets :   [database]  url = "postgresql+psycopg2://user:mdp@hote:5432/aer"
    → recommandé : base hébergée sur le Data Center de l'AER ;
  - sinon, fichier SQLite local `data/aer_registres.sqlite`.
    En local ou sur un serveur de l'AER, ce fichier est durable. Sur Streamlit
    Community Cloud, il est EFFACÉ à chaque redémarrage de l'application :
    la page Administration le signale et propose la sauvegarde complète.

Chaque registre (DataFrame) est stocké sous un nom (ex. « vehicules_register »)
au format JSON « table » de pandas, qui conserve les types (dates, nombres).
Le journal des actions est une table à part.

La sauvegarde / restauration complète (un classeur Excel, une feuille par
registre + le journal) fonctionne quel que soit le moteur.

Cohérence entre pages, onglets du navigateur et utilisateurs (« une seule vérité ») :
  - la base est la SEULE source de vérité ; chaque registre y porte une version (colonne « maj »,
    horodatage à la microseconde, réécrit à chaque enregistrement) ;
  - chaque session garde une copie de travail du registre, revalidée à chaque changement de page
    (compteur « _visite » tenu par Home.py) : si un autre utilisateur, ou un autre onglet, a enregistré
    une version plus récente entre-temps, elle est rechargée — sauf si la session a des modifications
    non enregistrées ;
  - l'enregistrement est conditionnel (« verrou optimiste ») : si la base a changé depuis la lecture,
    rien n'est écrasé ; l'utilisateur choisit entre recharger la version la plus récente ou écraser
    sciemment (action tracée dans le journal).
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

SQLITE_PATH = Path(__file__).resolve().parent.parent / "data" / "aer_registres.sqlite"

# Registres gérés : nom technique → libellé
REGISTRES = {
    "vehicules_register": "Parc automobile — véhicules",
    "vehicules_journal": "Parc automobile — journal d'utilisation",
    "projets_register": "Suivi de projets",
    "revolving_register": "Fonds revolving",
    "personnel_equipes": "Personnel — équipes (après mouvements)",
    "personnel_unassigned": "Personnel — non affecté (après mouvements)",
    "personnel_mouvements": "Personnel — mouvements",
    "personnel_signature": "Personnel — empreinte du classeur source",
    "rh_organisation": "Personnel — organisation (agents, antennes, zones, équipes, affectations)",
    "paie_registre": "Masse salariale — registre de paie",
    "recr_profils": "Masse salariale — profils de recrutement",
    "budget_register": "Suivi budgétaire",
    "charges_personnel": "Charges d'exploitation — personnel (données de rémunération)",
    "charges_missions": "Charges d'exploitation — missions",
    "charges_carburant": "Charges d'exploitation — carburant",
    "charges_marches": "Charges d'exploitation — marchés et bons de commande",
    "charges_autres": "Charges d'exploitation — autres charges",
    "supervision_mesures": "Supervision des centrales — mesures importées",
    "ventes_register": "Recettes — ventes importées",
    "plaidoyer_textes": "Dossier de plaidoyer — textes",
    "plaidoyer_references": "Dossier de plaidoyer — références validées",
    "recharges_datacenter": "Recharges Data Center — données mensuelles",
    "recharges_datacenter_journal": "Recharges Data Center — journal des saisies",
    "tableau_compteurs_classeur": "Tableau de bord des compteurs — classeur (données nominatives)",
    "tableau_compteurs_plan": "Tableau de bord des compteurs — suivi du plan d'action",
    "tableau_compteurs_decisions": "Tableau de bord des compteurs — décisions sur les adresses",
    "qualite_audits": "Qualité des données — audits enregistrés",
    "classeur_principal": "Classeur de données principal (parc solaire, équipes)",
    "compteurs_lots": "Statistiques compteurs — lots Holley déposés",
    "parametres_pages": "Réglages des pages (seuils, phases, objectifs, options, corrections)",
    "maintenance_interventions": "Parc solaire — maintenance (arrêts, dépannages, visites)",
    "gmao_defauts": "GMAO — journal des défauts (journaux de maintenance)",
    "gmao_statuts": "GMAO — état de fonctionnement des centrales",
    "gmao_inspections": "GMAO — inspections",
    "gmao_affectations": "GMAO — affectation site / zone / responsable",
    "gmao_di": "GMAO — demandes d'intervention (DI)",
    "gmao_bi": "GMAO — bons d'intervention (BI)",
    "gmao_plans": "GMAO — gammes de maintenance préventive",
    "gmao_articles": "GMAO — catalogue des articles / pièces",
    "gmao_mouvements": "GMAO — mouvements de stock",
    "gmao_achats": "GMAO — demandes et commandes d'achat",
    "gmao_budget": "GMAO — budget de maintenance",
    "gmao_prestataires": "GMAO — prestataires",
    "gmao_equipements": "GMAO — équipements par centrale",
    "ci_clients": "Clients institutionnels — fiches (MTN, IHS…)",
    "ci_operations": "Clients institutionnels — recharges et achats de compteurs",
    "ci_factures": "Clients institutionnels — factures",
    "ci_paiements": "Clients institutionnels — paiements",
    "fs_centrales": "FusionSolar — centrales connectées",
    "fs_temps_reel": "FusionSolar — relevés temps réel (90 jours)",
    "fs_journalier": "FusionSolar — statistiques journalières",
    "fs_alarmes": "FusionSolar — alarmes",
    "fs_equipements": "FusionSolar — équipements (onduleurs, SmartLogger…)",
    "fs_onduleurs": "FusionSolar — dernier relevé des onduleurs",
    "fs_collectes": "FusionSolar — journal des collectes",
    "fs_correspondance": "FusionSolar — correspondance avec les sites AER",
    "pv_perf_archives": "Analyse de performance — exports SmartLogger (ancien registre commun, migré)",
    "pv_perf_sites": "Analyse de performance — paramètres des centrales analysées",
}


_RACINE = Path(__file__).resolve().parent.parent


def _normaliser_url(url: str) -> str:
    """Neon (et la plupart des hébergeurs) fournissent « postgres://… » ou « postgresql://… » :
    SQLAlchemy a besoin du pilote explicite « postgresql+psycopg2:// ». Le reste (dont
    ?sslmode=require&channel_binding=require) est conservé tel quel."""
    url = url.strip().strip('"').strip("'")
    for prefixe in ("postgres://", "postgresql://"):
        if url.startswith(prefixe):
            return "postgresql+psycopg2://" + url[len(prefixe):]
    return url


def _depuis_fichier_env(cle: str) -> str | None:
    """Lit une variable dans .env.local puis .env à la racine du projet (fichiers écrits par
    `neon env pull` / `neon deploy`, ignorés par git) — utile en exécution locale."""
    for nom in (".env.local", ".env"):
        f = _RACINE / nom
        if f.exists():
            for ligne in f.read_text(encoding="utf-8").splitlines():
                ligne = ligne.strip()
                if ligne.startswith("export "):
                    ligne = ligne[7:]
                if ligne.startswith(cle + "="):
                    return ligne.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def _url() -> str:
    """Adresse de la base, par ordre de priorité :
    1. secrets Streamlit  [database] url = "…"  ;
    2. variable DATABASE_URL (secret Streamlit de premier niveau, variable d'environnement,
       ou fichier .env.local / .env écrit par le CLI Neon) — chaîne « pooled » de Neon ;
    3. à défaut, fichier SQLite local."""
    import os
    try:
        return _normaliser_url(str(st.secrets["database"]["url"]))
    except Exception:  # noqa: BLE001
        pass
    url = os.environ.get("DATABASE_URL")
    if not url:
        try:
            url = str(st.secrets["DATABASE_URL"])
        except Exception:  # noqa: BLE001
            url = None
    url = url or _depuis_fichier_env("DATABASE_URL")
    if url:
        return _normaliser_url(url)
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{SQLITE_PATH}"


def moteur_description() -> str:
    u = _url()
    if u.startswith("sqlite"):
        return "SQLite local (data/aer_registres.sqlite)"
    return "Base de données externe (" + u.split("://", 1)[0].split("+")[0] + ")"


def moteur_ephemere() -> bool:
    """Vrai sur Streamlit Community Cloud sans base externe (fichiers effacés au redémarrage)."""
    return _url().startswith("sqlite") and en_ligne()


def en_ligne() -> bool:
    """Application hébergée (Streamlit Community Cloud), donc joignable par toute personne qui en connaît l'adresse."""
    import os
    return os.environ.get("HOSTNAME", "").startswith("streamlit") or Path("/mount/src").exists()


@st.cache_resource(show_spinner=False)
def _engine(url: str):
    from sqlalchemy import create_engine, text
    eng = create_engine(url, pool_pre_ping=True, pool_recycle=300)
    with eng.begin() as cx:
        cx.execute(text("CREATE TABLE IF NOT EXISTS aer_registres (nom VARCHAR(80) PRIMARY KEY, "
                        "contenu TEXT NOT NULL, maj VARCHAR(32), auteur VARCHAR(80))"))
        cx.execute(text("CREATE TABLE IF NOT EXISTS aer_journal (horodatage VARCHAR(32), utilisateur VARCHAR(80), "
                        "role VARCHAR(20), action VARCHAR(120), detail TEXT)"))
    return eng


def _eng():
    return _engine(_url())


def _vers_json(df: pd.DataFrame) -> str:
    d = df.copy()
    d.columns = [str(c) for c in d.columns]
    d = d.reset_index(drop=True)
    return d.to_json(orient="table", index=False, date_format="iso", force_ascii=False)


def _depuis_json(s: str) -> pd.DataFrame:
    return pd.read_json(io.StringIO(s), orient="table")


_LIBRE = object()  # « pas de version attendue » : écriture inconditionnelle (imports, restauration, fichiers)


def _charger_versionne(nom: str) -> tuple[pd.DataFrame | None, str | None, bool]:
    """(registre, version, lecture réussie). Contenu et version sont lus dans la même requête."""
    try:
        from sqlalchemy import text
        with _eng().connect() as cx:
            row = cx.execute(text("SELECT contenu, maj FROM aer_registres WHERE nom = :n"), {"n": nom}).fetchone()
        return (_depuis_json(row[0]), row[1], True) if row else (None, None, True)
    except Exception as exc:  # noqa: BLE001
        st.session_state["storage_erreur"] = f"Lecture de « {nom} » impossible : {exc}"
        return None, None, False


def charger(nom: str) -> pd.DataFrame | None:
    """Renvoie le registre enregistré, ou None s'il n'existe pas (ou si la base est injoignable)."""
    return _charger_versionne(nom)[0]


@st.cache_data(show_spinner=False, max_entries=60)
def _charger_memo(base: str, nom: str, version: str) -> pd.DataFrame:
    df, _v, ok = _charger_versionne(nom)
    if not ok or df is None:
        raise LookupError(nom)  # un échec n'est pas mémorisé
    return df


def consulter(nom: str) -> pd.DataFrame | None:
    """Comme `charger`, pour l'affichage seulement : le registre n'est relu dans la base que si sa version a changé.
    À ne pas utiliser avant une écriture : la version est celle du début de la visite de page."""
    v = versions().get(nom)
    if not v:
        return charger(nom)
    try:
        return _charger_memo(_url(), nom, v[0])
    except LookupError:
        return charger(nom)


def versions() -> dict[str, tuple[str, str]]:
    """{registre: (version, auteur)} pour tous les registres de la base — une seule requête légère.
    Mémorisé pour la durée d'une visite de page (voir visite_courante)."""
    v = visite_courante()
    cache = st.session_state.get("_versions_base")
    if cache and cache[0] == v:
        return cache[1]
    try:
        from sqlalchemy import text
        with _eng().connect() as cx:
            rows = cx.execute(text("SELECT nom, maj, auteur FROM aer_registres")).fetchall()
        res = {r[0]: (r[1], r[2]) for r in rows}
        st.session_state["_versions_ok"] = True
    except Exception:  # noqa: BLE001
        res = {}
        st.session_state["_versions_ok"] = False  # base injoignable : on garde les copies de session
    st.session_state["_versions_base"] = (v, res)
    return res


def visite_courante() -> int:
    """Numéro de la visite de page en cours (incrémenté par Home.py à chaque changement de page,
    et par le bouton « Actualiser les données »). Les données sont revalidées une fois par visite."""
    return int(st.session_state.get("_visite", 0))


def nouvelle_visite(page_changee: bool = False) -> None:
    st.session_state["_visite"] = visite_courante() + 1
    if page_changee:
        st.session_state["_page_ouverte"] = st.session_state.get("_page_ouverte", 0) + 1


def enregistrer(nom: str, df: pd.DataFrame, detail: str = "", version_attendue=_LIBRE) -> bool:
    """Enregistre le registre et trace l'action dans le journal. Renvoie False en cas d'échec.

    Avec `version_attendue` (version lue par la session, None si le registre n'existait pas), l'écriture
    n'a lieu que si la base n'a pas changé entre-temps ; sinon rien n'est écrit et le conflit est décrit
    dans st.session_state["_conflit_<nom>"] (version, auteur de la version concurrente)."""
    from .auth import utilisateur
    u = utilisateur() or {}
    try:
        from sqlalchemy import text
        maj = datetime.now().isoformat(timespec="microseconds")
        with _eng().begin() as cx:
            if version_attendue is not _LIBRE:
                row = cx.execute(text("SELECT maj, auteur FROM aer_registres WHERE nom = :n"), {"n": nom}).fetchone()
                actuelle = row[0] if row else None
                if actuelle != version_attendue:
                    st.session_state[f"_conflit_{nom}"] = {"version": actuelle, "auteur": row[1] if row else "?"}
                    return False
            cx.execute(text("DELETE FROM aer_registres WHERE nom = :n"), {"n": nom})
            cx.execute(text("INSERT INTO aer_registres (nom, contenu, maj, auteur) VALUES (:n, :c, :m, :a)"),
                       {"n": nom, "c": _vers_json(df), "m": maj, "a": u.get("login", "?")})
        ecrire_journal(u.get("login", "?"), u.get("role", ""), f"Enregistrement — {REGISTRES.get(nom, nom)}",
                       detail or f"{len(df)} ligne(s)")
        st.session_state.pop("storage_erreur", None)
        st.session_state.pop(f"_conflit_{nom}", None)
        if f"_version_{nom}" in st.session_state or nom in st.session_state:
            st.session_state[f"_version_{nom}"] = maj
        cache = st.session_state.get("_versions_base")
        if cache:
            cache[1][nom] = (maj, u.get("login", "?"))
        return True
    except Exception as exc:  # noqa: BLE001
        st.session_state["storage_erreur"] = f"Enregistrement de « {nom} » impossible : {exc}"
        return False


def etat_registres() -> pd.DataFrame:
    try:
        from sqlalchemy import text
        with _eng().connect() as cx:
            rows = cx.execute(text("SELECT nom, maj, auteur, LENGTH(contenu) FROM aer_registres")).fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    connus = {r[0]: r for r in rows}
    lignes = []
    for nom, lib in REGISTRES.items():
        r = connus.get(nom)
        lignes.append({"Registre": lib, "Nom technique": nom, "Dernière mise à jour": r[1] if r else "—",
                       "Par": r[2] if r else "—", "Taille (Ko)": round(r[3] / 1024, 1) if r else 0})
    return pd.DataFrame(lignes)


# ------------------------------------------------------------------ journal
def ecrire_journal(login: str, role: str, action: str, detail: str = "") -> None:
    try:
        from sqlalchemy import text
        with _eng().begin() as cx:
            cx.execute(text("INSERT INTO aer_journal VALUES (:h, :u, :r, :a, :d)"),
                       {"h": datetime.now().isoformat(timespec="seconds"), "u": login, "r": role,
                        "a": action[:120], "d": (detail or "")[:2000]})
    except Exception:  # noqa: BLE001
        pass


def lire_journal(limite: int = 2000) -> pd.DataFrame:
    try:
        from sqlalchemy import text
        with _eng().connect() as cx:
            rows = cx.execute(text("SELECT horodatage, utilisateur, role, action, detail FROM aer_journal "
                                   "ORDER BY horodatage DESC LIMIT :l"), {"l": limite}).fetchall()
        return pd.DataFrame(rows, columns=["Horodatage", "Utilisateur", "Rôle", "Action", "Détail"])
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=["Horodatage", "Utilisateur", "Rôle", "Action", "Détail"])


# ------------------------------------------------------------------ sauvegarde complète
def sauvegarde_complete() -> bytes:
    """Ancien format, remplacé par utils/sauvegarde.py (qui contient aussi le Data Center et les centrales) ; gardé pour relire les anciennes sauvegardes.

    Classeur Excel : une feuille « _index » + une feuille JSON par registre + le journal."""
    buf = io.BytesIO()
    index = []
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for nom in REGISTRES:
            df = charger(nom)
            if df is None:
                continue
            index.append({"nom": nom, "lignes": len(df)})
            # le JSON conserve les types ; il est découpé en morceaux < 32 000 caractères (limite Excel)
            s = _vers_json(df)
            morceaux = [s[i:i + 30000] for i in range(0, len(s), 30000)] or [""]
            pd.DataFrame({"json": morceaux}).to_excel(xw, sheet_name=nom[:31], index=False)
            lisible = df.drop(columns=["b64"]) if "b64" in df.columns else df  # contenu binaire : déjà dans la feuille JSON
            lisible.to_excel(xw, sheet_name=("v_" + nom)[:31], index=False)  # lecture humaine
        pd.DataFrame(index, columns=["nom", "lignes"]).to_excel(xw, sheet_name="_index", index=False)
        lire_journal(100000).to_excel(xw, sheet_name="_journal", index=False)
    return buf.getvalue()


def restaurer(fichier) -> list[str]:
    """Restaure les registres d'une sauvegarde complète. Renvoie la liste des registres restaurés."""
    xls = pd.ExcelFile(fichier)
    if "_index" not in xls.sheet_names:
        raise ValueError("ce fichier n'est pas une sauvegarde complète de l'application (feuille « _index » absente).")
    idx = pd.read_excel(xls, sheet_name="_index")
    if "nom" not in idx.columns or idx.empty:
        raise ValueError("cette sauvegarde ne contient aucun registre : elle a été faite alors qu'aucune donnée "
                         "n'était enregistrée. Il n'y a rien à restaurer.")
    faits = []
    for nom in idx["nom"].astype(str):
        if nom not in REGISTRES or nom[:31] not in xls.sheet_names:
            continue
        s = "".join(pd.read_excel(xls, sheet_name=nom[:31])["json"].fillna("").astype(str))
        df = _depuis_json(s)
        if enregistrer(nom, df, f"restauration depuis sauvegarde — {len(df)} ligne(s)"):
            for k in (nom, f"_empreinte_{nom}", f"_version_{nom}", f"_vu_{nom}", f"_conflit_{nom}"):
                st.session_state.pop(k, None)
            faits.append(nom)
    return faits


# ------------------------------------------------------------------ fichiers déposés (contenu binaire)
# Un registre « fichiers » est un DataFrame : une ligne par fichier (nom, contenu en base64, date, auteur).
def charger_fichiers(nom: str) -> list[dict]:
    """Fichiers enregistrés sous `nom` : [{"fichier": str, "contenu": bytes, "maj": str}, …] (liste vide sinon)."""
    import base64
    df = charger(nom)
    if df is None or df.empty or "b64" not in df.columns:
        return []
    return [{"fichier": str(r["fichier"]), "contenu": base64.b64decode(str(r["b64"])), "maj": str(r.get("maj", ""))}
            for _, r in df.iterrows()]


def enregistrer_fichiers(nom: str, fichiers: list[dict], detail: str = "") -> bool:
    """Remplace le registre `nom` par la liste de fichiers donnée ({"fichier", "contenu"[, "maj"]})."""
    import base64
    from .auth import peut_modifier
    if not peut_modifier():
        return False
    maj = datetime.now().isoformat(timespec="seconds")
    df = pd.DataFrame([{"fichier": f["fichier"], "b64": base64.b64encode(f["contenu"]).decode("ascii"),
                        "taille": len(f["contenu"]), "maj": f.get("maj") or maj} for f in fichiers],
                      columns=["fichier", "b64", "taille", "maj"])
    return enregistrer(nom, df, detail or f"{len(fichiers)} fichier(s)")


# ------------------------------------------------------------------ aide aux registres de session
def _libelle(nom: str) -> str:
    return REGISTRES.get(nom, nom)


def _modifie_localement(nom: str) -> bool:
    """La copie de session diffère-t-elle de ce qui a été lu ou enregistré (modification non enregistrée) ?"""
    return nom in st.session_state and _empreinte(st.session_state[nom]) != st.session_state.get(f"_empreinte_{nom}")


def _recharger(nom: str, defaut_factory) -> bool:
    """Remplace la copie de session par la version de la base. Faux si la base est injoignable."""
    df, version, ok = _charger_versionne(nom)
    if not ok and nom in st.session_state:
        return False
    df = df if df is not None else defaut_factory()
    # Le registre est retiré d'abord et reposé en dernier : si un clic interrompt le script entre les deux, il est simplement relu.
    # Il n'est donc jamais présent sans sa version, qui protège des modifications simultanées.
    st.session_state.pop(nom, None)
    for k in (f"_editeur_{nom}", f"_conflit_{nom}", f"_en_attente_{nom}"):
        st.session_state.pop(k, None)
    st.session_state[f"_empreinte_{nom}"] = _empreinte(df)
    st.session_state[f"_version_{nom}"] = version
    st.session_state[f"_vu_{nom}"] = visite_courante()
    st.session_state[nom] = df
    return True


def _afficher_conflit(nom: str, defaut_factory) -> None:
    """Bandeau de conflit : la base a été modifiée par quelqu'un d'autre depuis la lecture."""
    c = st.session_state.get(f"_conflit_{nom}")
    if not c:
        return
    quand = str(c.get("version") or "")[:16].replace("T", " à ")
    st.error(f"⚠️ **{_libelle(nom)}** a été modifié par **{c.get('auteur') or '?'}** ({quand or 'date inconnue'}) "
             "pendant que vous travailliez. Vos dernières modifications n'ont **pas** été enregistrées, pour ne pas "
             "effacer les siennes.")
    c1, c2 = st.columns(2)
    if c1.button("🔄 Charger la version la plus récente (abandonner mes modifications)", key=f"_cf_recharger_{nom}"):
        _recharger(nom, defaut_factory)
        st.rerun()
    if c2.button("⚠️ Enregistrer quand même (remplace sa version)", key=f"_cf_forcer_{nom}"):
        df = st.session_state.get(f"_en_attente_{nom}", st.session_state.get(nom))
        if df is not None and enregistrer(nom, df, "enregistrement forcé après conflit de version"):
            st.session_state[nom] = df
            st.session_state[f"_empreinte_{nom}"] = _empreinte(df)
            st.session_state.pop(f"_en_attente_{nom}", None)
            st.rerun()


def session_ou_stockage(nom: str, defaut_factory):
    """Copie de travail du registre pour la session.

    Premier appel : lecture dans la base (ou valeur par défaut). Ensuite, une fois par visite de page,
    la version de la base est comparée à celle de la session : si quelqu'un a enregistré entre-temps,
    la copie est rechargée (sauf modifications locales non enregistrées ou conflit en cours)."""
    if nom not in st.session_state:
        _recharger(nom, defaut_factory)
        return st.session_state[nom]
    # Retour sur une page dont l'éditeur a enregistré : l'éditeur repart à neuf, il doit donc partir de ce qui a été enregistré.
    edite = st.session_state.get(f"_editeur_{nom}")
    if edite and edite[0] != st.session_state.get("_page_ouverte", 0):
        st.session_state.pop(f"_editeur_{nom}")
        st.session_state[nom] = edite[1]
    if st.session_state.get(f"_vu_{nom}") != visite_courante():
        st.session_state[f"_vu_{nom}"] = visite_courante()
        base = versions().get(nom)
        if (base and base[0] != st.session_state.get(f"_version_{nom}")
                and not st.session_state.get(f"_conflit_{nom}") and not _modifie_localement(nom)):
            if _recharger(nom, defaut_factory):
                st.toast(f"🔄 {_libelle(nom)} : version plus récente chargée (enregistrée par {base[1] or '?'}).")
    _afficher_conflit(nom, defaut_factory)
    return st.session_state[nom]


def _version_attendue(nom: str):
    """Version lue par la session (verrou optimiste) ; _LIBRE si le registre n'a pas été lu via la session."""
    return st.session_state[f"_version_{nom}"] if f"_version_{nom}" in st.session_state else _LIBRE


def _empreinte(df) -> str:
    import hashlib
    try:
        return hashlib.sha1(_vers_json(df).encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001
        return ""


def mettre_a_jour(nom: str, df: pd.DataFrame, detail: str = "") -> bool:
    """Met à jour le registre de session et l'enregistre durablement — uniquement s'il a réellement
    changé (les pages rappellent cette fonction à chaque réexécution), si le rôle le permet et si la
    base n'a pas été modifiée par quelqu'un d'autre depuis la lecture (sinon : bandeau de conflit)."""
    from .auth import peut_modifier
    e = _empreinte(df)
    if e and st.session_state.get(f"_empreinte_{nom}") == e:
        st.session_state[nom] = df
        return True
    if not peut_modifier():
        st.warning("🔒 Votre profil est en consultation seule : la modification n'a pas été enregistrée.")
        return False
    st.session_state[nom] = df
    if st.session_state.get(f"_conflit_{nom}"):
        st.session_state[f"_en_attente_{nom}"] = df
        return False
    ok = enregistrer(nom, df, detail, version_attendue=_version_attendue(nom))
    if ok:
        st.session_state[f"_empreinte_{nom}"] = e
    elif st.session_state.get(f"_conflit_{nom}"):
        st.session_state[f"_en_attente_{nom}"] = df
        st.error(f"⚠️ Enregistrement refusé : **{_libelle(nom)}** a été modifié par quelqu'un d'autre depuis "
                 "votre lecture. Choisissez en haut de la page : recharger sa version ou enregistrer quand même.")
    else:
        st.warning("⚠️ Modification appliquée pour cette session, mais non enregistrée durablement : "
                   + st.session_state.get("storage_erreur", ""))
    return ok


def enregistrer_si_change(nom: str, df: pd.DataFrame) -> None:
    """Enregistre durablement la sortie d'un éditeur SANS la réinjecter dans la session
    (évite que Streamlit ré-applique les ajouts de lignes de l'éditeur sur ses propres résultats)."""
    from .auth import peut_modifier
    e = _empreinte(df)
    if not e or st.session_state.get(f"_empreinte_{nom}") == e or not peut_modifier():
        return
    if st.session_state.get(f"_conflit_{nom}"):
        st.session_state[f"_en_attente_{nom}"] = df
        return
    if enregistrer(nom, df, version_attendue=_version_attendue(nom)):
        st.session_state[f"_empreinte_{nom}"] = e
        st.session_state[f"_editeur_{nom}"] = (st.session_state.get("_page_ouverte", 0), df)
    elif st.session_state.get(f"_conflit_{nom}"):
        st.session_state[f"_en_attente_{nom}"] = df
        st.error(f"⚠️ Enregistrement refusé : **{_libelle(nom)}** a été modifié par quelqu'un d'autre depuis "
                 "votre lecture. Rechargez la page pour choisir : recharger sa version ou enregistrer quand même.")


def registre_a_change(nom: str, version_vue: str | None) -> bool:
    """Pour les caches dérivés (tables GMAO, classeur principal, lots déposés) : la base porte-t-elle une
    version de `nom` différente de celle à partir de laquelle le cache a été construit ?"""
    base = versions().get(nom)
    if not st.session_state.get("_versions_ok", False):
        return False  # versions inconnues (base injoignable) : ne jamais jeter une copie de session à l'aveugle
    return (base[0] if base else None) != version_vue


def version_base(nom: str) -> str | None:
    base = versions().get(nom)
    return base[0] if base else None
