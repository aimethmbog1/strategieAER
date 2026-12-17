"""Organisation du personnel de terrain : personnel, antennes et leurs zones, équipes, affectations.

Règles appliquées par ce module (et non par l'écran) :
- une équipe compte 1 ingénieur, 2 techniciens et 1 chauffeur ;
- un chef d'antenne n'est jamais membre d'une équipe ;
- le personnel de coordination et de support n'est affecté à aucune antenne ;
- un agent occupe au plus un poste, un poste est occupé par au plus un agent ;
- un territoire (région, département, arrondissement) appartient à une seule antenne ; le niveau le plus fin l'emporte.

Tout est conservé dans un seul registre (« rh_organisation ») : une modification concurrente est donc détectée d'un bloc, et deux
utilisateurs ne peuvent pas donner deux postes au même agent. Fonctions pures, sauf `lire` et `sauver`."""
from __future__ import annotations

import copy
import json
import re

import pandas as pd

from .tri import cle_alpha

REGISTRE = "rh_organisation"
NB_EQUIPES = 14
POSTES = {"Ingénieur": "Ingénieur", "Technicien 1": "Technicien", "Technicien 2": "Technicien", "Chauffeur": "Chauffeur"}
PAR_EQUIPE = {"Ingénieur": 1, "Technicien": 2, "Chauffeur": 1}
CHEF = "Chef d'antenne"
TERRAIN = list(PAR_EQUIPE)
COORDINATION = ["Directeur", "Sous-directeur", "Chef de service", "Cadre", "Coordonnateur", "Informaticien", "Comptable", "Logisticien / magasinier",
                "Secrétaire", "Agent de support"]
A_PRECISER = "À préciser"
PROFILS = TERRAIN + [CHEF] + COORDINATION + [A_PRECISER]
TYPES_ANTENNE = ["Antenne", "Annexe", "Direction générale"]
NIVEAUX = ["Région", "Département", "Arrondissement"]
NON_RATTACHE = "Non rattaché"
MANQUANT = "— MANQUANT —"
ANTENNES_DEPART = ["NORD", "EXTRÊME-NORD", "ADAMAOUA", "NORD-OUEST", "SUD-OUEST", "EST", "DIRECTION GÉNÉRALE", "SUD"]  # sans zone : l'utilisateur les compose
# zones que la première version plaçait d'office (voir `retirer_zones_d_office`)
_ANCIEN_DEPART = {"nord": "NORD", "extremenord": "EXTRÊME-NORD", "adamaoua": "ADAMAOUA", "nordouest": "NORD-OUEST", "ouest": "NORD-OUEST",
                  "sudouest": "SUD-OUEST", "littoral": "SUD-OUEST", "est": "EST", "centre": "DIRECTION GÉNÉRALE", "sud": "SUD"}
# antenne de l'ancienne organisation (16 équipes) → nouvelle antenne, pour proposer des affectations sans déplacer les agents
ORIGINES = {"extremenord": "EXTRÊME-NORD", "nord": "NORD", "nordouest": "NORD-OUEST", "adamaoua": "ADAMAOUA", "est": "EST", "sudcentre": "SUD",
            "sudouest": "SUD-OUEST", "sudouestnkonsamba": "SUD-OUEST", "yaounde": "DIRECTION GÉNÉRALE"}


def k(v) -> str:
    """Clé de comparaison : sans accents, majuscules, espaces ni tirets (« Haut Nkam » = « Haut-Nkam »)."""
    return cle_alpha(v).replace(" ", "")


def categorie(profil: str) -> str:
    return "Équipes" if profil in TERRAIN else "Chefs d'antenne" if profil == CHEF else "À préciser" if profil == A_PRECISER else "Coordination et support"


def nom_complet(p: dict) -> str:
    return f"{p.get('nom', '')} {p.get('prenom', '')}".strip()


# ============================================================================= état de départ
def separer_nom(texte: str) -> tuple[str, str]:
    """« YANGAI Bekolo Emmanuel » → (« YANGAI », « Bekolo Emmanuel ») : les mots en capitales du début forment le nom."""
    mots = str(texte).split()
    i = 0
    while i < len(mots) and mots[i] == mots[i].upper():
        i += 1
    return (" ".join(mots[:i]), " ".join(mots[i:])) if i else (mots[0] if mots else "", " ".join(mots[1:]))


def _profil_depart(role: str, poste: str) -> str:
    p, r = cle_alpha(poste), cle_alpha(role)
    if "chef" in p and "antenne" in p:
        return CHEF
    for mot, profil in (("ingenieur", "Ingénieur"), ("technicien", "Technicien"), ("chauffeur", "Chauffeur")):
        if r.startswith(mot):
            return profil
    for motif, profil in ((r"^directeur", "Directeur"), (r"^s d\b|sous directeur", "Sous-directeur"), ("secretaire", "Secrétaire"),
                          ("informaticien", "Informaticien"), ("agent de maitrise", "Technicien"), ("^ingenieur", "Ingénieur"), ("cadre", "Cadre")):
        if re.search(motif, p):
            return profil
    return A_PRECISER


def etat_depart(equipes: pd.DataFrame | None, pool: pd.DataFrame | None) -> dict:
    """Personnel repris du classeur, huit antennes sans zone et quatorze équipes sans antenne : toute la répartition revient à l'utilisateur."""
    e = {"personnel": {}, "antennes": {}, "zones": {}, "equipes": {}, "affectations": {}, "besoins": {}, "versions": {}, "meta": {"zones_validees": False, "version": 2}}
    lignes = []
    for d in (equipes, pool):
        if d is not None and len(d):
            lignes += d.to_dict("records")
    for x in lignes:
        nom = str(x.get("Nom") or "").strip()
        if not nom or nom == MANQUANT:
            continue
        n, pr = separer_nom(nom)
        poste = str(x.get("Poste (fichier RH)") or "").strip()
        i = nouvel_id(e["personnel"], "P", 3)
        e["personnel"][i] = {"nom": n, "prenom": pr, "profil": _profil_depart(str(x.get("Rôle") or x.get("Profil") or ""), poste),
                             "fonction": "" if poste in ("—", "Non renseigné") else poste, "matricule": "", "statut": "Actif",
                             "origine": str(x.get("Antenne") or "").strip() if pd.notna(x.get("Antenne")) else "", "observations": ""}
    for nom in ANTENNES_DEPART:
        i = nouvel_id(e["antennes"], "A", 2)
        e["antennes"][i] = {"nom": nom, "type": "Direction générale" if nom.startswith("DIRECTION") else "Antenne", "siege": ""}
    for n in range(1, NB_EQUIPES + 1):
        e["equipes"][f"E-{n:02d}"] = {"nom": f"Équipe {n}", "antenne": ""}
    return e


def retirer_zones_d_office(e: dict) -> dict:
    """Une organisation enregistrée avec la première version contenait des régions placées d'office : si l'utilisateur ne les a pas validées,
    elles sont retirées, ainsi que la répartition des équipes qui en découlait. Ce qu'il a saisi lui-même (agents, affectations, autres zones) reste."""
    if e["meta"].get("version") == 2:
        return e
    e = copy.deepcopy(e)
    e["meta"]["version"] = 2
    if not e["meta"].get("zones_validees"):
        e["zones"] = {c: a for c, a in e["zones"].items() if e["antennes"].get(a, {}).get("nom") != _ANCIEN_DEPART.get(c)}
        for q in e["equipes"].values():
            q["antenne"] = ""
    return e


def nouvel_id(objets: dict, prefixe: str, chiffres: int = 3) -> str:
    nums = [int(i.split("-")[1]) for i in objets if i.startswith(prefixe + "-")]
    return f"{prefixe}-{max(nums, default=0) + 1:0{chiffres}d}"


# ============================================================================= géographie
def geographie(sites: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par site avec les clés région / département / arrondissement et l'écriture la plus courante de chaque nom."""
    g = pd.DataFrame(index=sites.index)
    g["c1"] = sites["Région"].map(k)
    g["c2"] = g["c1"] + "|" + sites["Département"].map(k)
    g["c3"] = g["c2"] + "|" + sites["Arrondissement"].map(k)
    for c, col in (("c1", "Région"), ("c2", "Département"), ("c3", "Arrondissement")):
        t = pd.DataFrame({"c": g[c], "n": sites[col].astype(str).str.strip()}).groupby(["c", "n"]).size().reset_index(name="nb")
        t["soin"] = t["n"].map(lambda v: (sum(ord(x) > 127 for x in v), "-" in v, v != v.upper(), v[:1].isupper()))
        lib = t.sort_values(["nb", "soin"], ascending=False).drop_duplicates("c").set_index("c")["n"]
        g[col] = g[c].map(lib)
    return g


def territoires(sites: pd.DataFrame) -> pd.DataFrame:
    """Tous les territoires du parc : clé, niveau, libellé, nombre de sites et puissance."""
    g = geographie(sites).assign(p=pd.to_numeric(sites["Puissance (kWc)"], errors="coerce").fillna(0.0))
    out = []
    for niveau, c in zip(NIVEAUX, ("c1", "c2", "c3")):
        t = g.groupby(c).agg(Région=("Région", "first"), Département=("Département", "first"), Arrondissement=("Arrondissement", "first"),
                             sites=("p", "size"), kwc=("p", "sum")).reset_index(names="cle")
        t["niveau"] = niveau
        t["libelle"] = t["Région"] if c == "c1" else t["Département"] + " (" + t["Région"] + ")" if c == "c2" else \
            t["Arrondissement"] + " (" + t["Département"] + ", " + t["Région"] + ")"
        out.append(t[["cle", "niveau", "libelle", "sites", "kwc"]].sort_values("libelle", key=lambda s: s.map(cle_alpha)))
    return pd.concat(out, ignore_index=True)


def niveau_de(cle: str) -> str:
    return NIVEAUX[cle.count("|")]


def rattacher(sites: pd.DataFrame, zones: dict) -> pd.Series:
    """Identifiant d'antenne de chaque site (vide si aucun) : arrondissement, sinon département, sinon région."""
    g = geographie(sites)
    return g["c3"].map(zones).fillna(g["c2"].map(zones)).fillna(g["c1"].map(zones)).fillna("")


def sites_libres(sites: pd.DataFrame, zones: dict) -> dict[str, int]:
    """Nombre de sites encore sans antenne dans chaque territoire. Un territoire absent du résultat est entièrement pris : choisir une région
    retire donc ses départements et ses arrondissements, et choisir un département retire ses arrondissements."""
    g = geographie(sites)
    g = g[rattacher(sites, zones) == ""]
    return pd.concat([g["c1"], g["c2"], g["c3"]]).value_counts().to_dict()


def definir_repartition(e: dict, zones: dict[str, list[str]], confirmer: bool = False, par: str = "", le: str = "") -> tuple[dict, list[str]]:
    """Remplace toute la répartition : {antenne: [territoires]}. Un même territoire dans deux antennes est refusé.
    Une répartition seulement enregistrée (brouillon) n'est plus confirmée."""
    a_plat, erreurs = {}, []
    for a, cles in zones.items():
        if a not in e["antennes"]:
            erreurs.append("Antenne introuvable : rechargez la page.")
        for c in cles:
            if c in a_plat and a_plat[c] != a:
                erreurs.append(f"Le territoire « {c} » est dans deux antennes.")
            a_plat[c] = a
    if erreurs:
        return e, erreurs
    n = copy.deepcopy(e)
    n["zones"] = a_plat
    n["meta"] = {**n["meta"], "zones_validees": confirmer, "confirme_le": le if confirmer else "", "confirme_par": par if confirmer else ""}
    return n, []


# ============================================================================= équipes
def proposer_equipes(e: dict, sites: pd.DataFrame, total: int | None = None) -> dict[str, int]:
    """Nombre d'équipes par antenne : une chacune, puis chaque équipe restante va à l'antenne la plus chargée en sites par équipe."""
    total = len(e["equipes"]) if total is None else total
    nb = rattacher(sites, e["zones"]).value_counts().to_dict()
    charge = {a: nb.get(a, 0) for a in e["antennes"] if nb.get(a, 0)}
    out = {a: 0 for a in e["antennes"]}
    for a in sorted(charge, key=lambda a: -charge[a])[:total]:
        out[a] = 1
    while charge and sum(out.values()) < total:
        out[max(charge, key=lambda a: (charge[a] / out[a], charge[a]))] += 1
    return out


def placer_equipes(e: dict, nombres: dict[str, int]) -> dict:
    """Répartit les équipes en déplaçant le moins possible d'équipes, les moins remplies d'abord (leurs membres les suivent)."""
    e = copy.deepcopy(e)
    membres = pd.Series([a["equipe"] for a in e["affectations"].values() if a.get("equipe")], dtype=object).value_counts().to_dict()
    libres = []
    for a in [""] + list(e["antennes"]):
        ids = sorted((i for i, q in e["equipes"].items() if q["antenne"] == a), key=lambda i: (-membres.get(i, 0), i))
        libres += ids[(nombres.get(a, 0) if a else 0):]
    libres.sort()
    for a, n in nombres.items():
        manque = n - sum(q["antenne"] == a and i not in libres for i, q in e["equipes"].items())
        for _ in range(max(manque, 0)):
            if libres:
                e["equipes"][libres.pop(0)]["antenne"] = a
    for i in libres:
        e["equipes"][i]["antenne"] = ""
    return e


# ============================================================================= affectations
def poste_de(e: dict, pid: str) -> str:
    """Poste occupé, en clair (vide si aucun)."""
    a = e["affectations"].get(pid)
    return libelle_poste(e, a) if a else ""


def libelle_poste(e: dict, a: dict) -> str:
    if a.get("equipe"):
        q = e["equipes"].get(a["equipe"], {})
        ant = e["antennes"].get(q.get("antenne", ""), {}).get("nom", "sans antenne")
        return f"{a['poste']} — {q.get('nom', '?')} ({ant})"
    return f"{CHEF} — {e['antennes'].get(a.get('antenne'), {}).get('nom', '?')}"


def tous_les_postes(e: dict, profil: str = "") -> dict[str, dict]:
    """Libellé → poste {"equipe", "poste"} ou {"antenne"}, chefs puis équipes ; limité aux postes ouverts à `profil` s'il est donné."""
    l = [{"antenne": i} for i in e["antennes"]] if profil in ("", CHEF) else []
    l += [{"equipe": i, "poste": x} for i in e["equipes"] for x, pr in POSTES.items() if profil in ("", pr)]
    return {libelle_poste(e, a): a for a in l}


def titulaire(e: dict, equipe: str = "", poste: str = "", antenne: str = "") -> str:
    for pid, a in e["affectations"].items():
        if (equipe and a.get("equipe") == equipe and a.get("poste") == poste) or (antenne and not a.get("equipe") and a.get("antenne") == antenne):
            return pid
    return ""


def candidats(e: dict, profil: str, garder: str = "", deja_affectes: bool = False) -> list[str]:
    """Agents actifs du bon profil, libres (ou déjà en poste si `deja_affectes`), par ordre alphabétique ; `garder` reste proposé."""
    ids = [i for i, p in e["personnel"].items() if p["profil"] == profil and p["statut"] == "Actif"
           and (i == garder or deja_affectes or i not in e["affectations"])]
    return sorted(ids, key=lambda i: cle_alpha(nom_complet(e["personnel"][i])))


def affecter(e: dict, choix: list[dict], changer_profil: bool = False) -> tuple[dict, list[str]]:
    """Applique des choix {"pid", "equipe"+"poste" ou "antenne"} ; pid vide = poste à libérer. Renvoie (état, erreurs) : tout ou rien.
    `changer_profil` : un agent d'un autre profil est accepté et prend celui du poste."""
    erreurs, vus = [], {}
    for c in choix:
        pid = c.get("pid") or ""
        if not pid:
            continue
        p = e["personnel"].get(pid)
        attendu = POSTES[c["poste"]] if c.get("equipe") else CHEF
        if p is None:
            erreurs.append("Agent introuvable : rechargez la page.")
            continue
        if pid in vus:
            erreurs.append(f"{nom_complet(p)} est choisi pour deux postes.")
        vus[pid] = True
        if p["statut"] != "Actif":
            erreurs.append(f"{nom_complet(p)} est inactif.")
        if p["profil"] != attendu and not changer_profil:
            erreurs.append(f"{nom_complet(p)} a le profil « {p['profil']} » : ce poste demande « {attendu} ».")
    if erreurs:
        return e, erreurs
    n = copy.deepcopy(e)
    for c in choix:  # libère d'abord les postes visés, puis place chacun : l'ancien poste d'un agent déplacé devient vacant
        t = titulaire(n, c.get("equipe", ""), c.get("poste", ""), "" if c.get("equipe") else c.get("antenne", ""))
        if t:
            del n["affectations"][t]
    for c in choix:
        if c.get("pid"):
            n["affectations"][c["pid"]] = {"equipe": c["equipe"], "poste": c["poste"]} if c.get("equipe") else {"antenne": c["antenne"]}
            n["personnel"][c["pid"]]["profil"] = POSTES[c["poste"]] if c.get("equipe") else CHEF
    return n, []


def proposer_affectations(e: dict, antenne: str = "") -> tuple[dict, pd.DataFrame]:
    """Complète les postes vacants des équipes sans toucher aux postes occupés : d'abord les agents déjà dans la zone, puis les autres.
    Les chefs d'antenne ne sont pas proposés : leur nomination est une décision. `antenne` : limite la proposition à ses équipes."""
    n, lignes = copy.deepcopy(e), []
    ids = {a["nom"]: i for i, a in n["antennes"].items()}

    def zone(p):
        o = re.sub(r"^(antenne|annexe|siege)", "", k(p.get("origine", "")))
        return ids.get(ORIGINES.get(o, ""), "")

    ordre = sorted((i for i, q in n["equipes"].items() if q["antenne"] and antenne in ("", q["antenne"])), key=lambda i: i)
    for sur_place in (True, False):
        for poste, profil in POSTES.items():
            for q in ordre:
                if titulaire(n, q, poste):
                    continue
                a = n["equipes"][q]["antenne"]
                pid = next((i for i in candidats(n, profil) if not sur_place or zone(n["personnel"][i]) == a), None)
                if pid:
                    n["affectations"][pid] = {"equipe": q, "poste": poste}
                    p = n["personnel"][pid]
                    lignes.append({"Antenne": n["antennes"][a]["nom"], "Équipe": n["equipes"][q]["nom"], "Poste": poste, "Agent": nom_complet(p),
                                   "Ancienne antenne": p.get("origine") or "—", "Changement de zone": "Non" if sur_place else "Oui" if zone(p) else "Nouveau poste"})
    return n, pd.DataFrame(lignes, columns=["Antenne", "Équipe", "Poste", "Agent", "Ancienne antenne", "Changement de zone"])


# ============================================================================= personnel, antennes : créer, modifier, retirer
def homonymes(e: dict, nom: str, prenom: str, sauf: str = "") -> tuple[list[str], list[str]]:
    """(mêmes nom et prénom, noms très proches) : même ensemble de mots, ou l'un contenu dans l'autre (au moins deux mots)."""
    mots = set(cle_alpha(f"{nom} {prenom}").split())
    memes, proches = [], []
    for i, p in e["personnel"].items():
        m = set(cle_alpha(nom_complet(p)).split())
        if i == sauf or not m:
            continue
        if m == mots:
            memes.append(i)
        elif min(len(m), len(mots)) >= 2 and (m <= mots or mots <= m):
            proches.append(i)
    return memes, proches


def enregistrer_agent(e: dict, champs: dict, pid: str = "") -> tuple[dict, str, list[str]]:
    """Crée (pid vide) ou modifie un agent. Un changement de profil ou un départ libère un poste devenu incompatible."""
    c = {x: " ".join(str(v or "").split()) for x, v in champs.items()}
    if not c.get("nom"):
        return e, pid, ["Le nom est obligatoire."]
    if c.get("profil") not in PROFILS:
        return e, pid, ["Choisissez un profil."]
    memes, _ = homonymes(e, c["nom"], c.get("prenom", ""), pid)
    if memes:
        return e, pid, [f"{nom_complet(c)} existe déjà ({memes[0]})."]
    if c.get("matricule") and any(p.get("matricule") == c["matricule"] for i, p in e["personnel"].items() if i != pid):
        return e, pid, [f"Le matricule {c['matricule']} est déjà attribué."]
    n = copy.deepcopy(e)
    pid = pid or nouvel_id(n["personnel"], "P", 3)
    vide = {"nom": "", "prenom": "", "profil": "", "fonction": "", "matricule": "", "statut": "Actif", "origine": "", "observations": ""}
    n["personnel"][pid] = {**vide, **n["personnel"].get(pid, {}), **c}
    p, a = n["personnel"][pid], n["affectations"].get(pid)
    if a and (p["statut"] != "Actif" or p["profil"] != (POSTES[a["poste"]] if a.get("equipe") else CHEF)):
        del n["affectations"][pid]
    return n, pid, []


def modifier_agents(e: dict, lignes: dict[str, dict], remplacer: bool = False) -> tuple[dict, list[str], list[str]]:
    """Enregistre plusieurs fiches d'un coup {n°: champs} : tout ou rien. Renvoie (état, erreurs, agents dont le poste a été libéré).

    `affectation` peut figurer parmi les champs : un poste, ou {} pour n'en avoir aucun ; absente, le poste est gardé s'il reste compatible.
    Un poste occupé par quelqu'un qui ne le quitte pas dans le même enregistrement est refusé, sauf si `remplacer`."""
    n, err, cibles = e, [], {}
    for pid, champs in lignes.items():
        if pid not in n["personnel"]:
            err.append(f"{pid} n'existe plus : rechargez la page.")
            continue
        if "affectation" in champs:
            cibles[pid] = champs["affectation"] or {}
        n, _, x = enregistrer_agent(n, {c: v for c, v in champs.items() if c != "affectation"}, pid)
        err += [f"{pid} — {m}" for m in x]
    if err:
        return e, err, []
    n = copy.deepcopy(n)
    for pid in cibles:  # tous quittent leur poste avant d'en prendre un : deux agents peuvent donc échanger leurs places
        n["affectations"].pop(pid, None)
    for pid, a in cibles.items():
        if not a:
            continue
        nom, lib = nom_complet(n["personnel"][pid]), libelle_poste(n, a)
        t = titulaire(n, a.get("equipe", ""), a.get("poste", ""), "" if a.get("equipe") else a.get("antenne", ""))
        if t and (t in cibles or not remplacer):
            err.append(f"{nom} : le poste « {lib} » est déjà tenu par {nom_complet(n['personnel'][t])}.")
            continue
        n, x = affecter(n, [{"pid": pid, **a}])
        err += x
    if err:
        return e, err, []
    return n, [], [nom_complet(n["personnel"][i]) for i in e["affectations"] if i not in n["affectations"] and cibles.get(i) != {}]


def supprimer_agent(e: dict, pid: str) -> dict:
    n = copy.deepcopy(e)
    n["personnel"].pop(pid, None)
    n["affectations"].pop(pid, None)
    return n


def enregistrer_antenne(e: dict, nom: str, type_: str, siege: str = "", aid: str = "") -> tuple[dict, str, list[str]]:
    nom = " ".join(str(nom or "").split()).upper()
    if not nom:
        return e, aid, ["Le nom de l'antenne est obligatoire."]
    if any(k(a["nom"]) == k(nom) for i, a in e["antennes"].items() if i != aid):
        return e, aid, [f"L'antenne {nom} existe déjà."]
    n = copy.deepcopy(e)
    aid = aid or nouvel_id(n["antennes"], "A", 2)
    n["antennes"][aid] = {"nom": nom, "type": type_, "siege": " ".join(str(siege or "").split())}
    return n, aid, []


def supprimer_antenne(e: dict, aid: str) -> dict:
    """Ses territoires deviennent non rattachés, ses équipes restent constituées mais sans antenne, son chef est libéré."""
    n = copy.deepcopy(e)
    n["antennes"].pop(aid, None)
    n["zones"] = {c: a for c, a in n["zones"].items() if a != aid}
    n["affectations"] = {p: a for p, a in n["affectations"].items() if a.get("antenne") != aid}
    for q in n["equipes"].values():
        if q["antenne"] == aid:
            q["antenne"] = ""
    return n


# ============================================================================= tableaux et indicateurs
def table_personnel(e: dict) -> pd.DataFrame:
    cols = ["N°", "Nom", "Prénom", "Profil", "Catégorie", "Fonction", "Matricule", "Statut", "Affectation", "Ancienne antenne", "Observations"]
    return pd.DataFrame([{
        "N°": i, "Nom": p["nom"], "Prénom": p["prenom"], "Profil": p["profil"], "Catégorie": categorie(p["profil"]), "Fonction": p["fonction"],
        "Matricule": p["matricule"], "Statut": p["statut"], "Observations": p["observations"], "Ancienne antenne": p["origine"],
        "Affectation": poste_de(e, i) or ("Coordination et support" if p["profil"] in COORDINATION else "Non affecté")}
        for i, p in e["personnel"].items()], columns=cols).sort_values(["Nom", "Prénom"], key=lambda s: s.map(cle_alpha)).reset_index(drop=True)


def table_postes(e: dict) -> pd.DataFrame:
    """Un rang par poste à tenir : chef de chaque antenne et quatre postes par équipe."""
    noms = {i: a["nom"] for i, a in e["antennes"].items()}
    lignes = []
    for a, nom in noms.items():
        t = titulaire(e, antenne=a)
        lignes.append({"Antenne": nom, "Équipe": "—", "Poste": CHEF, "Profil requis": CHEF, "pid": t})
    for i, q in e["equipes"].items():
        for poste, profil in POSTES.items():
            lignes.append({"Antenne": noms.get(q["antenne"], "Sans antenne"), "Équipe": q["nom"], "Poste": poste, "Profil requis": profil,
                           "pid": titulaire(e, i, poste)})
    t = pd.DataFrame(lignes, columns=["Antenne", "Équipe", "Poste", "Profil requis", "pid"])
    t["Agent"] = t["pid"].map(lambda x: nom_complet(e["personnel"][x]) if x else "")
    t["État"] = t["pid"].map(lambda x: "Pourvu" if x else "À pourvoir")
    return t.drop(columns="pid")


def besoins_terrain(e: dict) -> pd.DataFrame:
    """Par profil : postes à tenir, agents disponibles, en poste, et ce qu'il faudra recruter même en affectant tout le monde."""
    n = len(e["equipes"])
    lignes = []
    for profil, requis in [(p, q * n) for p, q in PAR_EQUIPE.items()] + [(CHEF, len(e["antennes"]))]:
        actifs = [i for i, p in e["personnel"].items() if p["profil"] == profil and p["statut"] == "Actif"]
        en_poste = sum(i in e["affectations"] for i in actifs)
        lignes.append({"Profil": profil, "Postes requis": requis, "Agents actifs": len(actifs), "En poste": en_poste, "Postes vacants": requis - en_poste,
                       "Agents sans poste": len(actifs) - en_poste, "À recruter": max(requis - len(actifs), 0), "Excédent": max(len(actifs) - requis, 0)})
    return pd.DataFrame(lignes)[["Profil", "Postes requis", "Agents actifs", "À recruter", "En poste", "Postes vacants", "Agents sans poste", "Excédent"]]


def synthese_antennes(e: dict, sites: pd.DataFrame) -> pd.DataFrame:
    s = sites.assign(a=rattacher(sites, e["zones"]), p=pd.to_numeric(sites["Puissance (kWc)"], errors="coerce").fillna(0.0))
    lib = territoires(sites).set_index("cle")["libelle"].to_dict()
    tot, lignes = float(s["p"].sum()) or 1.0, []
    for i, a in list(e["antennes"].items()) + ([("", {"nom": NON_RATTACHE, "type": "—", "siege": ""})] if (s["a"] == "").any() else []):
        x = s[s["a"] == i]
        eqs = [q for q, v in e["equipes"].items() if v["antenne"] == i] if i else []
        pourvus = sum(1 for v in e["affectations"].values() if v.get("equipe") in eqs)
        chef = titulaire(e, antenne=i) if i else ""
        ph = x["Phase"].astype(str).value_counts()
        lignes.append({
            "Antenne": a["nom"], "Type": a["type"], "Zones couvertes": ", ".join(sorted((lib.get(c, c) for c, v in e["zones"].items() if v == i), key=cle_alpha)) if i else "",
            "Chef d'antenne": nom_complet(e["personnel"][chef]) if chef else ("À désigner" if i else "—"), "Sites": len(x), "Part des sites": len(x) / max(len(s), 1),
            "Puissance (kWc)": round(float(x["p"].sum()), 1), "Part de la puissance": float(x["p"].sum()) / tot,
            "Phase 1": int(ph.get("Phase 1", 0)), "Phase 2": int(ph.get("Phase 2", 0)), "Phase 3": int(ph.get("Phase 3", 0)),
            "Équipes": len(eqs), "Postes pourvus": pourvus, "Postes requis": 4 * len(eqs), "Couverture": pourvus / (4 * len(eqs)) if eqs else None,
            "Sites par équipe": round(len(x) / len(eqs), 1) if eqs else None, "kWc par équipe": round(float(x["p"].sum()) / len(eqs), 1) if eqs else None})
    return pd.DataFrame(lignes, columns=["Antenne", "Zones couvertes", "Chef d'antenne", "Sites", "Puissance (kWc)", "Équipes", "Postes pourvus", "Postes requis",
                                         "Couverture", "Sites par équipe", "kWc par équipe", "Phase 1", "Phase 2", "Phase 3", "Part des sites",
                                         "Part de la puissance", "Type"])


def points_attention(e: dict, sites: pd.DataFrame) -> list[str]:
    out, p = [], e["personnel"]
    orphelins = int((rattacher(sites, e["zones"]) == "").sum())
    if orphelins:
        out.append(f"**{orphelins} site(s)** ne sont rattachés à aucune antenne.")
    if len(e["equipes"]) != NB_EQUIPES:
        out.append(f"L'organisation compte **{len(e['equipes'])} équipe(s)** au lieu de {NB_EQUIPES}.")
    sans = [q["nom"] for q in e["equipes"].values() if not q["antenne"]]
    if sans:
        out.append("**Aucune équipe** n'est encore placée dans une antenne." if len(sans) == len(e["equipes"]) else
                   f"Équipe(s) sans antenne : {', '.join(sans)}.")
    charge = rattacher(sites, e["zones"]).value_counts()
    vides = [a["nom"] for i, a in e["antennes"].items() if charge.get(i, 0) and not any(q["antenne"] == i for q in e["equipes"].values())]
    if vides:
        out.append(f"Antenne(s) avec des sites mais sans équipe : {', '.join(vides)}.")
    b = besoins_terrain(e)
    manque = b[b["À recruter"] > 0]
    if len(manque):
        out.append("Effectif insuffisant, même en affectant tout le monde : "
                   + ", ".join(f"**{r['À recruter']}** {r['Profil'].lower()}(s)" for _, r in manque.iterrows()) + ".")
    flou = [nom_complet(x) for x in p.values() if x["profil"] == A_PRECISER and x["statut"] == "Actif"]
    if flou:
        out.append(f"Profil à préciser : {', '.join(flou)}.")
    vus = set()
    for i, x in p.items():
        for j in homonymes(e, x["nom"], x["prenom"], i)[1]:
            if frozenset((i, j)) not in vus:
                vus.add(frozenset((i, j)))
                out.append(f"Doublon possible : **{nom_complet(x)}** et **{nom_complet(p[j])}**.")
    return out


# ============================================================================= conservation
def vers_table(e: dict) -> pd.DataFrame:
    lignes = []
    for objet in ("personnel", "antennes", "zones", "equipes", "affectations", "besoins", "versions", "meta"):
        lignes += [{"objet": objet, "id": str(i), "contenu": json.dumps(v, ensure_ascii=False)} for i, v in e.get(objet, {}).items()]
    return pd.DataFrame(lignes, columns=["objet", "id", "contenu"])


def depuis_table(t: pd.DataFrame) -> dict:
    e = {o: {} for o in ("personnel", "antennes", "zones", "equipes", "affectations", "besoins", "versions", "meta")}
    for r in t.itertuples(index=False):
        if r.objet in e:
            e[r.objet][str(r.id)] = json.loads(r.contenu)
    return e


def lire(equipes, pool) -> dict:
    from .storage import session_ou_stockage
    return retirer_zones_d_office(depuis_table(session_ou_stockage(REGISTRE, lambda: vers_table(etat_depart(equipes, pool)))))


def sauver(e: dict, detail: str) -> bool:
    from .storage import mettre_a_jour
    return mettre_a_jour(REGISTRE, vers_table(e), detail)
