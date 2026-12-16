"""Qualité et sources des données : statut et date de chaque chiffre, contrôles automatiques, audits."""
import hashlib

import pandas as pd
import streamlit as st

from utils import organisation as O
from utils import qualite as Q
from utils.auth import auth_desactivee, peut_modifier, role, utilisateur
from utils.fichiers import COMPTEURS, RACINE, fichier_de_travail
from utils.loader import get_data
from utils.parametres import valeur
from utils.recharges import COLONNES_BASE, enrichir, lire_classeur_recharges
from utils.storage import charger
from utils.tableau import tableau
from utils.tableau_compteurs import lire_classeur
from utils.ui import PAGE_ICON, inject_base_style, kpi_row, render_sidebar_footer, section_title

st.set_page_config(page_title="Qualité et sources — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()
data = get_data(brut=True)
if data is None or data.sites is None or data.sites.empty:
    st.stop()

st.title("✅ Qualité et sources des données")
st.caption("D'où vient chaque chiffre, de quand il date, comment il est obtenu et ce qui reste à vérifier.")


@st.cache_data(show_spinner=False, max_entries=2)
def _compteurs(cle: str, _contenu: bytes):
    return lire_classeur(_contenu)


def _recharges():
    r = charger("recharges_datacenter")
    f = RACINE / "data" / "recharges_datacenter.xlsx"
    if (r is None or r.empty) and f.exists():
        r = lire_classeur_recharges(f.read_bytes())
    return None if r is None or r.empty else enrichir(r[[c for c in COLONNES_BASE if c in r.columns]])


contenu, _ = fichier_de_travail(COMPTEURS)
with st.spinner("Contrôle des données…"):
    cl = _compteurs(hashlib.sha1(contenu).hexdigest(), contenu) if contenu else None
    controles, details = Q.controler(data, cl, _recharges(), float(valeur("recettes", "parc", 8600) or 0), O.lire(data.equipes_rows, data.unassigned))
ind = Q.tableau_indicateurs()
a_verifier = int((controles["Résultat"] == Q.ALERTE).sum())
kpi_row([("Contrôles conformes", f"{int((controles['Résultat'] == Q.OK).sum())} / {len(controles)}", None), ("Points à vérifier", str(a_verifier), None),
         ("Chiffres suivis", str(len(ind)), None), ("Chiffres audités", f"{int((ind['Audit'] == 'Audité').sum())} / {len(ind)}", None)])

t1, t2, t3 = st.tabs(["🔎 Contrôles automatiques", "🏷️ Statut des chiffres", "🖊️ Audits"], key="qual_onglet", on_change="rerun")
with t1:
    st.caption("Recalculés à chaque ouverture sur les données en cours. L'application signale, elle ne corrige rien toute seule.")
    ordre = controles["Résultat"].map({Q.ALERTE: 0, Q.INFO: 1, Q.OK: 2})
    alertes = controles[ordre == 0]
    if len(alertes):
        st.markdown("\n".join(f"- ⚠️ **{r['Contrôle']}** ({r['Domaine']}) : {r['Constat']}" for _, r in alertes.iterrows()))
    controles = controles.assign(_o=ordre).sort_values("_o", kind="stable").drop(columns="_o")
    st.dataframe(controles, width="stretch", hide_index=True, height=38 + 35 * len(controles), column_config={"Constat": st.column_config.TextColumn(width="large")})
    if details:
        section_title("LISTES À CORRIGER")
        quoi = st.selectbox("Contrôle", list(details), key="qual_quoi")
        tableau(details[quoi], f"qual_{list(details).index(quoi)}", quoi, "AER_controle_qualite", unite="ligne(s)", recherche=True)
with t2:
    st.markdown(f":green-badge[{Q.MESURE}] relevé, compté ou enregistré · :orange-badge[{Q.ESTIME}] calculé avec au moins une hypothèse · "
                f":violet-badge[{Q.SIMULE}] projection · :blue-badge[Audité] validation signée, sur une version précise des données")
    tableau(ind, "qual_ind", "Statut des chiffres", "AER_statut_des_chiffres", filtres=["Statut", "Audit"], unite="chiffre(s)", hauteur=480,
            config={"Dernière mise à jour": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm", help="Vide : données livrées avec l'application, jamais remplacées en ligne.")})
with t3:
    st.caption("Enregistrez ici qu'une personne a vérifié un chiffre, avec la référence du document. Si les données changent ensuite, l'audit passe à « À refaire ».")
    droit = peut_modifier() and (auth_desactivee() or role() in {"admin", "direction"})
    if not droit:
        st.info("🔒 Seules l'administration et la direction peuvent enregistrer un audit.")
    with st.form("qual_audit", clear_on_submit=False):
        c1, c2, c3 = st.columns([1.5, 1, 1.6])
        cle = c1.selectbox("Chiffre vérifié", list(Q.CATALOGUE), format_func=lambda k: Q.CATALOGUE[k][0], key="qual_a_cle")
        par = c2.text_input("Vérifié par *", (utilisateur() or {}).get("nom", ""), key="qual_a_par")
        ref = c3.text_input("Référence du document *", key="qual_a_ref")
        if st.form_submit_button("🖊️ Enregistrer l'audit", type="primary", disabled=not droit):
            err = Q.signer(cle, par, ref)
            if err:
                st.error(err)
            else:
                st.rerun()
    a = Q.audits()
    if a.empty:
        st.info("Aucun audit enregistré.")
    else:
        v = a.iloc[::-1].assign(Chiffre=lambda x: x["indicateur"].map(lambda k: Q.CATALOGUE[k][0] if k in Q.CATALOGUE else k), État=lambda x: [
            "Valable" if k in Q.CATALOGUE and e == Q.etat_source(k) else "À refaire" for k, e in zip(x["indicateur"], x["etat_source"])])
        st.dataframe(v.rename(columns={"par": "Vérifié par", "le": "Le", "reference": "Référence"})[["Chiffre", "Le", "Vérifié par", "Référence", "État"]], width="stretch", hide_index=True)

render_sidebar_footer(data.generated_on)
