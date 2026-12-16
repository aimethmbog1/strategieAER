"""Analyse de performance — centrales enregistrées : consulter, charger une autre centrale, écraser les données, supprimer."""
import pandas as pd
import streamlit as st

from utils.tableau import tableau
from utils import pv_perf_ui as U
from utils.auth import peut_modifier
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Centrales enregistrées — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

st.title("🗂️ Centrales enregistrées")
st.caption("Chaque centrale analysée est enregistrée avec son export et sa fiche : on peut la rouvrir à tout moment, "
           "en charger une autre, ou remplacer ses données par un export plus récent.")

cles = U.liste_centrales()
modif = peut_modifier()

# --------------------------------------------------------------------------------------------- liste
if cles:
    lignes = []
    for k in cles:
        d = U.fiche_courante(k)
        v = lambda c, x="": U._v(d, c, x)  # noqa: E731
        lignes.append({"Centrale": U._libelle_centrale(k), "Région": v("region"), "Arrondissement": v("arrondissement"),
                       "Phase": v("phase"), "Tranche": v("tranche"), "Ménages": v("menages"),
                       "Données du": v("res_debut"), "au": v("res_fin"), "Couverture": v("res_couverture"),
                       "PV (kWh/j, 30 j)": v("res_pv_j"), "Consommation (kWh/j, 30 j)": v("res_conso_j"),
                       "Productible (kWh/kWc/j)": v("res_productible"), "Extinction si PV arrêté à 17 h": v("res_extinction"),
                       "Export": v("nom_fichier"), "Déposé le": v("date_depot"), "Par": v("auteur_depot"),
                       "Remplacements": v("remplacements", 0)})
    T = pd.DataFrame(lignes)
    for c in ("Couverture", "PV (kWh/j, 30 j)", "Consommation (kWh/j, 30 j)", "Productible (kWh/kWc/j)", "Ménages", "Remplacements"):
        T[c] = pd.to_numeric(T[c], errors="coerce")
    U.rangee([U.carte("Centrales enregistrées", str(len(T)), "une archive et une fiche par centrale", U.NAVY),
              U.carte("Dernier dépôt", str(T["Déposé le"].replace("", None).dropna().max() or "—"), "", U.BLUE),
              U.carte("Ménages couverts", U.fr(T["Ménages"].sum(), 0) if T["Ménages"].notna().any() else "—", "selon les fiches", U.NAVY),
              U.carte("Fiches incomplètes", str(int((T["Ménages"].fillna(0) <= 0).sum())), "nombre de ménages non saisi", U.AMBER)], 4)
    section_title("Liste des centrales")
    tableau(T, "pvp_bib", "Centrales enregistrées", "AER_centrales_enregistrees", filtres=["Région", "Phase", "Tranche"], recherche=True, hauteur=None,
            unite="centrale(s)", totaux=["Ménages"], config={
        "Couverture": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
        "PV (kWh/j, 30 j)": st.column_config.NumberColumn(format="%.1f"),
        "Consommation (kWh/j, 30 j)": st.column_config.NumberColumn(format="%.1f"),
        "Productible (kWh/kWc/j)": st.column_config.NumberColumn(format="%.2f"),
        "Ménages": st.column_config.NumberColumn(format="%d"), "Remplacements": st.column_config.NumberColumn(format="%d")})
    st.caption("Les indicateurs de la liste sont un résumé enregistré au dépôt (30 derniers jours de l'export). "
               "L'analyse complète est recalculée à l'ouverture de la centrale.")

    # ----------------------------------------------------------------------------------------- actions
    section_title("Actions sur une centrale")
    cur = st.session_state.get("pvp_fichier")
    choix = st.selectbox("Centrale", cles, index=cles.index(cur) if cur in cles else 0, format_func=U._libelle_centrale,
                         key="pvp_bib_sel")
    nom = U._libelle_centrale(choix)
    d = U.fiche_courante(choix)
    a1, a2, a3 = st.tabs(["🔎 Consulter", "🔄 Écraser par un nouvel export", "🗑️ Supprimer"])
    with a1:
        st.markdown(f"Ouvre l'analyse de **{nom}** (export « {U._v(d, 'nom_fichier', '—')} », données du "
                    f"{U._v(d, 'res_debut', '—')} au {U._v(d, 'res_fin', '—')}) dans toutes les pages de la section.")
        c1, c2, c3 = st.columns(3)
        for col, (lib, page) in zip((c1, c2, c3), [("Synthèse et diagnostic", "vues/41_pv_Synthese_et_diagnostic.py"),
                                                   ("Fiche de la centrale", "vues/48_pv_Fiche_de_la_centrale.py"),
                                                   ("Autonomie et extinction", "vues/49_pv_Autonomie_et_extinction.py")]):
            if col.button(f"Ouvrir : {lib}", key=f"pvp_bib_open_{page}", width="stretch", type="primary" if col is c1 else "secondary"):
                st.session_state["pvp_fichier"] = choix
                st.session_state.pop("pvp_memo", None)
                for k in [k for k in st.session_state if k.startswith("pvp_p_")]:
                    del st.session_state[k]
                try:
                    st.switch_page(page)
                except Exception:  # noqa: BLE001
                    st.success(f"{nom} est maintenant la centrale analysée : ouvrez une page de la section dans le menu.")
    with a2:
        st.markdown(f"Remplace l'export enregistré de **{nom}** par un export plus récent de la **même centrale**. "
                    "La fiche (localisation, phase, tranche, ménages, équipements) est conservée.")
        if not modif:
            st.info("Votre profil ne permet pas de modifier les données enregistrées.")
        f = st.file_uploader("Nouvel export SmartLogger (.zip)", type=["zip"], key=f"pvp_bib_up_{U._normaliser(choix)}")
        if f is not None:
            contenu = f.getvalue()
            try:
                exp = U._lire(U.empreinte(contenu), contenu, f.name)
            except ValueError as exc:
                st.error(f"Archive non exploitable : {exc}")
                exp = None
            if exp is not None:
                ancien_d, ancien_f = str(U._v(d, "res_debut", "")), str(U._v(d, "res_fin", ""))
                nv_d, nv_f = f"{exp.debut:%Y-%m-%d}", f"{exp.fin:%Y-%m-%d %H:%M}"
                cmp = pd.DataFrame([{"": "Export enregistré", "Fichier": U._v(d, "nom_fichier", "—"), "Du": ancien_d or "—", "Au": ancien_f or "—"},
                                    {"": "Nouvel export", "Fichier": f.name, "Du": nv_d, "Au": nv_f}])
                st.dataframe(cmp, hide_index=True, width="stretch")
                if ancien_f and nv_f < ancien_f:
                    st.error("Le nouvel export s'arrête avant l'export enregistré : il est plus ancien.")
                if ancien_d and nv_d > ancien_d:
                    st.warning("Le nouvel export commence plus tard : l'historique antérieur au "
                               f"{nv_d} sera perdu (le SmartLogger ne conserve qu'un historique limité). "
                               "Téléchargez d'abord l'ancien export si vous voulez le garder.")
                anc = U.contenu_archive(choix)
                if anc is not None:
                    st.download_button("⬇️ Télécharger l'export actuellement enregistré (sauvegarde)", anc,
                                       f"{U._normaliser(nom).replace(' ', '_')}_{U._v(d, 'nom_fichier', 'export.zip')}", "application/zip")
                ok = st.checkbox(f"Je confirme : écraser les données de performances de {nom}", key="pvp_bib_conf")
                if st.button("Écraser les données", type="primary", disabled=not (ok and modif), key="pvp_bib_go"):
                    with st.spinner("Enregistrement…"):
                        bon = U.enregistrer_centrale(choix, contenu, {}, f.name)
                    st.session_state["pvp_fichier"] = choix
                    st.toast(f"Données de {nom} remplacées." if bon else "Remplacement effectué pour cette session seulement "
                             "(enregistrement en base indisponible).", icon="✅" if bon else "ℹ️")
                    st.rerun()
    with a3:
        st.markdown(f"Supprime **{nom}** (export et fiche). Action définitive.")
        conf = st.text_input("Pour confirmer, saisissez le nom de la centrale", key="pvp_bib_del_conf")
        if st.button("Supprimer la centrale", disabled=not (modif and U._normaliser(conf) == U._normaliser(nom)), key="pvp_bib_del"):
            bon = U.supprimer_centrale(choix)
            st.toast(f"{nom} supprimée." if bon else "Suppression faite pour cette session seulement.", icon="🗑️")
            st.rerun()
else:
    st.info("Aucune centrale enregistrée pour l'instant.")

# --------------------------------------------------------------------------------------------- nouvelle centrale
section_title("➕ Charger une autre centrale")
st.caption("Déposez l'export d'une centrale. Si elle est déjà enregistrée, l'application propose d'écraser ses données.")
U._depot(st, "pvp_depot_bib")
