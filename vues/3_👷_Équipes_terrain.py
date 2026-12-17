import pandas as pd
import plotly.express as px
import streamlit as st

from utils import organisation as O
from utils import referentiel as R
from utils.qualite import bandeau
from utils.auth import peut_modifier, utilisateur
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

data = get_data(brut=True)  # cette page compose l'organisation : elle part toujours du classeur
if data is None:
    st.stop()

st.title("👷 Personnel, antennes et équipes")
bandeau("equipes")
eq, unassigned_effectif = get_effective_roster(data.equipes_rows, data.unassigned)
sites = data.sites
if sites is None or sites.empty:
    st.warning("Feuille « Données sites » introuvable ou vide : les antennes ne peuvent pas être construites.")
    st.stop()
sites = sites.reset_index(drop=True)

e = O.lire(data.equipes_rows, data.unassigned)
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
t_bord, t_une, t_neuf, t_liste, t_ant, t_eq, t_aff, t_coord, t_anc = st.tabs([
    "📊 Tableau de bord", "🎯 Affecter une antenne", "➕ Nouveau personnel", "📋 Liste du personnel", "📍 Antennes et zones", "👷 Équipes", "🔗 Tous les postes",
    "🏛️ Coordination et support", "🗂️ Ancienne organisation"],
    key="org_onglet", on_change="rerun")  # onglet suivi : sans cela, la première action ramenait au tableau de bord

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
        alertes.insert(0, "**Répartition des zones à faire** : composez les antennes puis confirmez dans l'onglet « Antennes et zones »." if not e["zones"] else
                       "**Répartition des zones non confirmée** (onglet « Antennes et zones »).")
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

# ============================================================================= AFFECTER UNE ANTENNE
def panneau_antenne() -> None:
    """Une antenne à la fois : ses équipes, puis tous ses postes, du chef d'antenne aux chauffeurs."""
    if not e["antennes"]:
        st.info("Créez d'abord une antenne (onglet « Antennes et zones »).")
        return
    avancement = postes.assign(ok=postes["État"] == "Pourvu").groupby("Antenne")["ok"].agg(["sum", "size"])
    nb_eq = {i: sum(q["antenne"] == i for q in e["equipes"].values()) for i in NOMS}
    f_ant = st.selectbox("Antenne à pourvoir", list(NOMS), key="org_f_ant",
                         format_func=lambda i: f"{NOMS[i]} — {nb_eq[i]} équipe(s), {int(avancement.at[NOMS[i], 'sum'])} / {int(avancement.at[NOMS[i], 'size'])} postes pourvus")
    equipes_a = [i for i, q in e["equipes"].items() if q["antenne"] == f_ant]
    libres_eq = sum(not q["antenne"] for q in e["equipes"].values())

    section_title(f"1. ÉQUIPES DE L'ANTENNE {NOMS[f_ant]}")
    with st.form(f"org_une_eq_{f_ant}_{V}", border=False):
        c1, c2, c3 = st.columns([1, 1.2, 2.6], vertical_alignment="bottom")
        n_eq = c1.number_input("Nombre d'équipes", 0, len(equipes_a) + libres_eq, len(equipes_a), key=f"org_une_n_{f_ant}_{V}")
        ok_eq = c2.form_submit_button("💾 Enregistrer le nombre", disabled=not edition, width="stretch")
        c3.caption(f"{int((rattachement == f_ant).sum())} site(s) rattaché(s) · {libres_eq} équipe(s) encore sans antenne." + ("" if libres_eq else
                   " Pour en ajouter ici, réduisez d'abord une autre antenne.") + " Une équipe retirée garde ses membres.")
    if ok_eq and n_eq != len(equipes_a):
        valider(O.placer_equipes(e, {**nb_eq, f_ant: int(n_eq)}), f"{NOMS[f_ant]} : {int(n_eq)} équipe(s).")

    section_title("2. PERSONNEL, DU CHEF D'ANTENNE AUX CHAUFFEURS")
    c1, c2 = st.columns(2)
    depl = c1.toggle("Proposer aussi les agents en poste dans une autre antenne", key="org_f_depl", help="L'ancien poste d'un agent déplacé devient vacant : il n'occupe jamais deux postes.")
    autre = c2.toggle("Proposer aussi les agents d'un autre profil", key="org_f_autre", help="L'agent choisi prend le profil du poste. Par exemple, un ingénieur nommé chef d'antenne devient « Chef d'antenne ».")
    cibles = [("Chef d'antenne", O.CHEF, {"antenne": f_ant})] + [(poste, profil, {"equipe": i, "poste": poste}) for i in equipes_a for poste, profil in O.POSTES.items()]
    cle = lambda lib, c: f"org_f_{c.get('equipe') or c['antenne']}_{lib}_{V}"  # noqa: E731
    actuels = {cle(lib, c): O.titulaire(e, c.get("equipe", ""), c.get("poste", ""), c.get("antenne", "")) for lib, _, c in cibles}
    for x, t in actuels.items():
        st.session_state.setdefault(x, t)
    choix = {x: st.session_state[x] for x in actuels}
    ici = set(actuels.values()) - {""}

    def champ(zone, lib, profil, c) -> None:
        x = cle(lib, c)
        pris = {p for y, p in choix.items() if p and y != x}  # un agent choisi ici disparaît des autres listes
        profils = [profil] + ([p for p in O.PROFILS if p != profil] if autre else [])
        ids = [i for pr in profils for i in O.candidats(e, pr, deja_affectes=True) if i not in pris and (depl or i in ici or i not in e["affectations"])]
        opts = [""] + ids + ([choix[x]] if choix[x] and choix[x] not in ids else [])

        def lire(i: str) -> str:
            if not i:
                return "— poste vacant —"
            p, poste = e["personnel"][i], O.poste_de(e, i)
            notes = ([p["profil"]] if p["profil"] != profil else []) + ([f"actuellement : {poste}"] if poste and i != actuels[x] else [])
            return O.nom_complet(p) + (f" ({' ; '.join(notes)})" if notes else "")

        zone.selectbox(lib, opts, key=x, format_func=lire, disabled=not edition)
        if len(opts) == 1:
            zone.caption("Aucun agent libre de ce profil.")

    with st.container(border=True):
        st.markdown(f"**Direction de l'antenne {NOMS[f_ant]}**")
        champ(st.columns([1, 2])[0], *cibles[0])
    if not equipes_a:
        st.info("Cette antenne n'a pas encore d'équipe : indiquez leur nombre à l'étape 1 pour affecter ingénieurs, techniciens et chauffeurs.")
    for i in equipes_a:
        with st.container(border=True):
            st.markdown(f"**{e['equipes'][i]['nom']}**")
            for zone, c in zip(st.columns(4), [x for x in cibles if x[2].get("equipe") == i]):
                champ(zone, *c)

    demandes = [{"pid": choix[cle(lib, c)], **c} for lib, _, c in cibles]
    changes = [(lib, c, actuels[cle(lib, c)], choix[cle(lib, c)]) for lib, _, c in cibles if actuels[cle(lib, c)] != choix[cle(lib, c)]]

    def completer() -> None:
        d, err = O.affecter(e, demandes, True)
        if not err:
            n, _ = O.proposer_affectations(d, f_ant)
            for lib, _p, c in cibles[1:]:
                st.session_state[cle(lib, c)] = O.titulaire(n, c["equipe"], c["poste"])

    def annuler() -> None:
        st.session_state.update(actuels)

    if changes:
        st.markdown(f"**{len(changes)} changement(s) à enregistrer**")
        st.dataframe(pd.DataFrame([{"Équipe": e["equipes"][c["equipe"]]["nom"] if c.get("equipe") else "Direction", "Poste": lib, "Avant": nom_agent(a), "Après": nom_agent(b),
                                    "Profil": f"{e['personnel'][b]['profil']} → {O.POSTES.get(lib, O.CHEF)}" if b and e["personnel"][b]["profil"] != O.POSTES.get(lib, O.CHEF) else "Inchangé",
                                    "Poste quitté": O.poste_de(e, b) or "—"} for lib, c, a, b in changes]), width="stretch", hide_index=True)
        st.caption("⚠️ Rien n'est encore enregistré : changer d'antenne ou d'onglet du menu abandonne ces choix.")
    c1, c2, c3 = st.columns([1.3, 1.5, 1])
    ok = c1.button("💾 Enregistrer les affectations", type="primary", disabled=not (edition and changes), width="stretch", key=f"org_une_ok_{V}")
    c2.button("✨ Compléter avec les agents libres", on_click=completer, disabled=not (edition and equipes_a), width="stretch", key=f"org_une_auto_{V}",
              help="Remplit les postes d'équipe vacants de cette antenne, d'abord avec les agents déjà dans la zone. Vous vérifiez avant d'enregistrer. Le chef d'antenne reste à votre choix.")
    c3.button("Annuler les choix", on_click=annuler, disabled=not changes, width="stretch", key=f"org_une_non_{V}")
    if ok:
        n, err = O.affecter(e, demandes, True)
        erreurs(err) if err else valider(n, f"{NOMS[f_ant]} : {len(changes)} changement(s) d'affectation enregistré(s).")


with t_une:
    panneau_antenne()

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
                suite = {"Équipes": "Affectez-le dans l'onglet « Affecter une antenne ».", "Chefs d'antenne": "Affectez-le dans l'onglet « Affecter une antenne »."}
                valider(n, f"{O.nom_complet(n['personnel'][pid])} créé ({f_pro}, {pid}). "
                           + suite.get(O.categorie(f_pro), "Il figure dans l'onglet « Coordination et support »."))
    st.caption("Le profil décide du type de poste. **Ingénieur, technicien et chauffeur** rejoignent une équipe ; un **chef d'antenne** dirige une antenne sans être "
               "dans une équipe ; tous les **autres profils** relèvent de la coordination et du support.")

# ============================================================================= LISTE DU PERSONNEL
with t_liste:
    section_title("ENSEMBLE DU PERSONNEL")
    mode = st.segmented_control("Affichage", ["✏️ Modifier", "📋 Consulter et exporter"], default="✏️ Modifier", key="org_l_mode", label_visibility="collapsed")
    lst = personnel.assign(Situation=personnel["Affectation"].map(lambda a: "Non affecté" if a == "Non affecté" else "Coordination et support"
                                                                  if a == "Coordination et support" else "En poste"))
    if mode == "📋 Consulter et exporter":
        tableau(lst, "org_pers", "Personnel de l'AER", "AER_personnel", filtres=["Catégorie", "Profil", "Situation", "Statut"], recherche=True, hauteur=520,
                tri=["Nom", "Prénom", "Profil", "Affectation"], classement="nom, puis prénom", unite="agent(s)",
                config={"Affectation": st.column_config.TextColumn(width="medium")})
    else:
        # --- fiche d'un agent : les postes proposés suivent le profil choisi
        with st.container(border=True):
            st.markdown("**Modifier un agent : profil, fonction et affectation**")
            ids_f = sorted(e["personnel"], key=lambda i: cle_alpha(nom_agent(i)))
            qui_f = st.selectbox("Agent", ids_f, index=None, key=f"org_i_qui_{V}", placeholder="Tapez un nom…",
                                 format_func=lambda i: f"{nom_agent(i)} — {e['personnel'][i]['profil']} ({i})")
            if qui_f:
                ag, actuel = e["personnel"][qui_f], O.poste_de(e, qui_f)
                c1, c2, c3 = st.columns([1, 1.2, 1.8])
                i_pro = c1.selectbox("Profil", O.PROFILS, O.PROFILS.index(ag["profil"]), key=f"org_i_pro_{qui_f}_{V}", disabled=not edition)
                i_fon = c2.text_input("Fonction", ag["fonction"], key=f"org_i_fon_{qui_f}_{V}", disabled=not edition)
                ouverts = O.tous_les_postes(e, i_pro) if i_pro in O.TERRAIN + [O.CHEF] and ag["statut"] == "Actif" else {}
                tenus = {lib: O.titulaire(e, x.get("equipe", ""), x.get("poste", ""), x.get("antenne", "") if not x.get("equipe") else "") for lib, x in ouverts.items()}
                opts = [""] + sorted(ouverts, key=lambda lib: bool(tenus[lib]) and tenus[lib] != qui_f)  # postes libres d'abord
                sans = "Non affecté" if ouverts else "Agent inactif : aucun poste" if ag["statut"] != "Actif" else "Profil à préciser : aucun poste" \
                    if i_pro == O.A_PRECISER else "Coordination et support (sans antenne)"
                i_aff = c3.selectbox("Affectation", opts, opts.index(actuel) if actuel in opts else 0, key=f"org_i_aff_{qui_f}_{i_pro}_{V}",
                                     disabled=not (edition and ouverts), format_func=lambda x: sans if not x else x + (
                                         f" — tenu par {nom_agent(tenus[x])}" if tenus[x] and tenus[x] != qui_f else ""))
                if actuel and i_aff != actuel:
                    st.caption(f"Poste actuel : {actuel}. Il deviendra vacant.")
                if i_aff and tenus[i_aff] not in ("", qui_f):
                    st.warning(f"Ce poste est tenu par **{nom_agent(tenus[i_aff])}**, qui se retrouvera sans affectation si vous enregistrez.")
                if st.button("💾 Enregistrer cet agent", type="primary", key=f"org_i_ok_{qui_f}_{V}", disabled=not edition or (
                        i_pro == ag["profil"] and " ".join(i_fon.split()) == ag["fonction"] and i_aff == actuel)):
                    n, err, liberes = O.modifier_agents(e, {qui_f: {**ag, "profil": i_pro, "fonction": i_fon, "affectation": ouverts.get(i_aff, {})}}, remplacer=True)
                    erreurs(err) if err else valider(n, f"{nom_agent(qui_f)} mis à jour : {i_pro}, {i_aff or sans.lower()}."
                                                     + (f" Sans affectation désormais : {', '.join(liberes)}." if liberes else ""))

        st.markdown("**Modifier plusieurs agents dans le tableau**")
        c1, c2, c3 = st.columns(3)
        m_pro = c1.multiselect("Profil", [p for p in O.PROFILS if (lst["Profil"] == p).any()], key=f"org_l_pro_{V}")
        m_sit = c2.multiselect("Situation", sorted(lst["Situation"].unique()), key=f"org_l_sit_{V}")
        m_q = cle_alpha(c3.text_input("Rechercher un agent", key=f"org_l_q_{V}"))
        vue = lst[(lst["Profil"].isin(m_pro) if m_pro else True) & (lst["Situation"].isin(m_sit) if m_sit else True)
                  & (lst["Nom"] + " " + lst["Prénom"] + " " + lst["Fonction"] + " " + lst["N°"]).map(cle_alpha).str.contains(m_q, regex=False)]
        st.caption(f"{len(vue)} agent(s). Double-cliquez dans une case pour la modifier : le **profil** et l'**affectation** se choisissent dans une liste. Enregistrez avant de changer de filtre.")
        EDITABLES = {"Nom": "nom", "Prénom": "prenom", "Profil": "profil", "Fonction": "fonction", "Matricule": "matricule", "Statut": "statut", "Observations": "observations"}
        SANS_POSTE, postes_l = ["Non affecté", "Coordination et support"], O.tous_les_postes(e)
        with st.form(f"org_l_form_{V}", border=False):
            avant = vue[["N°", "Nom", "Prénom", "Profil", "Fonction", "Affectation", "Matricule", "Statut", "Observations"]].reset_index(drop=True)
            apres = st.data_editor(avant, hide_index=True, width="stretch", height=520, key=f"org_l_ed_{V}_{'|'.join(m_pro + m_sit)}_{m_q}",
                                   disabled=["N°"] if edition else True, column_config={
                                       "Profil": st.column_config.SelectboxColumn("Profil ✏️", options=O.PROFILS, required=True, width="medium"),
                                       "Statut": st.column_config.SelectboxColumn(options=["Actif", "Inactif"], required=True,
                                                                                  help="Inactif : départ, détachement… L'agent reste dans la liste mais ne peut plus être affecté."),
                                       "Nom": st.column_config.TextColumn(required=True), "Affectation": st.column_config.SelectboxColumn("Affectation ✏️", options=SANS_POSTE + list(postes_l), required=True, width="large",
                                                                                       help="Le poste doit correspondre au profil de l'agent et être libre.")})
            if st.form_submit_button("💾 Enregistrer les modifications", type="primary", disabled=not edition):
                a_, b_ = avant.fillna("").astype(str), apres.fillna("").astype(str)
                change = {b_.at[i, "N°"]: {c: b_.at[i, col] for col, c in EDITABLES.items()} for i in b_.index if not a_.loc[i].equals(b_.loc[i])}
                for i in b_.index:
                    if a_.at[i, "Affectation"] != b_.at[i, "Affectation"]:
                        change[b_.at[i, "N°"]]["affectation"] = postes_l.get(b_.at[i, "Affectation"], {})
                if not change:
                    st.info("Aucune modification à enregistrer.")
                else:
                    n, err, liberes = O.modifier_agents(e, change)
                    erreurs(err) if err else valider(n, f"{len(change)} agent(s) mis à jour." + (
                        f" Poste libéré, car il ne correspond plus au profil ou au statut : {', '.join(liberes)}." if liberes else ""))
        st.caption("Si le nouveau profil ne correspond plus au poste occupé, l'agent quitte ce poste et redevient disponible. Pour échanger deux agents, "
                   "changez leurs deux lignes puis enregistrez une seule fois.")
    with st.expander("🗑️ Supprimer définitivement un agent (doublon ou erreur de saisie)"):
        st.caption("Pour un départ, préférez le statut « Inactif », qui garde la trace de l'agent.")
        ids = sorted(e["personnel"], key=lambda i: cle_alpha(nom_agent(i)))
        qui = st.selectbox("Agent", ids, index=None, format_func=lambda i: f"{nom_agent(i)} — {e['personnel'][i]['profil']} ({i})", key=f"org_m_qui_{V}",
                           placeholder="Choisir un agent…")
        if qui:
            sur = st.checkbox(f"Je confirme la suppression de {nom_agent(qui)}", key=f"org_m_sup_{qui}_{V}")
            if st.button("Supprimer", disabled=not (sur and edition), key=f"org_m_supb_{qui}_{V}"):
                valider(O.supprimer_agent(e, qui), f"{nom_agent(qui)} supprimé.")

# ============================================================================= ANTENNES ET ZONES
@st.fragment
def composer_zones():
    """Brouillon à l'écran : rien n'est enregistré avant « Enregistrer le brouillon » ou « Confirmer »."""
    terr = O.territoires(sites)
    LIB, NBS = terr.set_index("cle")["libelle"].to_dict(), terr.set_index("cle")["sites"].to_dict()
    par_niveau = {niv: terr.loc[terr["niveau"] == niv, "cle"].tolist() for niv in O.NIVEAUX}

    def cle_w(i, niv):
        return f"org_z_{i}_{niv}_{V}"

    def choisis(i):
        return [c for niv in O.NIVEAUX for c in st.session_state.get(cle_w(i, niv), [c for c, a in e["zones"].items() if a == i and O.niveau_de(c) == niv])]

    brouillon = {i: choisis(i) for i in NOMS}
    prises = {c: i for i, cs in brouillon.items() for c in cs}
    apercu, libres_z = O.rattacher(sites, prises), O.sites_libres(sites, prises)
    for i, nom in NOMS.items():
        x = sites[apercu == i]
        with st.container(border=True):
            c0, *cols = st.columns([1.1, 1.3, 1.3, 1.3])
            c0.markdown(f"**{nom}**  \n{len(x)} site(s)  \n" + f"{x['Puissance (kWc)'].sum():,.1f} kWc".replace(",", " ").replace(".", ","))
            for col, niv in zip(cols, O.NIVEAUX):
                col.multiselect(f"{niv}s", [c for c in par_niveau[niv] if prises.get(c) == i or (c not in prises and c in libres_z)], [c for c, a in e["zones"].items() if a == i and O.niveau_de(c) == niv and c in LIB],
                                format_func=lambda c: f"{LIB[c]} · {NBS[c]}", key=cle_w(i, niv), placeholder="Choisir…", disabled=not edition,
                                select_all=False, filter_mode="prefix", wrap=True)  # « Nord » + Entrée ne doit choisir que le Nord
    st.caption("Le nombre à côté de chaque nom est son nombre total de sites. **Ce qui est déjà pris disparaît de toutes les listes** : une région choisie retire ses "
               "départements et ses arrondissements, un département choisi retire ses arrondissements. Pour partager une région entre plusieurs antennes, "
               "choisissez ses départements au lieu de la région entière.")
    partiels = [f"**{LIB[c]}** ({libres_z[c]} site(s) restant(s) sur {NBS[c]})" for niv in O.NIVEAUX[:2] for c in par_niveau[niv]
                if c not in prises and 0 < libres_z.get(c, 0) < NBS[c]]
    if partiels:
        st.info("Déjà partagé en partie : " + ", ".join(partiels) + ". Choisir ce nom ne donnera que les sites restants.")

    section_title("APERÇU DE LA RÉPARTITION")
    p = pd.to_numeric(sites["Puissance (kWc)"], errors="coerce").fillna(0)
    lignes = [{"Antenne": nom, "Sites": int((apercu == i).sum()), "Part des sites": float((apercu == i).mean()), "Puissance (kWc)": round(float(p[apercu == i].sum()), 1),
               **{ph: int(((apercu == i) & (sites["Phase"] == ph)).sum()) for ph in ("Phase 1", "Phase 2", "Phase 3")}} for i, nom in {**NOMS, "": O.NON_RATTACHE}.items()]
    st.dataframe(pd.DataFrame(lignes), width="stretch", hide_index=True, column_config={"Part des sites": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)})
    orph = sites[apercu == ""]
    if len(orph):
        reste = orph.groupby("Région").size()
        st.warning(f"**{len(orph)} site(s) sans antenne** : " + ", ".join(f"{r} ({nb})" for r, nb in reste.items()) + ".")
    else:
        st.success(f"Les {len(sites)} sites ont une antenne.")
    modifie = {c: i for i, cs in brouillon.items() for c in cs} != e["zones"]
    malgre = st.checkbox(f"Confirmer même si {len(orph)} site(s) restent sans antenne", key=f"org_z_malgre_{V}", disabled=not edition) if len(orph) and e["antennes"] else True
    c1, c2, _ = st.columns([1.5, 1.2, 1])
    if c1.button("✅ Confirmer la répartition souhaitée", type="primary", width="stretch", key=f"org_z_ok_{V}",
                 disabled=not (edition and malgre and any(brouillon.values())) or (e["meta"].get("zones_validees") and not modifie)):
        n, err = O.definir_repartition(e, brouillon, True, (utilisateur() or {}).get("nom", ""), f"{pd.Timestamp.now(tz='Africa/Douala'):%d/%m/%Y à %H:%M}")
        erreurs(err) if err else valider(n, f"Répartition confirmée : {len(sites) - len(orph)} site(s) sur {len(sites)} dans {sum(1 for c in brouillon.values() if c)} antenne(s)."
                                         " Vous pouvez placer les équipes.")
    if c2.button("💾 Enregistrer le brouillon", width="stretch", key=f"org_z_br_{V}", disabled=not (edition and modifie)):
        n, err = O.definir_repartition(e, brouillon)
        erreurs(err) if err else valider(n, "Brouillon enregistré. La répartition n'est pas encore confirmée.")


def publication():
    """Rend l'organisation composée ici valable pour toutes les pages, à partir d'une date."""
    section_title("APPLIQUER À TOUTE LA PLATEFORME")
    active = R.version_a(e)
    composee = bool(active and active["source"] == R.COMPOSEE)
    if composee:
        st.success(f"✅ Les autres pages utilisent l'organisation composée ici (version {active['id']}, en vigueur depuis le {pd.Timestamp(active['du']):%d/%m/%Y}).")
        if active["zones"] != e["zones"] or active["antennes"] != e["antennes"]:
            st.warning("Les antennes ou les zones ont changé depuis cette version. Les autres pages gardent l'ancien découpage jusqu'à une nouvelle publication.")
    else:
        st.info("Les autres pages utilisent encore l'organisation du classeur (9 antennes, 16 équipes).")
    a_venir = [(i, v) for i, v in e["versions"].items() if pd.Timestamp(v["du"]) > pd.Timestamp.now(tz="Africa/Douala").tz_localize(None)]
    for i, v in a_venir:
        st.info(f"La version {i} ({R.LIBELLES[v['source']].lower()}) prendra effet le {pd.Timestamp(v['du']):%d/%m/%Y}.")
    st.caption("Les antennes et les zones sont figées à la publication. Les équipes et les agents restent à jour sans nouvelle publication. Rien n'est effacé : "
               "chaque version reste dans l'historique et vous pouvez revenir à l'organisation du classeur.")
    blocages = R.obstacles(e, sites)
    for b in blocages:
        st.markdown(f"- ⏳ {b}")
    libres = int((rattachement == "").sum())
    if not blocages:
        if libres:
            st.warning(f"{libres} site(s) n'ont pas d'antenne : ils apparaîtront partout sous « {O.NON_RATTACHE} ».")
        with st.expander("Voir ce qui change pour les sites"):
            projet = {"source": R.COMPOSEE, "antennes": e["antennes"], "zones": e["zones"]}
            tableau(R.comparer(sites, active, projet), "org_pub", "Passage entre les deux découpages", "AER_passage_antennes", unite="passage(s)", totaux=["Sites", "Puissance (kWc)"])
    sources = [R.COMPOSEE] * (not blocages) + [R.CLASSEUR] * composee
    if sources:
        with st.form(f"org_pub_form_{V}"):
            c1, c2, c3 = st.columns([1.6, 1, 2])
            src = c1.selectbox("Organisation à appliquer", sources, format_func=R.LIBELLES.get, key=f"org_pub_src_{V}")
            du = c2.date_input("Date d'effet", pd.Timestamp.now(tz="Africa/Douala").date(), format="DD/MM/YYYY", key=f"org_pub_du_{V}")
            note = c3.text_input("Motif ou référence de la décision *", key=f"org_pub_note_{V}")
            if st.form_submit_button("📢 Appliquer à toute la plateforme", type="primary", disabled=not edition):
                n, vid, err = R.publier(e, src, du, note, (utilisateur() or {}).get("nom", ""), sites)
                erreurs(err) if err else valider(n, f"Version {vid} publiée : {R.LIBELLES[src].lower()}, à partir du {pd.Timestamp(du):%d/%m/%Y}.")
    if e["versions"]:
        st.dataframe(R.table_versions(e, sites), width="stretch", hide_index=True,
                     column_config={c: st.column_config.DateColumn(format="DD/MM/YYYY") for c in ("Du", "Au")})


with t_ant:
    section_title("RÉPARTITION DES RÉGIONS, DÉPARTEMENTS ET ARRONDISSEMENTS")
    if e["meta"].get("zones_validees"):
        st.success(f"✅ Répartition confirmée le {e['meta'].get('confirme_le') or '—'}" + (f" par {e['meta']['confirme_par']}" if e["meta"].get("confirme_par") else "")
                   + ". Pour la changer, modifiez les zones puis confirmez à nouveau.")
    else:
        st.info("Choisissez vous-même les territoires de chaque antenne, contrôlez l'aperçu, puis cliquez sur **« Confirmer la répartition souhaitée »**."
                + (" Un brouillon est enregistré." if e["zones"] else ""))
    if not NOMS:
        st.warning("Créez d'abord une antenne ci-dessous.")
    composer_zones()

    section_title("CRÉER, RENOMMER OU SUPPRIMER UNE ANTENNE")
    st.caption("Confirmez la répartition ou enregistrez le brouillon avant : les choix non enregistrés seraient perdus.")
    c1, _ = st.columns(2)
    choix = c1.selectbox("Antenne", ["+"] + list(NOMS), key=f"org_a_{V}", format_func=lambda i: "➕ Créer une nouvelle antenne" if i == "+" else NOMS[i])
    neuve = choix == "+"
    a, cle = ({"nom": "", "type": "Antenne", "siege": ""} if neuve else e["antennes"][choix]), f"{choix}_{V}"
    with st.form(f"org_a_form_{cle}"):
        c1, c2, c3 = st.columns(3)
        a_nom = c1.text_input("Nom de l'antenne *", a["nom"], key=f"org_a_nom_{cle}")
        a_typ = c2.selectbox("Type", O.TYPES_ANTENNE, O.TYPES_ANTENNE.index(a["type"]), key=f"org_a_typ_{cle}")
        a_sie = c3.text_input("Ville du siège (facultatif)", a["siege"], key=f"org_a_sie_{cle}")
        if st.form_submit_button("➕ Créer l'antenne" if neuve else "💾 Enregistrer l'antenne", type="primary", disabled=not edition):
            n, aid, err = O.enregistrer_antenne(e, a_nom, a_typ, a_sie, "" if neuve else choix)
            erreurs(err) if err else valider(n, f"Antenne {n['antennes'][aid]['nom']} enregistrée." + (" Choisissez maintenant sa zone." if neuve else ""))
    if not neuve:
        with st.expander(f"🗑️ Supprimer l'antenne {a['nom']}"):
            nbq = sum(q["antenne"] == choix for q in e["equipes"].values())
            st.caption(f"Ses {int((rattachement == choix).sum())} site(s) deviendront non rattachés, ses {nbq} équipe(s) resteront constituées mais sans antenne, et son chef sera libéré.")
            sur = st.checkbox("Je confirme la suppression", key=f"org_a_sup_{cle}")
            if st.button("Supprimer l'antenne", disabled=not (sur and edition), key=f"org_a_supb_{cle}"):
                valider(O.supprimer_antenne(e, choix), f"Antenne {a['nom']} supprimée.")

    publication()

    section_title("SITES DE CHAQUE ANTENNE")
    par_ant = sites.drop(columns=["Antenne proposée", "Distance au centre antenne (km)"], errors="ignore")
    par_ant.insert(0, "Antenne", rattachement.map(NOMS).fillna(O.NON_RATTACHE))
    st.caption("D'après la dernière répartition enregistrée.")
    tableau(par_ant, "org_zone", "Sites par antenne", "AER_sites_par_antenne", filtres=["Antenne", "Phase", "Région", "Département"], recherche=True, hauteur=420,
            unite="site(s)", tri=["Antenne", "Nom du site", "Région", "Département", "Arrondissement"], totaux=["Puissance (kWc)"])

# ============================================================================= ÉQUIPES
with t_eq:
    section_title(f"RÉPARTITION DES {len(e['equipes'])} ÉQUIPES ENTRE LES ANTENNES")
    prop = O.proposer_equipes(e, sites)
    st.caption("Indiquez le nombre d'équipes de chaque antenne. Le bouton de calcul est facultatif ; sa règle : une équipe par antenne, puis chaque équipe restante va à l'antenne qui a le plus de sites par équipe. Il ne tient pas compte "
               "des distances, de l'état des routes ni de la sécurité : ajustez-la selon le terrain.")
    nb_sites = rattachement.value_counts()
    if not e["meta"].get("zones_validees"):
        st.info("Confirmez d'abord la répartition des zones (onglet « Antennes et zones ») : le nombre de sites par antenne en dépend.")
    with st.form(f"org_rep_{V}"):
        nombres, cols = {}, st.columns(4)
        for j, (i, nom) in enumerate(NOMS.items()):
            actuel = sum(q["antenne"] == i for q in e["equipes"].values())
            nombres[i] = cols[j % 4].number_input(f"{nom} · {int(nb_sites.get(i, 0))} sites", 0, 50, actuel, key=f"org_q_{i}_{V}", help=f"Calcul selon les sites : {prop[i]} équipe(s)")
        c1, c2, _ = st.columns([1.2, 1.6, 1.2])
        rep_ok = c1.form_submit_button("💾 Enregistrer la répartition", type="primary", disabled=not edition)
        rep_auto = c2.form_submit_button("⚖️ Calculer selon le nombre de sites", disabled=not edition or not e["zones"])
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
    with st.expander("✨ Proposition automatique pour les postes vacants", expanded=False):
        n_prop, lignes = O.proposer_affectations(e)
        if lignes.empty:
            st.info("Placez d'abord les équipes dans les antennes (onglet « Équipes »)." if all(not q["antenne"] for q in e["equipes"].values())
                    else "Aucun poste vacant ne peut être pourvu avec les agents libres.")
        else:
            st.caption(f"{len(lignes)} affectation(s) possible(s). Chaque agent reste d'abord dans la zone où il travaille déjà ; "
                       f"{int((lignes['Changement de zone'] == 'Oui').sum())} devraient changer de zone. Les postes déjà pourvus ne changent pas et les chefs "
                       "d'antenne ne sont pas proposés. Vérifiez la liste avant d'appliquer.")
            tableau(lignes, "org_prop", "Proposition d'affectation", "AER_proposition_affectations", filtres=["Antenne", "Changement de zone"], recherche=True, hauteur=320,
                    unite="affectation(s)")
            if st.button("✅ Appliquer toute la proposition", type="primary", disabled=not edition, key=f"org_prop_ok_{V}"):
                valider(n_prop, f"{len(lignes)} affectation(s) enregistrée(s).")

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
    st.caption("Ce personnel n'est rattaché à aucune antenne ni équipe : il n'est donc jamais proposé pour une équipe.")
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
    active = R.version_a(e)
    st.info("Organisation du classeur (16 équipes, 9 antennes), conservée pour mémoire. "
            + ("Les autres pages ne l'utilisent plus." if active and active["source"] == R.COMPOSEE else
               "Les autres pages s'appuient sur elle jusqu'à la publication de la nouvelle organisation (onglet « Antennes et zones »)."))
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
