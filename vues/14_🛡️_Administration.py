from pathlib import Path

import pandas as pd
import streamlit as st

from utils import fichiers, sauvegarde
from utils.tableau import decrire, tableau
from utils.auth import ROLES, _comptes, require_role, zone_protegee
from utils.loader import get_data
from utils.storage import (
    etat_registres, lire_journal, moteur_description, moteur_ephemere, nouvelle_visite, restaurer,
)
from utils.ui import PAGE_ICON, inject_base_style, section_title, kpi_row, render_sidebar_footer

st.set_page_config(page_title="Administration — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()
require_role({"admin"}, "l'administration")
data = get_data()

st.title("🛡️ Administration")
st.caption("Stockage des registres, sauvegardes, comptes et journal des actions.")

section_title("STOCKAGE DES DONNÉES SAISIES")
etat = etat_registres()
kpi_row([
    ("Moteur de stockage", moteur_description(), None),
    ("Registres enregistrés", f"{(etat['Dernière mise à jour'] != '—').sum()} / {len(etat)}", None),
    ("Volume total", f"{etat['Taille (Ko)'].sum():,.1f} Ko".replace(",", " "), None),
])
if moteur_ephemere():
    st.error("⚠️ Hébergement Streamlit Community Cloud sans base externe : les registres sont effacés à chaque "
             "redémarrage de l'application. Téléchargez une sauvegarde complète après chaque séance de saisie, "
             "ou déclarez une base PostgreSQL dans les secrets (`[database] url = \"postgresql+psycopg2://…\"`), "
             "idéalement hébergée sur le Data Center de l'AER.")
st.dataframe(etat, width="stretch", hide_index=True)

section_title("SAUVEGARDE ET RESTAURATION")
st.caption("La sauvegarde contient tous les registres, les fichiers déposés, les archives des centrales, le Data Center et le journal. Elle contient des **données "
           "personnelles** : gardez-la dans un endroit protégé, hors de cette application.")
if zone_protegee("Sauvegarde et restauration"):
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Sauvegarde complète**")
        if st.button("Préparer la sauvegarde", width="stretch", type="primary"):
            with st.spinner("Lecture de toute la base…"):
                z = sauvegarde.creer()
                n = len(sauvegarde.examiner(z)["entrees"])  # relue et vérifiée avant d'être proposée
            st.session_state["admin_sauvegarde"] = (z, f"{pd.Timestamp.now(tz='Africa/Douala'):%Y%m%d_%H%M}", n)
        if st.session_state.get("admin_sauvegarde"):
            z, quand, n = st.session_state["admin_sauvegarde"]
            st.download_button("⬇️ Télécharger la sauvegarde", z, f"sauvegarde_aer_{quand}.zip", "application/zip", width="stretch")
            st.caption(f"{n} éléments relus et vérifiés · {len(z) / 1e6:.1f}".replace(".", ",") + " Mo")
    with c2:
        st.markdown("**Restauration**")
        f = st.file_uploader("Sauvegarde (.zip ; les anciennes sauvegardes .xlsx sont acceptées)", type=["zip", "xlsx"], key="admin_restore", max_upload_size=500)
        if f is not None:
            try:
                man = sauvegarde.examiner(f.getvalue()) if f.name.lower().endswith(".zip") else None
                if man:
                    st.success(f"Sauvegarde du {pd.Timestamp(man['cree_le']):%d/%m/%Y à %H:%M}, intacte.")
                    with st.expander("Voir son contenu"):
                        st.dataframe(sauvegarde.contenu_lisible(man), width="stretch", hide_index=True)
                    k1, k2 = st.columns(2)
                    r_reg, r_dc = k1.checkbox("Registres et fichiers", True, key="adm_r_reg"), k2.checkbox("Data Center", True, key="adm_r_dc")
                else:
                    r_reg = r_dc = True
                    st.warning("Ancien format : il ne contient ni le Data Center, ni les archives des centrales, ni le suivi des compteurs.")
                st.warning("Les données actuelles seront remplacées. Préparez et téléchargez d'abord une sauvegarde de l'état actuel.")
                sur = st.checkbox("J'ai sauvegardé l'état actuel et je veux le remplacer", key="adm_r_ok")
                if st.button("Restaurer cette sauvegarde", width="stretch", disabled=not (sur and (r_reg or r_dc))):
                    if man:
                        faits = sauvegarde.restaurer(f.getvalue(), r_reg, r_dc)
                        st.success(f"{faits['registres']} registre(s) et {faits['tables']} table(s) du Data Center restaurés.")
                    else:
                        st.success(f"{len(restaurer(f))} registre(s) restauré(s).")
            except Exception as exc:  # noqa: BLE001
                st.error(f"Restauration impossible, la base n'a pas été modifiée : {exc}" if f.name.lower().endswith(".zip") else f"Restauration impossible : {exc}")

section_title("FICHIERS CONTENANT DES DONNÉES PERSONNELLES")
st.caption("Ces fichiers sont livrés avec le code de l'application : toute personne qui a accès au code peut les lire. Copiez-les dans la base ; "
           "ils pourront ensuite être retirés du code sans que les pages cessent de fonctionner.")
for nom, (chemin, lib, perso) in fichiers.NOMINATIFS.items():
    e = fichiers.emplacement(nom)
    c1, c2, c3 = st.columns([1.6, 2.2, 1.2], vertical_alignment="center")
    c1.markdown(f"**{lib}**  \n{perso}")
    c2.markdown(("✅ Dans la base" if e["base"] else "❌ Pas dans la base") + " · " + ("⚠️ encore dans le code" if e["code"] else "✅ absent du code") + f"  \n`{chemin}`")
    if not e["base"] and e["code"] and c3.button("Copier dans la base", key=f"adm_cp_{nom}", width="stretch", disabled=moteur_ephemere()):
        with st.spinner("Copie et vérification…"):
            err = fichiers.copier_dans_la_base(nom)
        if err:
            st.error(err)
        else:
            nouvelle_visite()
            st.rerun()
if all(fichiers.emplacement(n)["base"] for n in fichiers.NOMINATIFS) and any(fichiers.emplacement(n)["code"] for n in fichiers.NOMINATIFS):
    st.info("Tout est dans la base. Après une sauvegarde téléchargée, les fichiers peuvent être retirés du code. Les retirer ne suffit pas : ils restent lisibles "
            "dans l'historique du dépôt jusqu'à sa réécriture. Rendez donc le dépôt privé sans attendre.")

section_title("COMPTES DÉCLARÉS")
comptes = _comptes()
if comptes:
    st.dataframe(pd.DataFrame([{"Identifiant": k, "Nom": v.get("nom", ""), "Rôle": ROLES.get(v.get("role"), v.get("role"))}
                               for k, v in comptes.items()]), width="stretch", hide_index=True)
else:
    st.info("Aucun compte déclaré dans les secrets (session de développement).")
st.caption("Les comptes se gèrent dans les secrets Streamlit (Manage app → Settings → Secrets). Empreinte d'un "
           "nouveau mot de passe : `python scripts/generer_mot_de_passe.py`. Rôles : "
           + ", ".join(f"`{k}` ({v})" for k, v in ROLES.items()) + ".")

section_title("JOURNAL DES ACTIONS")
j = lire_journal()
c1, c2, c3 = st.columns(3)
fu = c1.multiselect("Utilisateur", sorted(j["Utilisateur"].dropna().unique()))
fa = c2.text_input("Action contient")
periode = c3.selectbox("Période", ["Tout", "Aujourd'hui", "7 derniers jours", "30 derniers jours"])
v = j.copy()
if fu:
    v = v[v["Utilisateur"].isin(fu)]
if fa:
    v = v[v["Action"].str.contains(fa, case=False, na=False)]
if periode != "Tout" and not v.empty:
    jours = {"Aujourd'hui": 0, "7 derniers jours": 7, "30 derniers jours": 30}[periode]
    seuil = (pd.Timestamp.now().normalize() - pd.Timedelta(days=jours)).isoformat()
    v = v[v["Horodatage"] >= seuil]
tableau(v, "adm_journal", "Journal des actions", "AER_journal", unite="action(s)", classement="du plus récent au plus ancien",
        deja=decrire({"Utilisateur": fu, "Action contient": fa, "Période": "" if periode == "Tout" else periode}))

with st.expander("📘 Procédure d'exploitation (sauvegarde, mise à jour, incidents)"):
    st.markdown((Path(__file__).resolve().parent.parent / "PROCEDURE_EXPLOITATION.md").read_text(encoding="utf-8"))

render_sidebar_footer(data.generated_on if data else "")
