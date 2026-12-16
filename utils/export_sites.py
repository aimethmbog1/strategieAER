"""Classeur Excel mis en forme de la liste des sites filtrée (page Parc solaire)."""
from __future__ import annotations

import io

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .tri import cle_alpha

VERT, VERT_CLAIR, RAYURE, GRIS = "14532D", "DCFCE7", "F6FBF7", "6B7280"
BORD = Border(*[Side(style="thin", color="D1D5DB")] * 4)
TEXTES = ("Nom du site", "Région", "Département", "Arrondissement", "Antenne proposée")
FORMATS = {"Puissance (kWc)": "#,##0.0", "Latitude (N)": "0.0000", "Longitude (E)": "0.0000"}
ORDRE = ["Phase", "Tranche", "Région", "Département", "Nom du site"]


def classement_standard(d: pd.DataFrame) -> pd.DataFrame:
    """Phase, tranche, région, département, puis nom du site : ordre utilisé quand aucun classement n'est choisi."""
    if d.empty:
        return d
    cles = pd.DataFrame({c: d[c].map(cle_alpha).to_numpy() for c in ORDRE if c in d.columns})
    return d.iloc[cles.sort_values(list(cles.columns), kind="stable").index.to_numpy()]


def _entete(ws, ligne: int, noms: list[str]) -> None:
    for j, n in enumerate(noms, 1):
        c = ws.cell(ligne, j, n)
        c.font, c.fill, c.border = Font(name="Calibri", bold=True, color="FFFFFF"), PatternFill("solid", fgColor=VERT), BORD
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[ligne].height = 34


def _titre(ws, titre: str, lignes: list[str], n_col: int) -> int:
    """Écrit le titre et les lignes d'information ; renvoie la première ligne libre."""
    for i, t in enumerate([titre, *lignes], 1):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=n_col)
        c = ws.cell(i, 1, t)
        c.font = Font(name="Calibri", bold=True, size=16, color=VERT) if i == 1 else Font(name="Calibri", size=10, color=GRIS)
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[i].height = 26 if i == 1 else 15 * (1 + len(t) // 130)
    return len(lignes) + 3


def _page(ws, ligne_entete: int, paysage: bool = True) -> None:
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape" if paysage else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{ligne_entete}:{ligne_entete}"
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.oddFooter.left.text, ws.oddFooter.right.text = "AER — Parc solaire", "Page &P / &N"


def _valeur(v):
    if v is None or pd.isna(v):
        return None
    if isinstance(v, str):
        return "'" + v if v[:1] in "=+-@" else v  # jamais interprété comme une formule
    v = v.item() if hasattr(v, "item") else v
    return int(v) if isinstance(v, float) and v.is_integer() else v


def classeur_sites(d: pd.DataFrame, filtres: list[str], classement: str, date: pd.Timestamp, total: int) -> bytes:
    """`d` : sites déjà filtrés et classés. Feuille « Sites » (tableau) et feuille « Synthèse » (totaux)."""
    if len(d):
        d = d.dropna(axis=1, how="all")
    if "Tranche" in d.columns and not (d["Tranche"].astype(str).str.strip() != "").any():
        d = d.drop(columns="Tranche")
    cols = list(d.columns)
    noms = ["Rang"] + [{"N°": "N° dans la phase", "Antenne proposée": "Antenne"}.get(c, c) for c in cols]
    puissance = float(pd.to_numeric(d["Puissance (kWc)"], errors="coerce").sum())
    infos = [f"Édité le {date:%d/%m/%Y} — {len(d)} site(s) sur {total} — puissance de la sélection : "
             + f"{puissance:,.1f} kWc".replace(",", " ").replace(".", ","),
             "Filtres : " + (" ; ".join(filtres) if filtres else "aucun (tous les sites)"), f"Classement : {classement}"]

    wb = Workbook()
    ws = wb.active
    ws.title = "Sites"
    h = _titre(ws, "AGENCE D'ÉLECTRIFICATION RURALE — LISTE DES CENTRALES SOLAIRES", infos, len(noms))
    _entete(ws, h, noms)
    for i, r in enumerate(d.itertuples(index=False), 1):
        for j, v in enumerate([i, *r], 1):
            c = ws.cell(h + i, j, _valeur(v))
            nom = cols[j - 2] if j > 1 else "Rang"
            c.font, c.border = Font(name="Calibri", size=10, bold=nom == "Nom du site"), BORD
            c.alignment = Alignment(horizontal="left" if nom in TEXTES else "right" if nom in FORMATS or "kWc" in nom or "km" in nom.lower()
                                    else "center", vertical="center", indent=1 if nom in TEXTES else 0)
            if nom in FORMATS:
                c.number_format = FORMATS[nom]
            elif "km" in nom.lower() or isinstance(c.value, float):
                c.number_format = "#,##0.0"
            if i % 2 == 0:
                c.fill = PatternFill("solid", fgColor=RAYURE)
    fin = h + len(d)
    if len(d):
        ws.auto_filter.ref = f"A{h}:{get_column_letter(len(noms))}{fin}"
    t = fin + 1
    for j in range(1, len(noms) + 1):
        c = ws.cell(t, j)
        c.fill, c.border, c.font = PatternFill("solid", fgColor=VERT_CLAIR), BORD, Font(name="Calibri", bold=True, color=VERT)
    ws.cell(t, 1, "Total")
    ws.cell(t, cols.index("Nom du site") + 2, f"{len(d)} site(s)")
    c = ws.cell(t, cols.index("Puissance (kWc)") + 2, round(puissance, 1))
    c.number_format, c.alignment = "#,##0.0", Alignment(horizontal="right")
    for j, nom in enumerate(noms, 1):
        long = max([len(str(ws.cell(k, j).value or "")) for k in range(h + 1, t + 1)] + [max(len(m) for m in nom.split())])
        ws.column_dimensions[get_column_letter(j)].width = min(max(long + 3, 8, len(nom) / 2 + 4), 38)
    ws.freeze_panes = ws.cell(h + 1, cols.index("Nom du site") + 3)
    _page(ws, h)

    s = wb.create_sheet("Synthèse")
    k = _titre(s, "SYNTHÈSE DE LA SÉLECTION", infos[:2], 5)
    premiere = k + 1
    for titre, par in (("Par phase et tranche", [c for c in ("Phase", "Tranche") if c in cols]), ("Par région", ["Région"]),
                       ("Par antenne", ["Antenne proposée"])):
        if not set(par) <= set(cols):
            continue
        g = d.assign(_p=pd.to_numeric(d["Puissance (kWc)"], errors="coerce")).groupby(par, dropna=False)["_p"].agg(["size", "sum"]).reset_index()
        g = g.iloc[pd.Series([" ".join(cle_alpha(v) for v in r) for r in g[par].itertuples(index=False)]).sort_values().index]
        s.cell(k, 1, titre).font = Font(name="Calibri", bold=True, size=12, color=VERT)
        _entete(s, k + 1, [titre.removeprefix("Par ").capitalize(), "Sites", "Part des sites", "Puissance (kWc)", "Part de la puissance"])
        lignes = [(" — ".join(str(v) for v in r[par] if str(v).strip()) or "Non renseigné", int(r["size"]), float(r["sum"])) for _, r in g.iterrows()]
        for i, (lib, nb, kw) in enumerate(lignes + [("Total", len(d), puissance)], k + 2):
            tot = lib == "Total"
            for j, v in enumerate((lib, nb, nb / len(d) if len(d) else None, round(kw, 1), kw / puissance if puissance else None), 1):
                c = s.cell(i, j, v)
                c.border, c.font = BORD, Font(name="Calibri", size=10, bold=tot, color=VERT if tot else "000000")
                c.number_format = {3: "0.0%", 4: "#,##0.0", 5: "0.0%"}.get(j, "General")
                if tot:
                    c.fill = PatternFill("solid", fgColor=VERT_CLAIR)
        k += len(lignes) + 5
    for lettre, l in zip("ABCDE", (34, 10, 14, 17, 20)):
        s.column_dimensions[lettre].width = l
    _page(s, premiere, paysage=False)
    s.print_title_rows = None
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
