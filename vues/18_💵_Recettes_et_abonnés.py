import re

import pandas as pd
import plotly.express as px
import streamlit as st

from utils import parc_compteurs as PC
from utils.fichiers import COMPTEURS, fichier_de_travail
from utils.qualite import bandeau
from utils.tableau import tableau
from utils.tableau_compteurs import lire_classeur
from utils.data import NAVY, GOLD
from utils.loader import get_data
from utils.storage import mettre_a_jour, session_ou_stockage
from utils.ui import PAGE_ICON, inject_base_style, section_title, plotly_base_layout, kpi_row, render_sidebar_footer, gauge_indicator

from utils.parametres import memoriser, valeur
st.set_page_config(page_title="Recettes et abonnés — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()
data = get_data()


def _vide() -> pd.DataFrame:
    return pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]"), "Compteur": pd.Series(dtype="string"),
                         "Montant (FCFA)": pd.Series(dtype="float"), "Énergie (kWh)": pd.Series(dtype="float"),
                         "Localité": pd.Series(dtype="string")})


def _devine(cols, motif):
    return next((c for c in cols if re.search(motif, str(c), flags=re.I)), None)


def _fcfa(x):
    return f"{x:,.0f} F".replace(",", " ")


def _lire_vente(f) -> pd.DataFrame:
    """Lit un CSV ou Excel déposé par l'utilisateur, même mal étiqueté (par ex. un export HTML renommé .xls,
    fréquent avec certains systèmes de caisse) : le format réel est détecté par le contenu, pas par l'extension."""
    f.seek(0)
    tete = f.read(2048)
    f.seek(0)
    try:
        if tete[:4] == b"PK\x03\x04":  # xlsx réel (archive zip)
            return pd.read_excel(f, engine="openpyxl")
        if b"<html" in tete.lower() or b"<table" in tete.lower():  # export HTML renommé .xls/.xlsx
            return pd.read_html(f)[0]
        if tete[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":  # xls réel (ancien format binaire)
            return pd.read_excel(f, engine="xlrd")
        return pd.read_csv(f, sep=None, engine="python")
    except Exception as exc:
        raise ValueError(str(exc) or type(exc).__name__) from exc


@st.cache_data(show_spinner=False, max_entries=2)
def _registre_compteurs(_contenu: bytes) -> pd.DataFrame:
    """Correspondance compteur → localité, lue dans le Tableau de bord des compteurs (classeur Holley) :
    plus fiable que la colonne Localité d'un fichier de recharges, souvent absente ou mal orthographiée."""
    r = lire_classeur(_contenu).compteurs[["N° compteur", "Localité"]].rename(columns={"N° compteur": "Compteur"})
    r["Compteur"] = r["Compteur"].astype(str).str.strip()
    r["Localité"] = r["Localité"].astype(str).str.strip()
    return r[r["Compteur"] != ""].drop_duplicates("Compteur")


def _registre() -> pd.DataFrame | None:
    contenu, _ = fichier_de_travail(COMPTEURS)
    if not contenu:
        return None
    try:
        return _registre_compteurs(contenu)
    except Exception:  # noqa: BLE001
        return None


st.title("💵 Recettes et abonnés")
bandeau("realisation")
st.caption("Importez les états de vente (système Holley ou future application de vente de l'AER). L'application "
           "calcule les recettes, l'énergie vendue, les compteurs actifs et le taux de réalisation par rapport au "
           "potentiel — indicateurs au cœur des échanges avec les organes de contrôle.")

ventes = session_ou_stockage("ventes_register", _vide)

with st.expander("📥 Importer des états de vente", expanded=ventes.empty):
    fichiers = st.file_uploader("États de vente (CSV/XLSX/XLS)", type=["csv", "xlsx", "xls"], accept_multiple_files=True,
                                key="ventes_files")
    if fichiers:
        f0 = fichiers[0]
        try:
            brut = _lire_vente(f0)
        except ValueError as exc:
            st.error(f"« {f0.name} » n'est pas exploitable : {exc}")
            brut = None
        if brut is not None:
            cols = ["(absente)"] + list(brut.columns)
            c = st.columns(5)
            def choix(col, lib, motif):
                g = _devine(brut.columns, motif)
                return col.selectbox(lib, cols, index=cols.index(g) if g in cols else 0, key=f"v_map_{lib}")
            m_date = choix(c[0], "Date de vente", r"date|time|heure")
            m_cpt = choix(c[1], "N° de compteur", r"meter|compteur|n°|numero|number")
            m_mnt = choix(c[2], "Montant (FCFA)", r"amount|montant|money|fcfa|prix|total")
            m_kwh = choix(c[3], "Énergie (kWh)", r"kwh|energy|énergie|unit")
            m_loc = choix(c[4], "Localité", r"address|adresse|localit|site|village")
            st.dataframe(brut.head(5).astype(str), width="stretch", hide_index=True)
            if st.button("Intégrer ces états", type="primary", disabled="(absente)" in (m_date, m_cpt, m_mnt)):
                lots, erreurs = [], []
                for f in fichiers:
                    try:
                        d = _lire_vente(f)
                    except ValueError as exc:
                        erreurs.append(f"« {f.name} » ignoré : {exc}")
                        continue
                    lots.append(pd.DataFrame({
                        "Date": pd.to_datetime(d[m_date], errors="coerce", dayfirst=True),
                        "Compteur": d[m_cpt].astype(str).str.strip(),
                        "Montant (FCFA)": pd.to_numeric(d[m_mnt], errors="coerce"),
                        "Énergie (kWh)": pd.to_numeric(d[m_kwh], errors="coerce") if m_kwh != "(absente)" else float("nan"),
                        "Localité": d[m_loc].astype(str).str.strip().str.title() if m_loc != "(absente)" else "",
                    }).dropna(subset=["Date", "Montant (FCFA)"]))
                for e in erreurs:
                    st.warning(e)
                if lots:
                    neuf = pd.concat(lots, ignore_index=True)
                    tout = pd.concat([ventes, neuf], ignore_index=True).drop_duplicates(keep="first")
                    mettre_a_jour("ventes_register", tout.reset_index(drop=True), f"import de {len(neuf)} vente(s)")
                    st.success(f"{len(neuf)} vente(s) intégrée(s) ({len(tout) - len(ventes)} nouvelle(s) après dédoublonnage).")
                    st.rerun()
                else:
                    st.error("Aucun des fichiers déposés n'a pu être intégré.")
    if not ventes.empty and st.button("🗑️ Vider les ventes enregistrées"):
        mettre_a_jour("ventes_register", _vide(), "ventes vidées")
        st.rerun()

section_title("RÉFÉRENCES POUR LES TAUX")
c1, c2, c3, c4 = st.columns(4)
parc = c1.number_input("Compteurs enregistrés (parc de référence)", 0, 1_000_000, PC.reference_recettes(), step=1,
                       help=f"{PC.source()}. Sans modification de votre part, ce nombre suit le dernier export.")
potentiel = c2.number_input("Potentiel de ménages desservables", 0, 10_000_000, int(valeur("recettes", "potentiel", 59516)), step=100,
                            help="Valeur validée : 59 516 — à actualiser")
fenetre = c3.number_input("Compteur actif = au moins un achat dans les N derniers jours", 7, 365,
                          int(valeur("recettes", "fenetre", 90)))
tarif = c4.number_input("Tarif (FCFA par kWh)", 1, 100_000, int(valeur("recettes", "tarif", 100)), step=10,
                        help="Sert à estimer l'énergie (recettes ÷ tarif) pour les transactions dont le fichier importé "
                             "n'indique pas l'énergie. Les valeurs d'énergie réellement importées ne sont jamais remplacées.")
PC.memoriser_reference(parc)
memoriser("recettes", "potentiel", int(potentiel))
memoriser("recettes", "fenetre", int(fenetre))
memoriser("recettes", "tarif", int(tarif))

if ventes.empty:
    st.info("Aucune vente enregistrée : importez un état de vente pour calculer les indicateurs.")
    render_sidebar_footer(data.generated_on if data else "")
    st.stop()

v = ventes.copy()
v["Date"] = pd.to_datetime(v["Date"])
v["Énergie estimée"] = v["Énergie (kWh)"].isna()
v["Énergie (kWh)"] = v["Énergie (kWh)"].fillna(v["Montant (FCFA)"] / tarif)
dmin, dmax = v["Date"].min().date(), v["Date"].max().date()
per = st.date_input("Période", (dmin, dmax), min_value=dmin, max_value=dmax, format="DD/MM/YYYY")
d0, d1 = (pd.Timestamp(per[0]), pd.Timestamp(per[1]) + pd.Timedelta(days=1)) if isinstance(per, tuple) and len(per) == 2 \
    else (pd.Timestamp(dmin), pd.Timestamp(dmax) + pd.Timedelta(days=1))
p = v[(v["Date"] >= d0) & (v["Date"] < d1)]
actifs = v[(v["Date"] > d1 - pd.Timedelta(days=int(fenetre))) & (v["Date"] < d1)]["Compteur"].nunique()
acheteurs = p["Compteur"].nunique()

kpi_row([
    ("Recettes sur la période", _fcfa(p["Montant (FCFA)"].sum()), None),
    ("Énergie vendue", f"{p['Énergie (kWh)'].sum():,.0f} kWh".replace(",", " ") if len(p) else "—", None),
    ("Transactions", f"{len(p):,}".replace(",", " "), None),
    ("Compteurs acheteurs (période)", f"{acheteurs:,}".replace(",", " "), None),
    (f"Compteurs actifs ({fenetre} j)", f"{actifs:,}".replace(",", " "), None),
    ("Panier moyen", _fcfa(p["Montant (FCFA)"].mean()) if len(p) else "—", None),
])
estimees = int(p["Énergie estimée"].sum())
if estimees:
    st.caption(f"Énergie estimée (recettes ÷ {int(tarif)} FCFA/kWh) pour {estimees:,} transaction(s) sur {len(p):,} sans "
               "énergie indiquée dans le fichier importé.".replace(",", " "))
g1, g2 = st.columns(2)
with g1:
    st.plotly_chart(gauge_indicator(actifs / parc * 100 if parc else 0, f"Taux d'activité du parc ({fenetre} j)",
                                    low_threshold=50, high_threshold=80), width="stretch")
with g2:
    st.plotly_chart(gauge_indicator(actifs / potentiel * 100 if potentiel else 0,
                                    "Taux de réalisation (compteurs actifs / potentiel)", low_threshold=20,
                                    high_threshold=50), width="stretch")
st.caption("Taux de réalisation = compteurs actifs / potentiel de ménages. Les seuils de couleur sont indicatifs.")

section_title("RECETTES MENSUELLES")
mens = p.groupby(p["Date"].dt.to_period("M").dt.to_timestamp()).agg(
    **{"Recettes (FCFA)": ("Montant (FCFA)", "sum"), "Compteurs acheteurs": ("Compteur", "nunique")}).reset_index()
fig = px.bar(mens, x="Date", y="Recettes (FCFA)", color_discrete_sequence=[NAVY], title="Recettes par mois (FCFA)")
fig.update_xaxes(dtick="M1", tickformat="%m/%Y")
st.plotly_chart(plotly_base_layout(fig, height=360, legend=False), width="stretch")

section_title("LISTE DES TRANSACTIONS")
trans = p.sort_values("Date", ascending=False).reset_index(drop=True)
tableau(trans, "rec_trans", f"Transactions sur la période ({len(trans)})", "AER_transactions",
        filtres=["Localité"], recherche=True, tri=["Compteur", "Localité"], totaux=["Montant (FCFA)", "Énergie (kWh)"],
        config={"Date": st.column_config.DatetimeColumn("Date", format="DD/MM/YYYY HH:mm"),
                "Montant (FCFA)": st.column_config.NumberColumn(format="%d"),
                "Énergie (kWh)": st.column_config.NumberColumn(format="%.1f"),
                "Énergie estimée": st.column_config.CheckboxColumn(help=f"Calculée (recettes ÷ {int(tarif)} FCFA/kWh) faute "
                                                                    "d'énergie indiquée dans le fichier importé.")},
        unite="transaction(s)")

registre = _registre()
if registre is not None and not registre.empty:
    section_title("PAR LOCALITÉ")
    toutes_loc = sorted({x for x in registre["Localité"] if x})
    choix_loc = st.multiselect("Filtrer sur une ou plusieurs localités", toutes_loc, key="rec_loc_choix",
                               help="Localités du Tableau de bord des compteurs : chaque compteur y est rattaché, "
                                    "même s'il n'a pas rechargé sur la période. La période ci-dessus s'applique aussi ici.")
    p_rattache = p.assign(Compteur=p["Compteur"].astype(str).str.strip()).merge(
        registre.rename(columns={"Localité": "_loc_reg"}), on="Compteur", how="left")
    non_rattaches = int(p_rattache["_loc_reg"].isna().sum())
    p_rattache["Localité"] = p_rattache["_loc_reg"].fillna(p_rattache["Localité"])

    reg_sel = registre[registre["Localité"].isin(choix_loc)] if choix_loc else registre
    p_loc = p_rattache[p_rattache["Compteur"].isin(reg_sel["Compteur"])] if choix_loc else p_rattache

    actif = p_loc.groupby("Localité").agg(**{"Recettes (FCFA)": ("Montant (FCFA)", "sum"),
                                             "Énergie (kWh)": ("Énergie (kWh)", "sum"),
                                             "Compteurs ayant rechargé": ("Compteur", "nunique"),
                                             "Transactions": ("Compteur", "size")}).reset_index()
    loc = reg_sel.groupby("Localité").size().rename("Compteurs enregistrés").reset_index().merge(actif, on="Localité", how="left")
    for c in ("Recettes (FCFA)", "Énergie (kWh)", "Compteurs ayant rechargé", "Transactions"):
        loc[c] = loc[c].fillna(0)
    loc["Recette par compteur enregistré (FCFA)"] = (loc["Recettes (FCFA)"] / loc["Compteurs enregistrés"]).round(0)
    tableau(loc.sort_values("Recettes (FCFA)", ascending=False), "rec_loc", "Recettes par localité", "AER_recettes_par_localite", recherche=True,
            tri=["Localité"], hauteur=None, classement="recettes décroissantes",
            totaux=["Recettes (FCFA)", "Énergie (kWh)", "Compteurs enregistrés", "Compteurs ayant rechargé", "Transactions"],
            config={**{c: st.column_config.NumberColumn(format="%d") for c in
                       ("Recettes (FCFA)", "Compteurs enregistrés", "Compteurs ayant rechargé", "Recette par compteur enregistré (FCFA)")},
                    "Énergie (kWh)": st.column_config.NumberColumn(format="%.1f")},
            unite="localité(s)")
    if non_rattaches:
        st.caption(f"{non_rattaches} transaction(s) sur la période portent un n° de compteur absent du Tableau de bord des "
                   "compteurs : elles restent comptées dans la localité indiquée par le fichier de recharges, si elle existe.")

    if loc["Recettes (FCFA)"].gt(0).any():
        section_title("TOP 10 LOCALITÉS (RECETTES)")
        top10 = loc.sort_values("Recettes (FCFA)", ascending=False).head(10)
        fig = px.bar(top10, x="Localité", y="Recettes (FCFA)", color_discrete_sequence=[GOLD],
                     title="Top 10 des localités par recettes (FCFA)")
        fig.update_xaxes(categoryorder="total descending")
        st.plotly_chart(plotly_base_layout(fig, height=360, legend=False), width="stretch")

    if loc["Énergie (kWh)"].gt(0).any():
        section_title("TOP 10 LOCALITÉS (ÉNERGIE)")
        top10e = loc.sort_values("Énergie (kWh)", ascending=False).head(10)
        fige = px.bar(top10e, x="Localité", y="Énergie (kWh)", color_discrete_sequence=[NAVY],
                      title="Top 10 des localités par énergie vendue (kWh)")
        fige.update_xaxes(categoryorder="total descending")
        st.plotly_chart(plotly_base_layout(fige, height=360, legend=False), width="stretch")

    if choix_loc:
        section_title(f"COMPTEURS — {', '.join(choix_loc)}")
        agrege = p_loc.groupby("Compteur").agg(**{"Recettes (FCFA)": ("Montant (FCFA)", "sum"),
                                                  "Énergie (kWh)": ("Énergie (kWh)", "sum"),
                                                  "Transactions": ("Montant (FCFA)", "size")}).reset_index()
        cpt = reg_sel[["Compteur", "Localité"]].merge(agrege, on="Compteur", how="left")
        for c in ("Recettes (FCFA)", "Énergie (kWh)", "Transactions"):
            cpt[c] = cpt[c].fillna(0)
        tableau(cpt.sort_values(["Localité", "Recettes (FCFA)"], ascending=[True, False]), "rec_cpt",
                f"Compteurs des localités sélectionnées ({len(cpt)})", "AER_compteurs_par_localite",
                recherche=True, tri=["Localité", "Compteur"], hauteur=None,
                totaux=["Recettes (FCFA)", "Énergie (kWh)", "Transactions"],
                config={**{c: st.column_config.NumberColumn(format="%d") for c in ("Recettes (FCFA)", "Transactions")},
                        "Énergie (kWh)": st.column_config.NumberColumn(format="%.1f")}, unite="compteur(s)")
elif p["Localité"].astype(str).str.strip().ne("").any():
    section_title("PAR LOCALITÉ")
    st.caption("Rattachement par la seule colonne Localité du fichier de recharges : déposez le classeur du "
               "Tableau de bord des compteurs pour un rattachement plus fiable, par numéro de compteur.")
    toutes_loc = sorted({x for x in p["Localité"].astype(str).str.strip() if x})
    choix_loc = st.multiselect("Filtrer sur une ou plusieurs localités", toutes_loc, key="rec_loc_choix",
                               help="Laissez vide pour voir toutes les localités. La période ci-dessus s'applique aussi ici.")
    p_loc = p[p["Localité"].astype(str).str.strip().isin(choix_loc)] if choix_loc else p

    loc = p_loc.groupby("Localité").agg(**{"Recettes (FCFA)": ("Montant (FCFA)", "sum"),
                                           "Énergie (kWh)": ("Énergie (kWh)", "sum"), "Compteurs": ("Compteur", "nunique"),
                                           "Transactions": ("Compteur", "size")}).reset_index()
    loc["Recette par compteur (FCFA)"] = (loc["Recettes (FCFA)"] / loc["Compteurs"]).round(0)
    tableau(loc.sort_values("Recettes (FCFA)", ascending=False), "rec_loc", "Recettes par localité", "AER_recettes_par_localite", recherche=True,
            tri=["Localité"], hauteur=None, classement="recettes décroissantes",
            totaux=["Recettes (FCFA)", "Énergie (kWh)", "Compteurs", "Transactions"],
            config={**{c: st.column_config.NumberColumn(format="%d") for c in ("Recettes (FCFA)", "Recette par compteur (FCFA)")},
                    "Énergie (kWh)": st.column_config.NumberColumn(format="%.1f")}, unite="localité(s)")

    if loc["Recettes (FCFA)"].gt(0).any():
        section_title("TOP 10 LOCALITÉS (RECETTES)")
        top10 = loc.sort_values("Recettes (FCFA)", ascending=False).head(10)
        fig = px.bar(top10, x="Localité", y="Recettes (FCFA)", color_discrete_sequence=[GOLD],
                     title="Top 10 des localités par recettes (FCFA)")
        fig.update_xaxes(categoryorder="total descending")
        st.plotly_chart(plotly_base_layout(fig, height=360, legend=False), width="stretch")

    if loc["Énergie (kWh)"].gt(0).any():
        section_title("TOP 10 LOCALITÉS (ÉNERGIE)")
        top10e = loc.sort_values("Énergie (kWh)", ascending=False).head(10)
        fige = px.bar(top10e, x="Localité", y="Énergie (kWh)", color_discrete_sequence=[NAVY],
                      title="Top 10 des localités par énergie vendue (kWh)")
        fige.update_xaxes(categoryorder="total descending")
        st.plotly_chart(plotly_base_layout(fige, height=360, legend=False), width="stretch")

    if choix_loc:
        section_title(f"COMPTEURS — {', '.join(choix_loc)}")
        cpt = p_loc.groupby(["Localité", "Compteur"]).agg(
            **{"Recettes (FCFA)": ("Montant (FCFA)", "sum"), "Énergie (kWh)": ("Énergie (kWh)", "sum"),
               "Transactions": ("Montant (FCFA)", "size")}).reset_index()
        tableau(cpt.sort_values(["Localité", "Recettes (FCFA)"], ascending=[True, False]), "rec_cpt",
                f"Compteurs des localités sélectionnées ({cpt['Compteur'].nunique()})", "AER_compteurs_par_localite",
                recherche=True, tri=["Localité", "Compteur"], hauteur=None, totaux=["Recettes (FCFA)", "Énergie (kWh)", "Transactions"],
                config={"Recettes (FCFA)": st.column_config.NumberColumn(format="%d"),
                        "Énergie (kWh)": st.column_config.NumberColumn(format="%.1f")}, unite="compteur(s)")

render_sidebar_footer(data.generated_on if data else "")
