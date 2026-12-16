"""Chargement du classeur, partagé par toutes les pages via st.session_state."""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from .data import AERData, load_workbook_data

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data.xlsx"


def _referentiel(data: AERData | None) -> AERData | None:
    """Applique l'organisation publiée, si elle est en vigueur (utils/referentiel.py). Le résultat est gardé tant que rien n'a changé."""
    if data is None or data.sites is None or data.sites.empty:
        return data
    from . import organisation as O, referentiel as R
    from .storage import _empreinte
    try:
        e = O.lire(data.equipes_rows, data.unassigned)
        v = R.version_a(e)
        if not v or v["source"] == R.CLASSEUR:
            return data
        cle = (st.session_state.get("_classeur_lu"), len(data.sites), v["id"], _empreinte(O.vers_table(e)))
        garde = st.session_state.get("_referentiel_applique")
        if not garde or garde[0] != cle:
            garde = (cle, R.appliquer(data, e, v))
            st.session_state["_referentiel_applique"] = garde
        return R.copie(garde[1])  # une page qui modifie ses tableaux ne doit pas altérer la copie gardée
    except Exception as exc:  # noqa: BLE001
        st.warning(f"⚠️ L'organisation publiée n'a pas pu être appliquée : cette page montre celle du classeur ({exc}).")
        return data


def sites_en_vigueur():
    """Sites du classeur avec leur antenne en vigueur, pour les pages qui n'affichent pas le choix du classeur. None si indisponible."""
    from .storage import charger_fichiers
    try:
        contenu = st.session_state.get("file_bytes")
        if contenu is None:
            f = charger_fichiers("classeur_principal")
            contenu = f[0]["contenu"] if f else DEFAULT_PATH.read_bytes()
        brut = load_workbook_data(contenu)
        data = _referentiel(brut)
        return None if data is brut else data.sites  # None : rien n'est publié, chaque page garde ses propres antennes
    except Exception:  # noqa: BLE001
        return None


def antennes_publiees(d, cible: str, **colonnes):
    """Réécrit la colonne d'antenne d'une liste de sites propre à une page (voir referentiel.remplacer_antennes) ; sans version publiée, rien ne change."""
    from .referentiel import remplacer_antennes
    sites = sites_en_vigueur()
    return d if sites is None or d is None or d.empty else remplacer_antennes(d, cible, sites, **colonnes)


def get_data(brut: bool = False) -> AERData | None:
    """Données de l'application, avec l'organisation des antennes en vigueur ; `brut` : telles que dans le classeur."""
    data = _lire()
    return data if brut else _referentiel(data)


def _lire() -> AERData | None:
    """Renvoie les données déjà chargées (session_state), ou tente de charger
    le fichier fourni par défaut avec l'application. Affiche l'uploader dans
    la barre latérale sur chaque page pour permettre de changer de fichier
    à tout moment."""
    with st.sidebar:
        st.markdown("### 📁 Source des données")
        uploaded = st.file_uploader(
            "Charger un autre classeur (.xlsx)", type=["xlsx"], key="uploader_global"
        )

    from .storage import charger_fichiers, enregistrer_fichiers, registre_a_change, version_base

    # Un autre utilisateur a déposé un nouveau classeur depuis la lecture : on oublie la copie de session.
    if (uploaded is None and "file_bytes" in st.session_state
            and st.session_state.get("file_source", "").startswith(("base de données", "classeur par défaut", "enregistré dans la base"))
            and registre_a_change("classeur_principal", st.session_state.get("_version_classeur_principal"))
            and version_base("classeur_principal")):
        for k in ("file_bytes", "file_name", "file_source", "_classeur_lu"):
            st.session_state.pop(k, None)
        st.toast("🔄 Un nouveau classeur principal a été déposé : il est maintenant utilisé.")

    if uploaded is not None:
        file_bytes = uploaded.getvalue()
        nouveau = (uploaded.name, len(file_bytes)) != (st.session_state.get("file_name"), len(st.session_state.get("file_bytes", b"")))
        st.session_state["file_bytes"] = file_bytes
        st.session_state["file_name"] = uploaded.name
        if nouveau:
            # Classeur partagé : enregistré dans la base pour toutes les sessions et tous les utilisateurs.
            if enregistrer_fichiers("classeur_principal", [{"fichier": uploaded.name, "contenu": file_bytes}],
                                    f"classeur principal remplacé : {uploaded.name}"):
                st.session_state["_version_classeur_principal"] = version_base("classeur_principal")
                st.session_state["file_source"] = "enregistré dans la base"
                st.toast(f"{uploaded.name} enregistré dans la base de données", icon="💾")
            else:
                st.session_state["file_source"] = "session uniquement (non enregistré)"
    elif "file_bytes" not in st.session_state:
        enregistres = charger_fichiers("classeur_principal")
        st.session_state["_version_classeur_principal"] = version_base("classeur_principal")
        if enregistres:
            st.session_state["file_bytes"] = enregistres[0]["contenu"]
            st.session_state["file_name"] = enregistres[0]["fichier"]
            st.session_state["file_source"] = f"base de données (déposé le {enregistres[0]['maj'][:10]})"
        elif DEFAULT_PATH.exists():
            st.session_state["file_bytes"] = DEFAULT_PATH.read_bytes()
            st.session_state["file_name"] = DEFAULT_PATH.name
            st.session_state["file_source"] = "classeur par défaut de l'application"
        else:
            st.sidebar.warning("Aucun fichier chargé pour le moment.")
            return None

    with st.sidebar:
        st.caption(f"Fichier actif : **{st.session_state.get('file_name', '—')}** — "
                   f"{st.session_state.get('file_source', '')}")

    try:
        contenu = st.session_state["file_bytes"]
        signature = (st.session_state.get("file_name"), len(contenu))
        if st.session_state.get("_classeur_lu") == signature:
            return load_workbook_data(contenu)  # déjà en cache : pas de barre
        from .ui import BarreChargement
        with BarreChargement("Lecture du classeur de données…", total=2) as barre:
            barre.etape("Ouverture du classeur")
            data = load_workbook_data(contenu)
            barre.etape("Classeur chargé")
        st.session_state["_classeur_lu"] = signature
        return data
    except Exception as exc:  # noqa: BLE001
        st.error(f"Impossible de lire ce classeur : {exc}")
        return None
