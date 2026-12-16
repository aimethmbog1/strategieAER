import pandas as pd
import plotly.express as px
import streamlit as st

from utils import organisation as O
from utils.auth import peut_modifier
from utils.data import NAVY, BLUE, GREEN, RED, GOLD, AMBER, CATEGORICAL
from utils.loader import get_data
from utils.personnel import get_effective_roster
from utils.tableau import classeur, decrire, tableau
from utils.tri import cle_alpha
from utils.ui import (
    PAGE_ICON, inject_base_style, section_title, plotly_base_layout, kpi_row,
    render_sidebar_footer, style_map,
)

st.set_page_config(page_title="Personnel et antennes — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

data = get_data()
if data is None:
    st.stop()

st.title("👷 Personnel, antennes et équipes")
eq, unassigned_effectif = get_effective_roster(data.equipes_rows, data.unassigned)
sites = data.sites
if sites is None or sites.empty:
    st.warning("Feuille « Données sites » introuvable ou vide : les antennes ne peuvent pas être construites.")
    st.stop()
sites = sites.reset_index(drop=True)

e = O.lire(data.equipes_rows, data.unassigned, sites)
edition = peut_modifier()
V = st.session_state.setdefault("_org_v", 0)  # change à chaque enregistrement : les formulaires repartent de l'état enregistré
PCT = st.column_config.NumberColumn(format="percent")
if st.session_state.get("_org_ok"):
    st.success("💾 " + st.session_state.pop("_org_ok"))
if not edition:
    st.info("🔒 Votre profil permet de consulter cette page, pas de la modifier.")


def valider(nouveau: dict, message: str) -> None:
    """Enregistre puis recharge la page ; en cas de conflit avec un autre utilisateur, le bandeau s'affiche et rien n'est écrasé."""
    if O.sauver(nouveau, message):
        st.session_state["_org_ok"] = message
        st.session_state["_org_v"] = V + 1
        st.rerun()


def erreurs(liste: list[str]) -> None:
    st.error("Non enregistré :\n\n" + "\n".join(f"- {x}" for x in liste))


def nom_agent(i: str) -> str:
    return O.nom_complet(e["personnel"][i]) if i else "— poste vacant —"


st.caption(f"{O.NB_EQUIPES} équipes de 4 agents : 1 ingénieur, 2 techniciens et 1 chauffeur. Les chefs d'antenne ne font pas partie des équipes. Le personnel de "
           "coordination et de support n'est affecté à aucune antenne. Un agent n'occupe qu'un seul poste.")
NOMS = {i: a["nom"] for i, a in e["antennes"].items()}
syn, postes, besoins, personnel = O.synthese_antennes(e, sites), O.table_postes(e), O.besoins_terrain(e), O.table_personnel(e)
rattachement = O.rattacher(sites, e["zones"])
t_bord, t_neuf, t_liste, t_ant, t_eq, t_aff, t_coord, t_anc = st.tabs([
    "📊 Tableau de bord", "➕ Nouveau personnel", "📋 Liste du personnel", "📍 Antennes et zones", "👷 Équipes", "🔗 Affectations",
    "🏛️ Coordination et support", "🗂️ Ancienne organisation"])

# ============================================================================= TABLEAU DE BORD
with t_bord:
    terrain = postes[postes["Poste"] != O.CHEF]
    pourvus, chefs = int((terrain["État"] == "Pourvu").sum()), postes[postes["Poste"] == O.CHEF]
    completes = int((terrain.groupby("Équipe")["État"].apply(lambda x: (x == "Pourvu").all())).sum())
    actifs = personnel[personnel["Statut"] == "Actif"]
    kpi_row([
        ("Personnel actif", str(len(actifs)), f"{len(personnel) - len(actifs)} inactif(s)" if len(personnel) > len(actifs) else None),
        ("Équipes complètes", f"{completes} / {len(e['equipes'])}", None),
        ("Postes d'équipe pourvus", f"{pourvus} / {len(terrain)}", None),
        ("Chefs d'antenne désignés", f"{int((chefs['État'] == 'Pourvu').sum())} / {len(chefs)}", None),
        ("Sites rattachés", f"{int((rattachement != '').sum())} / {len(sites)}", None),
    ])
    alertes = O.points_attention(e, sites)
    if not e["meta"].get("zones_validees"):
        alertes.insert(0, "**Découpage à valider :** " + ", ".join(f"{r} → {a}" for r, a in O.HYPOTHESES.items())
                       + ". Ces régions n'étaient pas précisées ; elles ont été placées par hypothèse (onglet « Antennes et zones »).")
    if alertes:
        st.warning("**À traiter**\n\n" + "\n".join(f"- {x}" for x in alertes))
    else:
        st.success("Aucun point à traiter.")

    section_title("ANTENNES : SITES, PUISSANCE ET COUVERTURE EN PERSONNEL")
    tableau(syn, "org_syn", "Synthèse par antenne", "AER_synthese_antennes", tri=["Antenne", "Type", "Chef d'antenne"], hauteur=None, unite="antenne(s)",
            totaux=["Sites", "Puissance (kWc)", "Phase 1", "Phase 2", "Phase 3", "Équipes", "Postes pourvus", "Postes requis"],
            config={"Part des sites": PCT, "Part de la puissance": PCT, "Puissance (kWc)": st.column_config.NumberColumn(format="%.1f"),
                    "Couverture": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)})
    reel = syn[syn["Antenne"] != O.NON_RATTACHE]
    c1, c2 = st.columns(2)
    with c1:
        fig = px.bar(reel.sort_values("Sites par équipe"), x="Sites par équipe", y="Antenne", orientation="h", text="Sites par équipe",
                     color_discrete_sequence=[GREEN], title="Charge : nombre de sites par équipe")
        st.plotly_chart(plotly_base_layout(fig, height=360, legend=False), width="stretch")
    with c2:
        x = reel.melt("Antenne", ["Phase 1", "Phase 2", "Phase 3"], "Phase", "Nombre de sites")
        fig = px.bar(x, x="Antenne", y="Nombre de sites", color="Phase", color_discrete_sequence=[NAVY, GOLD, GREEN], title="Sites par antenne et par phase")
        fig = plotly_base_layout(fig, height=360)
        fig.update_layout(legend=dict(orientation="h", y=-0.45, x=0, title=None), xaxis_title=None)
        st.plotly_chart(fig, width="stretch")

    section_title("BESOINS EN PERSONNEL DE TERRAIN")
    c1, c2 = st.columns([1.5, 1])
    with c1:
        st.dataframe(besoins, width="stretch", hide_index=True)
        st.caption("« À recruter » = postes requis moins agents actifs du profil : le manque qui reste même si tout le monde est affecté. "
                   "Les agents « À préciser » ne sont pas comptés.")
    with c2:
        x = besoins.assign(Disponibles=besoins[["Postes requis", "Agents actifs"]].min(axis=1)).melt("Profil", ["Disponibles", "À recruter"], "Situation", "Agents")
        fig = px.bar(x, x="Profil", y="Agents", color="Situation", color_discrete_map={"Disponibles": GREEN, "À recruter": RED}, title="Besoin par profil")
        fig = plotly_base_layout(fig, height=300)
        fig.update_layout(legend=dict(orientation="h", y=-0.4, x=0, title=None), xaxis_title=None)
        st.plotly_chart(fig, width="stretch")

    section_title("CARTE DES ANTENNES")
    gps = sites.assign(Antenne=rattachement.map(NOMS).fillna(O.NON_RATTACHE)).dropna(subset=["Latitude (N)", "Longitude (E)"]).sort_values("Antenne")
    fig = px.scatter_map(gps, lat="Latitude (N)", lon="Longitude (E)", color="Antenne", hover_name="Nom du site",
                         hover_data={"Région": True, "Département": True, "Phase": True, "Puissance (kWc)": True, "Latitude (N)": False, "Longitude (E)": False},
                         color_discrete_sequence=["#14532D", "#DC2626", "#2563EB", "#D97706", "#7C3AED", "#0891B2", "#111827", "#DB2777", "#65A30D", "#6B7280"],
                         zoom=5, center={"lat": float(gps["Latitude (N)"].mean()), "lon": float(gps["Longitude (E)"].mean())}, map_style="carto-positron")
    fig.update_layout(height=560, margin=dict(t=10, l=0, r=0, b=0), legend=dict(orientation="h", y=-0.02))
    st.plotly_chart(fig, width="stretch")

    def dossier(e=e, syn=syn, postes=postes, besoins=besoins, personnel=personnel, rattachement=rattachement, NOMS=NOMS) -> bytes:
        s = sites.copy()
        s.insert(0, "Antenne", rattachement.map(NOMS).fillna(O.NON_RATTACHE))
        return classeur({"Antennes": syn, "Équipes et postes": postes, "Postes à pourvoir": postes[postes["État"] == "À pourvoir"], "Besoins": besoins,
                         "Personnel": personnel, "Coordination et support": personnel[personnel["Catégorie"] == "Coordination et support"],
                         "Sites par antenne": s.drop(columns=["Antenne proposée"], errors="ignore").sort_values(["Antenne", "Région", "Département"], kind="stable")},
                        "Organisation des antennes et des équipes", config={"Part des sites": PCT, "Part de la puissance": PCT, "Couverture": PCT},
                        totaux=["Sites", "Puissance (kWc)", "Équipes", "Postes pourvus", "Postes requis"])

    st.download_button("📗 Dossier complet de l'organisation (Excel, 7 feuilles)", dossier,
                       f"AER_organisation_{pd.Timestamp.now(tz='Africa/Douala'):%Y-%m-%d}.xlsx", key="org_dossier", type="primary")

# ============================================================================= NOUVEAU PERSONNEL
with t_neuf:
    section_title("CRÉER UN AGENT")
    with st.form(f"org_neuf_{V}"):
        c1, c2, c3 = st.columns(3)
        f_nom = c1.text_input("Nom *", key=f"org_n_nom_{V}")
        f_pre = c2.text_input("Prénom *", key=f"org_n_pre_{V}")
        f_pro = c3.selectbox("Profil *", O.PROFILS[:-1], index=None, placeholder="Choisir…", key=f"org_n_pro_{V}",
                             format_func=lambda p: f"{p}  ·  {O.categorie(p)}")
        c1, c2, c3 = st.columns(3)
        f_fon = c1.text_input("Fonction exacte (facultatif)", key=f"org_n_fon_{V}", placeholder="ex. Chef service réseau")
        f_mat = c2.text_input("Matricule (facultatif)", key=f"org_n_mat_{V}")
        f_obs = c3.text_input("Observations (facultatif)", key=f"org_n_obs_{V}")
        f_ok = st.checkbox("Enregistrer même si un nom très proche existe déjà", key=f"org_n_force_{V}")
        envoyer = st.form_submit_button("➕ Créer l'agent", type="primary", disabled=not edition)
    if envoyer:
        _, proches = O.homonymes(e, f_nom, f_pre)
        if not f_pre.strip():
            erreurs(["Le prénom est obligatoire."])
        elif proches and not f_ok:
            erreurs([f"Nom très proche déjà enregistré : {', '.join(nom_agent(i) for i in proches)}. S'il s'agit d'une autre personne, cochez la case."])
        else:
            n, pid, err = O.enregistrer_agent(e, {"nom": f_nom, "prenom": f_pre, "profil": f_pro, "fonction": f_fon, "matricule": f_mat, "observations": f_obs})
            if err:
                erreurs(err)
            else:
                suite = {"Équipes": "Affectez-le dans l'onglet « Affectations ».", "Chefs d'antenne": "Affectez-le à une antenne dans l'onglet « Affectations »."}
                valider(n, f"{O.nom_complet(n['personnel'][pid])} créé ({f_pro}, {pid}). "
                           + suite.get(O.categorie(f_pro), "Il figure dans l'onglet « Coordination et support »."))
    st.caption("Le profil décide du type de poste. **Ingénieur, technicien et chauffeur** rejoignent une équipe ; un **chef d'antenne** dirige une antenne sans être "
               "dans une équipe ; tous les **autres profils** relèvent de la coordination et du support.")

# ============================================================================= LISTE DU PERSONNEL
with t_liste:
    section_title("ENSEMBLE DU PERSONNEL")
    lst = personnel.assign(Situation=personnel["Affectation"].map(lambda a: "Non affecté" if a == "Non affecté" else "Coordination et support"
                                                                  if a == "Coordination et support" else "En poste"))
    tableau(lst, "org_pers", "Personnel de l'AER", "AER_personnel", filtres=["Catégorie", "Profil", "Situation", "Statut"], recherche=True, hauteur=520,
            tri=["Nom", "Prénom", "Profil", "Affectation"], classement="nom, puis prénom", unite="agent(s)",
            config={"Affectation": st.column_config.TextColumn(width="medium")})
    section_title("MODIFIER OU RETIRER UN AGENT")
    ids = sorted(e["personnel"], key=lambda i: cle_alpha(nom_agent(i)))
    qui = st.selectbox("Agent", ids, index=None, format_func=lambda i: f"{nom_agent(i)} — {e['personnel'][i]['profil']} ({i})", key=f"org_m_qui_{V}",
                       placeholder="Choisir un agent…")
    if qui:
        p, cle = e["personnel"][qui], f"{qui}_{V}"
        if O.poste_de(e, qui):
            st.info(f"Poste actuel : **{O.poste_de(e, qui)}**. Un changement de profil ou un passage à « Inactif » libère ce poste.")
        with st.form(f"org_mod_{cle}"):
            c1, c2, c3 = st.columns(3)
            m_nom = c1.text_input("Nom *", p["nom"], key=f"org_m_nom_{cle}")
            m_pre = c2.text_input("Prénom", p["prenom"], key=f"org_m_pre_{cle}")
            m_pro = c3.selectbox("Profil *", O.PROFILS, O.PROFILS.index(p["profil"]), key=f"org_m_pro_{cle}")
            c1, c2, c3, c4 = st.columns(4)
            m_fon = c1.text_input("Fonction exacte", p["fonction"], key=f"org_m_fon_{cle}")
            m_mat = c2.text_input("Matricule", p["matricule"], key=f"org_m_mat_{cle}")
            m_sta = c3.selectbox("Statut", ["Actif", "Inactif"], ["Actif", "Inactif"].index(p["statut"]), key=f"org_m_sta_{cle}",
                                 help="Inactif : départ, détachement, retraite… L'agent reste dans la liste mais ne peut plus être affecté.")
            m_obs = c4.text_input("Observations", p["observations"], key=f"org_m_obs_{cle}")
            if st.form_submit_button("💾 Enregistrer les modifications", type="primary", disabled=not edition):
                n, _, err = O.enregistrer_agent(e, {"nom": m_nom, "prenom": m_pre, "profil": m_pro, "fonction": m_fon, "matricule": m_mat, "statut": m_sta,
                                                    "observations": m_obs}, qui)
                erreurs(err) if err else valider(n, f"Fiche de {O.nom_complet(n['personnel'][qui])} mise à jour.")
        with st.expander("🗑️ Supprimer définitivement cet agent (doublon ou erreur de saisie)"):
            st.caption("Pour un départ, préférez le statut « Inactif », qui garde la trace de l'agent.")
            sur = st.checkbox(f"Je confirme la suppression de {nom_agent(qui)}", key=f"org_m_sup_{cle}")
            if st.button("Supprimer", disabled=not (sur and edition), key=f"org_m_supb_{cle}"):
                valider(O.supprimer_agent(e, qui), f"{nom_agent(qui)} supprimé.")

# ============================================================================= ANTENNES ET ZONES
with t_ant:
    terr = O.territoires(sites)
    LIB = terr.set_index("cle")["libelle"].to_dict()
    NBS = terr.set_index("cle")["sites"].to_dict()
    if not e["meta"].get("zones_validees"):
        st.warning("**Trois rattachements sont des hypothèses à vérifier :** " + " ; ".join(f"**{r}** → {a}" for r, a in O.HYPOTHESES.items())
                   + ". Votre liste de huit antennes ne disait pas où placer ces régions.")
        if st.button("✅ J'ai vérifié, le découpage est correct", key="org_z_ok", disabled=not edition):
            valider({**e, "meta": {**e["meta"], "zones_validees": True}}, "Découpage des antennes validé.")
    c1, c2 = st.columns([1, 1])
    choix = c1.selectbox("Antenne à consulter ou à modifier", ["+"] + list(NOMS), index=1 if NOMS else 0, key=f"org_a_{V}",
                         format_func=lambda i: "➕ Créer une nouvelle antenne" if i == "+" else NOMS[i])
    neuve = choix == "+"
    a, cle = ({"nom": "", "type": "Antenne", "siege": ""} if neuve else e["antennes"][choix]), f"{choix}_{V}"
    section_title("NOUVELLE ANTENNE" if neuve else f"ANTENNE {a['nom']}")
    c1, c2, c3 = st.columns(3)
    a_nom = c1.text_input("Nom de l'antenne *", a["nom"], key=f"org_a_nom_{cle}")
    a_typ = c2.selectbox("Type", O.TYPES_ANTENNE, O.TYPES_ANTENNE.index(a["type"]), key=f"org_a_typ_{cle}")
    a_sie = c3.text_input("Ville du siège (facultatif)", a["siege"], key=f"org_a_sie_{cle}")
    st.markdown("**Zone couverte** — choisissez des régions entières, ou seulement des départements ou des arrondissements. Le niveau le plus fin l'emporte : "
                "un département donné à une antenne est retiré de la région d'une autre.")
    zones_sel = []
    for col, niv in zip(st.columns(3), O.NIVEAUX):
        opts = terr.loc[terr["niveau"] == niv, "cle"].tolist()

        def etiquette(c):
            autre = e["zones"].get(c)
            return f"{LIB[c]} · {NBS[c]} site(s)" + (f" — actuellement {NOMS[autre]}" if autre and autre != choix else "")

        zones_sel += col.multiselect(f"{niv}s", opts, [c for c in opts if not neuve and e["zones"].get(c) == choix], format_func=etiquette,
                                     key=f"org_a_{niv}_{cle}", placeholder="Choisir…")
    essai = {c: x for c, x in e["zones"].items() if x != choix and c not in zones_sel} | {c: "*" for c in zones_sel}
    apercu = sites[O.rattacher(sites, essai) == "*"]
    pris = [c for c in zones_sel if e["zones"].get(c) not in (None, choix)]
    avant = 0 if neuve else int((rattachement == choix).sum())
    kpi_row([("Sites de la zone", str(len(apercu)), None if len(apercu) == avant else f"{len(apercu) - avant:+d} par rapport à l'enregistré"),
             ("Puissance (kWc)", f"{apercu['Puissance (kWc)'].sum():,.1f}".replace(",", " ").replace(".", ","), None),
             *[(ph, str(int((apercu["Phase"] == ph).sum())), None) for ph in ("Phase 1", "Phase 2", "Phase 3")]])
    if pris:
        st.info("À l'enregistrement, ces territoires changeront d'antenne : " + ", ".join(f"**{LIB[c]}** (avant : {NOMS[e['zones'][c]]})" for c in pris) + ".")
    if st.button("➕ Créer l'antenne" if neuve else "💾 Enregistrer l'antenne et sa zone", type="primary", disabled=not edition, key=f"org_a_ok_{cle}"):
        n, aid, err = O.enregistrer_antenne(e, a_nom, a_typ, a_sie, "" if neuve else choix)
        if err:
            erreurs(err)
        else:
            n, _ = O.definir_zones(n, aid, zones_sel)
            valider(n, f"Antenne {n['antennes'][aid]['nom']} enregistrée : {len(apercu)} site(s)." + (" Pensez à lui donner des équipes." if neuve else ""))
    if len(apercu):
        tableau(apercu.drop(columns=["Antenne proposée", "Distance au centre antenne (km)"], errors="ignore"), "org_zone", f"Sites de l'antenne {a_nom or 'en préparation'}",
                f"AER_sites_{O.k(a_nom) or 'antenne'}", filtres=["Phase", "Région", "Département"], recherche=True, hauteur=380, unite="site(s)",
                tri=["Nom du site", "Région", "Département", "Arrondissement"], totaux=["Puissance (kWc)"])
    orph = sites[rattachement == ""]
    if len(orph):
        with st.expander(f"⚠️ {len(orph)} site(s) non rattaché(s)", expanded=True):
            tableau(orph, "org_orph", "Sites non rattachés", "AER_sites_non_rattaches", recherche=True, hauteur=300, unite="site(s)", tri=["Nom du site", "Région", "Département"])
    if not neuve:
        with st.expander(f"🗑️ Supprimer l'antenne {a['nom']}"):
            nbq = sum(q["antenne"] == choix for q in e["equipes"].values())
            st.caption(f"Ses {avant} site(s) deviendront non rattachés, ses {nbq} équipe(s) resteront constituées mais sans antenne, et son chef sera libéré.")
            sur = st.checkbox("Je confirme la suppression", key=f"org_a_sup_{cle}")
            if st.button("Supprimer l'antenne", disabled=not (sur and edition), key=f"org_a_supb_{cle}"):
                valider(O.supprimer_antenne(e, choix), f"Antenne {a['nom']} supprimée.")

# ============================================================================= ÉQUIPES
with t_eq:
    section_title(f"RÉPARTITION DES {len(e['equipes'])} ÉQUIPES ENTRE LES ANTENNES")
    prop = O.proposer_equipes(e, sites)
    st.caption("Proposition de départ : une équipe par antenne, puis chaque équipe restante va à l'antenne qui a le plus de sites par équipe. Elle ne tient pas compte "
               "des distances, de l'état des routes ni de la sécurité : ajustez-la selon le terrain.")
    nb_sites = rattachement.value_counts()
    with st.form(f"org_rep_{V}"):
        nombres, cols = {}, st.columns(4)
        for j, (i, nom) in enumerate(NOMS.items()):
            actuel = sum(q["antenne"] == i for q in e["equipes"].values())
            nombres[i] = cols[j % 4].number_input(f"{nom} · {int(nb_sites.get(i, 0))} sites", 0, 50, actuel, key=f"org_q_{i}_{V}", help=f"Proposition : {prop[i]} équipe(s)")
        c1, c2, _ = st.columns([1.2, 1.6, 1.2])
        rep_ok = c1.form_submit_button("💾 Enregistrer la répartition", type="primary", disabled=not edition)
        rep_auto = c2.form_submit_button("⚖️ Appliquer la proposition selon le nombre de sites", disabled=not edition)
    if rep_auto:
        valider(O.placer_equipes(e, prop), "Équipes réparties selon le nombre de sites.")
    if rep_ok:
        total = sum(nombres.values())
        if total > len(e["equipes"]):
            erreurs([f"Vous placez {total} équipes alors qu'il y en a {len(e['equipes'])}."])
        else:
            valider(O.placer_equipes(e, nombres), "Répartition des équipes enregistrée."
                    + (f" {len(e['equipes']) - total} équipe(s) restent sans antenne." if total < len(e["equipes"]) else ""))
    st.caption("Une équipe qui change d'antenne garde ses membres.")

    section_title("COMPOSITION DES ÉQUIPES")
    comp = []
    for i, q in e["equipes"].items():
        ligne = {"Équipe": q["nom"], "Antenne": NOMS.get(q["antenne"], "Sans antenne")}
        for poste in O.POSTES:
            t = O.titulaire(e, i, poste)
            ligne[poste] = nom_agent(t) if t else "À pourvoir"
        ligne["Effectif"] = sum(ligne[x] != "À pourvoir" for x in O.POSTES)
        ligne["État"] = "Complète" if ligne["Effectif"] == 4 else "Vide" if ligne["Effectif"] == 0 else "Incomplète"
        comp.append(ligne)
    comp = pd.DataFrame(comp)

    def couleur(v):
        return {"À pourvoir": f"color:{RED};font-weight:600", "Complète": f"color:{GREEN};font-weight:700", "Incomplète": f"color:{AMBER};font-weight:700",
                "Vide": f"color:{RED};font-weight:700"}.get(v, "")

    tableau(comp, "org_comp", "Composition des équipes", "AER_composition_equipes", filtres=["Antenne", "État"], recherche=True, hauteur=None, unite="équipe(s)",
            tri=["Équipe", "Antenne", "Ingénieur", "Chauffeur"], totaux=["Effectif"], style=lambda d: style_map(d.style, couleur))
    with st.expander("✏️ Renommer, ajouter ou supprimer une équipe"):
        c1, c2 = st.columns(2)
        with c1.form(f"org_ren_{V}"):
            r_q = st.selectbox("Équipe", list(e["equipes"]), format_func=lambda i: e["equipes"][i]["nom"], key=f"org_r_q_{V}")
            r_n = st.text_input("Nouveau nom", key=f"org_r_n_{V}")
            if st.form_submit_button("Renommer", disabled=not edition):
                r_n = " ".join(r_n.split())
                if not r_n or any(O.k(q["nom"]) == O.k(r_n) for i, q in e["equipes"].items() if i != r_q):
                    erreurs(["Donnez un nom qui n'est pas déjà utilisé."])
                else:
                    valider({**e, "equipes": {**e["equipes"], r_q: {**e["equipes"][r_q], "nom": r_n}}}, f"Équipe renommée : {r_n}.")
        with c2:
            st.caption(f"L'organisation prévoit {O.NB_EQUIPES} équipes ; elle en compte {len(e['equipes'])}.")
            if st.button("➕ Ajouter une équipe", disabled=not edition, key=f"org_q_add_{V}"):
                i = O.nouvel_id(e["equipes"], "E", 2)
                valider({**e, "equipes": {**e["equipes"], i: {"nom": f"Équipe {int(i.split('-')[1])}", "antenne": ""}}}, "Équipe ajoutée, sans antenne pour l'instant.")
            vides = [i for i in e["equipes"] if not any(x.get("equipe") == i for x in e["affectations"].values())]
            s_q = st.selectbox("Supprimer une équipe vide", vides, index=None, format_func=lambda i: e["equipes"][i]["nom"], key=f"org_q_sup_{V}",
                               placeholder="Choisir…" if vides else "Aucune équipe vide")
            if st.button("Supprimer l'équipe", disabled=not (s_q and edition), key=f"org_q_supb_{V}"):
                valider({**e, "equipes": {i: q for i, q in e["equipes"].items() if i != s_q}}, f"{e['equipes'][s_q]['nom']} supprimée.")

# ============================================================================= AFFECTATIONS
with t_aff:
    libres = {pr: len([i for i in O.candidats(e, pr) if i not in e["affectations"]]) for pr in O.TERRAIN + [O.CHEF]}
    vacants = besoins.set_index("Profil")["Postes vacants"]
    kpi_row([(f"{lib} : libres / postes vacants", f"{libres[pr]} / {int(vacants[pr])}", None)
             for pr, lib in (("Ingénieur", "Ingénieurs"), ("Technicien", "Techniciens"), ("Chauffeur", "Chauffeurs"), (O.CHEF, "Chefs"))])
    with st.expander("✨ Proposition automatique pour les postes vacants", expanded=not e["affectations"]):
        n_prop, lignes = O.proposer_affectations(e)
        if lignes.empty:
            st.info("Aucun poste vacant ne peut être pourvu avec les agents libres.")
        else:
            st.caption(f"{len(lignes)} affectation(s) possible(s). Chaque agent reste d'abord dans la zone où il travaille déjà ; "
                       f"{int((lignes['Changement de zone'] == 'Oui').sum())} devraient changer de zone. Les postes déjà pourvus ne changent pas et les chefs "
                       "d'antenne ne sont pas proposés. Vérifiez la liste avant d'appliquer.")
            tableau(lignes, "org_prop", "Proposition d'affectation", "AER_proposition_affectations", filtres=["Antenne", "Changement de zone"], recherche=True, hauteur=320,
                    unite="affectation(s)")
            if st.button("✅ Appliquer toute la proposition", type="primary", disabled=not edition, key=f"org_prop_ok_{V}"):
                valider(n_prop, f"{len(lignes)} affectation(s) enregistrée(s).")

    section_title("AFFECTER DANS UNE ANTENNE")
    c1, c2 = st.columns([1, 1.6], vertical_alignment="bottom")
    f_ant = c1.selectbox("Antenne", list(NOMS) + ([""] if any(not q["antenne"] for q in e["equipes"].values()) else []), key="org_f_ant",
                         format_func=lambda i: NOMS.get(i, "Équipes sans antenne"))
    depl = c2.toggle("Proposer aussi les agents déjà en poste (pour les déplacer)", key="org_f_depl", help="L'ancien poste d'un agent déplacé devient vacant : il n'occupe jamais deux postes.")
    equipes_a = [i for i, q in e["equipes"].items() if q["antenne"] == f_ant]

    def champ(zone, libelle_, profil, cible):
        t = O.titulaire(e, cible.get("equipe", ""), cible.get("poste", ""), cible.get("antenne", ""))
        opts = [""] + O.candidats(e, profil, t, depl)
        pid = zone.selectbox(libelle_, opts, opts.index(t), key=f"org_f_{cible.get('equipe') or cible['antenne']}_{libelle_}_{depl}_{V}", disabled=not edition,
                             format_func=lambda i: nom_agent(i) + (f" (actuellement : {O.poste_de(e, i)})" if i and i != t and i in e["affectations"] else ""))
        return {"pid": pid, **cible}

    if not equipes_a and not f_ant:
        st.info("Créez d'abord une antenne.")
    else:
        with st.form(f"org_aff_{f_ant}_{V}"):
            demandes = []
            if f_ant:
                st.markdown(f"**Direction de l'antenne {NOMS[f_ant]}**")
                demandes.append(champ(st.columns([1, 3])[0], O.CHEF, O.CHEF, {"antenne": f_ant}))
            if not equipes_a:
                st.info("Cette antenne n'a pas encore d'équipe (onglet « Équipes »).")
            for i in equipes_a:
                st.markdown(f"**{e['equipes'][i]['nom']}**")
                demandes += [champ(z, poste, profil, {"equipe": i, "poste": poste}) for z, (poste, profil) in zip(st.columns(4), O.POSTES.items())]
            ok_aff = st.form_submit_button("💾 Enregistrer les affectations", type="primary", disabled=not edition)
        if ok_aff:
            n, err = O.affecter(e, demandes)
            if err:
                erreurs(err)
            elif n["affectations"] == e["affectations"]:
                st.info("Aucun changement.")
            else:
                valider(n, f"Affectations enregistrées pour {NOMS.get(f_ant, 'les équipes sans antenne')}.")
    section_title("TOUS LES POSTES")
    tableau(postes, "org_postes", "Postes et affectations", "AER_affectations", filtres=["Antenne", "Poste", "État"], recherche=True, hauteur=420, unite="poste(s)",
            tri=["Antenne", "Équipe", "Poste", "Agent"], style=lambda d: style_map(d.style, lambda v: f"color:{RED};font-weight:600" if v == "À pourvoir" else "", subset=["État"]))

# ============================================================================= COORDINATION ET SUPPORT
with t_coord:
    coord = personnel[(personnel["Catégorie"] == "Coordination et support")]
    c_act = coord[coord["Statut"] == "Actif"]
    voulu = {pr: e["besoins"].get(pr) for pr in O.COORDINATION}
    cible = sum(v for v in voulu.values() if v)
    kpi_row([("Agents en fonction", str(len(c_act)), None), ("Profils représentés", str(c_act["Profil"].nunique()), None),
             ("Effectif souhaité", str(cible) if cible else "À définir", None),
             ("À recruter", str(sum(max((v or 0) - int((c_act["Profil"] == pr).sum()), 0) for pr, v in voulu.items())) if cible else "—", None)])
    st.caption("Ce personnel n'est rattaché à aucune antenne ni équipe : il n'est donc jamais proposé dans l'onglet « Affectations ».")
    tableau(coord.drop(columns=["Affectation", "Ancienne antenne", "Catégorie"]), "org_coord", "Personnel de coordination et de support", "AER_coordination_support",
            filtres=["Profil", "Statut"], recherche=True, hauteur=360, tri=["Nom", "Prénom", "Profil", "Fonction"], classement="nom, puis prénom", unite="agent(s)")
    section_title("EFFECTIF SOUHAITÉ PAR PROFIL")
    st.caption("Aucun effectif cible n'a été fixé pour ce personnel : renseignez-le pour obtenir les recrutements nécessaires. Laissez vide si le besoin n'est pas défini.")
    with st.form(f"org_bes_{V}"):
        base = pd.DataFrame({"Profil": O.COORDINATION, "Présents": [int((c_act["Profil"] == pr).sum()) for pr in O.COORDINATION],
                             "Souhaités": pd.array([voulu[pr] for pr in O.COORDINATION], dtype="Int64")})
        ed = st.data_editor(base, hide_index=True, width="stretch", disabled=["Profil", "Présents"], key=f"org_bes_ed_{V}", height=390,
                            column_config={"Souhaités": st.column_config.NumberColumn(min_value=0, max_value=500, step=1)})
        if st.form_submit_button("💾 Enregistrer l'effectif souhaité", type="primary", disabled=not edition):
            valider({**e, "besoins": {r["Profil"]: int(r["Souhaités"]) for _, r in ed.iterrows() if pd.notna(r["Souhaités"])}}, "Effectif souhaité enregistré.")
    if cible:
        b = pd.DataFrame([{"Profil": pr, "Souhaités": v, "Présents": int((c_act["Profil"] == pr).sum()),
                           "À recruter": max(v - int((c_act["Profil"] == pr).sum()), 0)} for pr, v in voulu.items() if v is not None])
        st.dataframe(b, width="stretch", hide_index=True)


# ============================================================================= ANCIENNE ORGANISATION
def ancienne_organisation():
    st.info("Organisation précédente (16 équipes, 9 antennes), conservée pour mémoire. La vue d'ensemble, les alertes, l'organigramme et le parc automobile "
            "s'appuient encore sur elle.")
    if eq is None or eq.empty:
        st.warning("Feuille « Données - Équipes » introuvable ou vide.")
        return
    STANDARD_ROLES = ["Ingénieur", "Technicien 1", "Technicien 2", "Chauffeur"]
    standard = eq[eq["Rôle"].isin(STANDARD_ROLES)]
    extra = eq[~eq["Rôle"].isin(STANDARD_ROLES)]
    total = len(standard)
    ok = int((standard["Statut"] == "OK").sum())
    manque = int((standard["Statut"] == "MANQUE").sum())
    kpi_row([
        ("Postes-types suivis (16 équipes × 4)", str(total), None),
        ("Postes pourvus", str(ok), None),
        ("Postes manquants", str(manque), None),
        ("Taux de couverture", f"{ok / total:.0%}" if total else "—", None),
    ])
    if not extra.empty:
        st.caption(f"+ {len(extra)} agent(s) en personnel additionnel (hors profil-type à 4 postes), "
                   "inclus dans le tableau ci-dessous mais exclus de ces indicateurs.")

    st.write("")
    section_title("ÉQUIPES PAR ZONE — FILTRES")

    c1, c2, c3, c4 = st.columns(4)
    antennes = sorted(eq["Antenne"].dropna().unique())
    zones = sorted(eq["Zone"].dropna().unique()) if "Zone" in eq.columns else []
    roles = sorted(eq["Rôle"].dropna().unique())
    f_antenne = c1.multiselect("Antenne", antennes, default=[])
    f_zone = c2.multiselect("Zone", zones, default=[], disabled=not zones)
    f_role = c3.multiselect("Rôle", roles, default=[])
    f_statut = c4.multiselect("Statut", ["OK", "MANQUE"], default=[])

    c5, c6 = st.columns(2)
    postes = sorted(eq["Poste (fichier RH)"].dropna().unique()) if "Poste (fichier RH)" in eq.columns else []
    f_poste = c5.multiselect("Poste (fichier RH)", postes, default=[], disabled=not postes)
    f_search = c6.text_input("Rechercher un nom")

    view = eq.copy()
    if f_antenne:
        view = view[view["Antenne"].isin(f_antenne)]
    if f_zone:
        view = view[view["Zone"].isin(f_zone)]
    if f_role:
        view = view[view["Rôle"].isin(f_role)]
    if f_statut:
        view = view[view["Statut"].isin(f_statut)]
    if f_poste:
        view = view[view["Poste (fichier RH)"].isin(f_poste)]
    if f_search:
        view = view[view["Nom"].astype(str).str.contains(f_search, case=False, na=False)]

    st.caption(f"{len(view)} ligne(s) affichée(s) sur {len(eq)}")

    def style_statut(v):
        if v == "OK":
            return f"background-color:#D9EAD3;color:{GREEN};font-weight:600"
        if v == "MANQUE":
            return f"background-color:#F8D7DA;color:{RED};font-weight:600"
        return ""

    tableau(view, "equipes", "Équipes terrain par zone", "AER_equipes_terrain", hauteur=460, tri=["Antenne", "Zone", "Rôle", "Nom", "Statut"],
            style=lambda d: style_map(d.style, style_statut, subset=["Statut"]),
            deja=decrire({"Antenne": f_antenne, "Zone": f_zone, "Rôle": f_role, "Statut": f_statut, "Poste": f_poste, "Nom contient": f_search}))

    st.write("")
    c1, c2 = st.columns(2)
    with c1:
        by_role = eq[eq["Statut"] == "MANQUE"].groupby(
            eq["Rôle"].str.replace(r" \d$", "", regex=True), as_index=False
        ).size()
        fig = px.bar(by_role.sort_values("size", ascending=False), x="Rôle", y="size",
                     color_discrete_sequence=[RED], title="Postes manquants, par profil")
        fig = plotly_base_layout(fig, legend=False)
        fig.update_layout(yaxis_title="Manques")
        st.plotly_chart(fig, width="stretch")
    with c2:
        by_antenne = eq[eq["Statut"] == "MANQUE"].groupby("Antenne", as_index=False).size()
        fig = px.bar(by_antenne.sort_values("size", ascending=False), x="Antenne", y="size",
                     color_discrete_sequence=[BLUE], title="Postes manquants, par antenne")
        fig = plotly_base_layout(fig, legend=False)
        fig.update_layout(yaxis_title="Manques")
        st.plotly_chart(fig, width="stretch")

    st.write("")
    section_title("PERSONNEL NON AFFECTÉ À UNE ÉQUIPE")
    unassigned = unassigned_effectif
    if unassigned is not None and not unassigned.empty:
        c1, c2 = st.columns([2, 1])
        with c1:
            tableau(unassigned, "non_affectes", "Personnel non affecté à une équipe", "AER_personnel_non_affecte", filtres=["Profil"], recherche=True,
                    hauteur=380, unite="agent(s)")
        with c2:
            if "Profil" in unassigned.columns:
                fig = px.pie(unassigned, names="Profil", hole=0.35, color_discrete_sequence=CATEGORICAL,
                             title="Profils disponibles")
                fig = plotly_base_layout(fig, height=320)
                st.plotly_chart(fig, width="stretch")
    else:
        st.info("Aucun personnel non affecté trouvé dans ce classeur.")


with t_anc:
    ancienne_organisation()

render_sidebar_footer(data.generated_on)
