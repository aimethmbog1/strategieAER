"""Analyse de performance — import de l'export SmartLogger et qualité des données."""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Import et qualité des données — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Import et qualité des données",
                 "Ce que contient l'export, ce qui manque, et si les chiffres sont cohérents entre eux — avant toute analyse.",
                 "🧪")
if ctx is None:
    st.stop()
exp, H = ctx.exp, ctx.H

q = ctx.memo("qualite", P.qualite, H)
cb = ctx.memo("controles", P.controles_bilan, H)
ca = ctx.memo("coherence", P.coherence_agregats, exp)
n_ok = int(cb["verdict"].str.startswith("conforme").sum()) if len(cb) else 0
U.rangee([
    U.carte("Fichiers lus", str(len(exp.fichiers)), f"{len(exp.appareils)} appareil(s) détecté(s)"),
    U.carte("Heures attendues", U.fr(q["heures_attendues"], 0), "grille horaire continue de la période"),
    U.carte("Couverture", U.pct(q["couverture"]), f"{U.fr(q['heures_attendues'] - q['heures_presentes'], 0)} h sans aucune donnée",
            U.GREEN if q["couverture"] >= 0.98 else (U.AMBER if q["couverture"] >= 0.9 else U.RED)),
    U.carte("Interruptions", str(len(q["trous"])), "plus longue : " + (U.fr(q["trous"]["duree_h"].max(), 0, "h") if len(q["trous"]) else "—")),
    U.carte("Contrôles physiques", f"{n_ok} / {len(cb)}", "bilans conformes", U.GREEN if n_ok == len(cb) else U.AMBER),
    U.carte("Agrégats concordants", U.pct((ca["concordantes"].sum() / ca["comparaisons"].sum()) if len(ca) else None),
            "jour / mois / année vs horaire"),
], 6)

for a in exp.avertissements:
    st.info(a)

t1, t2, t3, t4, t5 = st.tabs(["🗂️ Contenu de l'export", "🧭 Architecture détectée", "📶 Couverture et trous",
                              "⚖️ Contrôles de cohérence", "🔒 Boîte noire"])

with t1:
    section_title("Fichiers de l'archive")
    f = exp.fichiers.copy()
    st.dataframe(f, hide_index=True, width="stretch",
                 column_config={"taille_ko": st.column_config.NumberColumn("Taille (Ko)", format="%.1f"),
                                "lignes": st.column_config.NumberColumn("Lignes", format="localized")})
    section_title("Appareils et signaux")
    ap = exp.appareils.copy()
    if len(ap):
        ap["type"] = ap["type"].map({"onduleur": "Onduleur PV", "pcs": "PCS (convertisseur batterie)", "ess": "Stockage (ESS)",
                                     "logger": "SmartLogger", "compteur": "Compteur", "autre": "Autre"})
        st.dataframe(ap, hide_index=True, width="stretch",
                     column_config={"premiere": st.column_config.DatetimeColumn("Première donnée", format="DD/MM/YYYY HH:mm"),
                                    "derniere": st.column_config.DatetimeColumn("Dernière donnée", format="DD/MM/YYYY HH:mm")})
    section_title("Lecture des fichiers de performances")
    sl = pd.DataFrame(exp.stats_lecture).T.rename(columns={
        "lignes": "lignes", "sans_donnee": "« Aucune donnée »", "dates_invalides": "dates illisibles",
        "doublons": "doublons (même heure, appareil, signal)", "doublons_divergents": "doublons à valeurs différentes"})
    st.dataframe(sl, width="stretch")
    U.note("Le SmartLogger écrit parfois deux lignes pour la même heure (une valeur et « Aucune donnée ») : la valeur "
           "numérique est retenue. Si deux valeurs différentes coexistent, la plus grande est retenue et le cas est compté ci-dessus.")

with t2:
    section_title("Architecture électrique reconstituée à partir des signaux")
    d = exp.disponibles

    def boite(x, y, texte, ok, nature):
        return dict(x=x, y=y, text=f"<b>{texte}</b><br><span style='font-size:11px'>{nature if ok else 'non disponible'}</span>",
                    showarrow=False, bgcolor="#E6F2E7" if ok and nature == "mesuré" else ("#E3ECF8" if ok else "#ECECEC"),
                    bordercolor="#9AA5B1", borderwidth=1, borderpad=8, font=dict(size=13, color="#0F1F33"))
    ann = [boite(0.08, 0.75, "Champ PV (DC)", False, "mesuré"), boite(0.30, 0.75, "Onduleur(s) PV", d.get("pv"), "mesuré"),
           boite(0.55, 0.50, "Bus AC 400 V", True, "nœud"), boite(0.80, 0.75, "Usagers (consommation)", d.get("conso"), "calculé"),
           boite(0.55, 0.15, "PCS (onduleur batterie)", d.get("pcs_in") or d.get("pcs_out"), "mesuré"),
           boite(0.85, 0.15, "Batterie (ESS)", d.get("ess_ch"), "mesuré"), boite(0.20, 0.20, "SmartLogger (totaux)", d.get("sl_yield"), "mesuré")]
    f2 = go.Figure()
    for (x0, y0, x1, y1) in [(0.15, 0.75, 0.23, 0.75), (0.38, 0.72, 0.50, 0.55), (0.60, 0.55, 0.72, 0.72),
                             (0.55, 0.43, 0.55, 0.23), (0.64, 0.15, 0.77, 0.15)]:
        f2.add_annotation(x=x1, y=y1, ax=x0, ay=y0, xref="x", yref="y", axref="x", ayref="y", showarrow=True,
                          arrowhead=2, arrowsize=1.2, arrowwidth=2, arrowcolor="#7C8A99")
    for a in ann:
        f2.add_annotation(**a)
    f2.update_xaxes(visible=False, range=[0, 1]); f2.update_yaxes(visible=False, range=[0, 1])
    st.plotly_chart(U.fig(f2, 380, False), width="stretch")
    U.note("Le SmartLogger ne mesure ni le côté DC du champ PV ni la consommation des usagers (pas de compteur de "
           "consommation dans l'export). La consommation est <b>calculée</b> par bilan : PV + sortie PCS − entrée PCS. "
           "Le signal « Alimentation fournie par le réseau » est l'<b>entrée du PCS</b> (charge de la batterie), "
           "vérifié dans l'onglet « Contrôles de cohérence ».")
    section_title("Correspondance des signaux")
    corr = pd.DataFrame([{"Grandeur": P.LIBELLES[c], "Code": c, "Nature": P.NATURE.get(c, ""),
                          "Disponible": "oui" if d.get(c) else "non"} for c in P.LIBELLES])
    st.dataframe(corr, hide_index=True, width="stretch")

with t3:
    section_title("Complétude heure par heure")
    k = P.cles(H)
    if k:
        pres = H[k].notna().any(axis=1).astype(float)
        m = pd.DataFrame({"jour": H.index.date, "heure": H.index.hour, "v": pres.values}).pivot(index="heure", columns="jour", values="v")
        f3 = go.Figure(go.Heatmap(z=m.values, x=[str(c) for c in m.columns], y=m.index, colorscale=[[0, "#C00000"], [1, "#2E7D32"]],
                                  showscale=False, hovertemplate="%{x} %{y} h : %{z}<extra></extra>", zmin=0, zmax=1))
        f3.update_yaxes(title="Heure", autorange="reversed")
        st.plotly_chart(U.fig(f3, 330, False), width="stretch")
        st.caption("Vert : au moins un signal clé renseigné ; rouge : aucune donnée pour cette heure.")
        D = ctx.jours
        f4 = px.bar(x=D.index, y=D["heures"], color=D["complet"].map({True: "complet (≥ 22 h)", False: "incomplet"}),
                    color_discrete_map={"complet (≥ 22 h)": U.GREEN, "incomplet": U.AMBER}, labels={"x": "", "y": "heures renseignées", "color": ""})
        st.plotly_chart(U.fig(f4, 260), width="stretch")
    c1, c2 = st.columns([3, 2])
    with c1:
        section_title("Interruptions de l'historique")
        tr = q["trous"]
        if len(tr):
            st.dataframe(tr, hide_index=True, width="stretch", column_config={
                "debut": st.column_config.DatetimeColumn("Début", format="DD/MM/YYYY HH:mm"),
                "fin": st.column_config.DatetimeColumn("Reprise", format="DD/MM/YYYY HH:mm"),
                "duree_h": st.column_config.NumberColumn("Durée (h)", format="%.0f")})
        else:
            st.success("Aucune interruption sur la période.")
    with c2:
        section_title("Couverture par signal")
        ps = q.get("par_signal", pd.DataFrame())
        if len(ps):
            st.dataframe(ps[["signal", "nature", "heures_renseignées", "couverture"]], hide_index=True, width="stretch",
                         column_config={"couverture": st.column_config.ProgressColumn("Couverture", format="percent", min_value=0, max_value=1)})
    U.note("Les heures sans donnée ne sont jamais complétées : elles ne comptent dans aucun total. Les moyennes journalières "
           "portent uniquement sur les jours complets (au moins 22 heures renseignées), dont le nombre est toujours affiché.")

with t4:
    section_title("Bilans physiques attendus entre signaux")
    if len(cb):
        st.dataframe(cb, hide_index=True, width="stretch", column_config={
            "écart moyen (kWh/h)": st.column_config.NumberColumn(format="%.4f"),
            "écart max (kWh/h)": st.column_config.NumberColumn(format="%.3f")})
    section_title("Fichiers journalier, mensuel et annuel comparés aux sommes horaires")
    if len(ca):
        st.dataframe(ca, hide_index=True, width="stretch", column_config={
            "taux": st.column_config.ProgressColumn("Concordance", format="percent", min_value=0, max_value=1),
            "écart absolu max (kWh)": st.column_config.NumberColumn(format="%.2f")})
        U.note("Un écart sur les premiers jours ou sur un mois incomplet vient en général d'heures non exportées en horaire "
               "(mise en service, interruption) ; un écart sur l'année signale que le fichier annuel ne couvre pas exactement les "
               "mêmes heures. Les analyses s'appuient sur l'horaire.")
    else:
        st.info("Pas de fichier agrégé à comparer.")

with t5:
    section_title("Enregistrements « boîte noire »")
    if len(exp.boite_noire):
        st.dataframe(exp.boite_noire, hide_index=True, width="stretch",
                     column_config={"horodatage": st.column_config.DatetimeColumn("Horodatage", format="DD/MM/YYYY HH:mm")})
        U.note("Fichiers binaires propriétaires Huawei (journaux de défaut des onduleurs et du PCS, identifiés par numéro de série). "
               "Ils ne sont pas lisibles ici : à transmettre au support Huawei en cas d'expertise d'une panne. Leur date indique "
               "quand l'appareil a enregistré un événement.")
    else:
        st.info("Pas de boîte noire dans l'archive.")
