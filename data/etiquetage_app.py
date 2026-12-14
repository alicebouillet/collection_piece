#!/usr/bin/env python3
"""
Validation des étiquettes du dataset, en local.

    pip install streamlit pillow
    streamlit run etiquetage_app.py

Deux vues :
  - Grille : douze propositions à la fois, cochées par défaut. On décoche
    les fausses et on valide le lot. Triées par score décroissant, les
    premières centaines défilent très vite.
  - Une par une : pour les cas écartés en grille, avec la liste complète
    des types du pays.

Rien ne part sur le réseau ici : tout est lu et écrit dans etiquetage.db.
La remontée vers Supabase se fait ensuite avec dataset_push.py.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from pathlib import Path

import streamlit as st

RACINE = Path(__file__).resolve().parent
BASE = RACINE / "etiquetage.db"
IMAGES = RACINE / "dataset_hf" / "Dataset_Value" / "2-euro"
# Images de référence du catalogue, déjà optimisées pour le site.
REFERENCES = RACINE.parent / "frontend" / "public"

COLONNES = 4
PAR_PAGE = 12

st.set_page_config(page_title="Étiquetage des pièces", layout="wide")


def remonter_en_haut() -> None:
    """Demande une remontée en haut de page au prochain affichage."""
    st.session_state["remonter"] = True


if st.session_state.pop("remonter", False):
    # Streamlit garde la position de défilement d'un affichage à l'autre :
    # après « Valider le lot », on resterait sur le bas de la page suivante.
    # st.iframe dans les versions récentes ; components.html dans les
    # anciennes, où st.iframe n'existe pas encore.
    if hasattr(st, "iframe"):
        _injecter = lambda code, height: st.iframe(code, height=height)
    else:
        import streamlit.components.v1 as components
        _injecter = components.html
    _injecter(
        """<script>
        const doc = window.parent.document;
        for (const sel of ['[data-testid="stMain"]', 'section.main',
                           '[data-testid="stAppViewContainer"]']) {
            const el = doc.querySelector(sel);
            if (el) el.scrollTo({top: 0});
        }
        window.parent.scrollTo({top: 0});
        </script>""",
        height=1,
    )


@st.cache_resource
def connexion() -> sqlite3.Connection:
    cx = sqlite3.connect(BASE, check_same_thread=False)
    cx.row_factory = sqlite3.Row
    return cx


@st.cache_data
def catalogue() -> dict[str, dict]:
    return {r["id"]: dict(r) for r in connexion().execute("select * from types")}


def libelle(type_id: str | None) -> str:
    if not type_id:
        return "aucune proposition"
    t = catalogue().get(type_id)
    if not t:
        return type_id
    morceaux = [t["pays"]]
    if t["annee"]:
        morceaux.append(str(t["annee"]))
    if t["theme"]:
        morceaux.append(t["theme"][:60])
    return " · ".join(morceaux)


def sans_accent(texte: str) -> str:
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()


def image_reference(type_id: str | None) -> Path | None:
    if not type_id:
        return None
    t = catalogue().get(type_id)
    if not t or not t["image_url"]:
        return None
    chemin = REFERENCES / t["image_url"]
    return chemin if chemin.exists() else None


def marquer(fichier: str, statut: str, type_id: str | None = None) -> None:
    cx = connexion()
    avant = cx.execute(
        "select statut, type_valide from candidats where fichier = ?", (fichier,)
    ).fetchone()
    cx.execute(
        "update candidats set statut = ?, type_valide = ? where fichier = ?",
        (statut, type_id, fichier),
    )
    cx.commit()
    # Historique des décisions de la séance, pour pouvoir revenir en arrière :
    # une image validée disparaît de l'écran, et son nom avec.
    historique = st.session_state.setdefault("historique", [])
    historique.append((fichier, avant["statut"], avant["type_valide"], statut, type_id))
    del historique[:-50]


# ------------------------------------------------------------------ barre

cx = connexion()
compte = {r["statut"]: r["n"] for r in cx.execute(
    "select statut, count(*) as n from candidats group by statut")}
total = sum(compte.values())
valides = compte.get("valide", 0)

st.sidebar.metric("Validées", f"{valides} / {total}")
if total:
    st.sidebar.progress(valides / total)
st.sidebar.caption(
    f"{compte.get('a_valider', 0)} à voir · "
    f"{compte.get('a_revoir', 0)} à revoir · "
    f"{compte.get('ecarte', 0)} écartées"
)

pays_dispo = [r[0] for r in cx.execute(
    "select distinct pays_dataset from candidats order by 1")]
pays = st.sidebar.selectbox("Pays", ["tous"] + pays_dispo)
seuil = st.sidebar.slider("Score minimum", 0.0, 1.0, 0.0, 0.05)

historique = st.session_state.get("historique", [])
if historique:
    st.sidebar.divider()
    fichier, statut_avant, type_avant, statut, type_id = historique[-1]
    action = "écartée" if statut == "ecarte" else (
        f"validée : {libelle(type_id)}" if statut == "valide" else "mise à revoir")
    st.sidebar.caption(f"Dernière action — {fichier}, {action}")
    if st.sidebar.button("Annuler la dernière action"):
        deja_envoyee = cx.execute(
            "select 1 from sqlite_master where name = 'pousses'").fetchone() and \
            cx.execute("select 1 from pousses where fichier = ?", (fichier,)).fetchone()
        if deja_envoyee:
            st.sidebar.error(
                "Déjà envoyée à Supabase : supprime aussi la ligne de "
                "coin_embeddings correspondante.")
        else:
            cx.execute(
                "update candidats set statut = ?, type_valide = ? where fichier = ?",
                (statut_avant, type_avant, fichier))
            cx.commit()
            historique.pop()
            st.rerun()

st.sidebar.divider()
st.sidebar.caption(
    "Images : EURO-Coin Dataset (CC BY-NC 4.0), "
    "Cirillo, Solimando & Virgili, 2023."
)


def selection(statut: str, limite: int, decalage: int = 0) -> list[sqlite3.Row]:
    conditions = ["statut = ?", "prop1_score >= ?"]
    params: list = [statut, seuil]
    if pays != "tous":
        conditions.append("pays_dataset = ?")
        params.append(pays)
    params += [limite, decalage]
    return list(cx.execute(
        f"select * from candidats where {' and '.join(conditions)} "
        "order by prop1_score desc limit ? offset ?", params))


# ----------------------------------------------------------------- grille

onglet_grille, onglet_unitaire, onglet_revue = st.tabs(
    ["Grille", "Une par une", "Revue des validées"])

with onglet_grille:
    lot = selection("a_valider", PAR_PAGE)

    if not lot:
        st.success("Plus rien à valider avec ces filtres.")
    else:
        haut_texte, haut_bouton = st.columns([4, 1])
        haut_texte.caption(
            "Les propositions sont cochées par défaut. Décoche celles qui sont "
            "fausses — elles reviendront dans l'onglet « Une par une »."
        )
        # Le même bouton en haut et en bas : on décoche en descendant, et on
        # valide d'où l'on se trouve.
        valider_haut = haut_bouton.button("Valider le lot", type="primary",
                                          key="valider_haut",
                                          use_container_width=True)

        cases: dict[str, bool] = {}
        for depart in range(0, len(lot), COLONNES):
            for colonne, ligne in zip(st.columns(COLONNES), lot[depart:depart + COLONNES]):
                with colonne:
                    photo = IMAGES / ligne["fichier"]
                    if photo.exists():
                        st.image(str(photo), use_container_width=True)

                    reference = image_reference(ligne["prop1_id"])
                    if reference:
                        st.image(str(reference), width=70)

                    score = ligne["prop1_score"] or 0
                    cases[ligne["fichier"]] = st.checkbox(
                        f"{libelle(ligne['prop1_id'])}  ·  {score:.0%}",
                        # À ~75 % de propositions justes, décocher les fausses
                        # coûte moins de gestes que cocher les bonnes.
                        value=score >= 0.70,
                        key=f"c_{ligne['fichier']}",
                    )

        valider_bas = st.button("Valider le lot", type="primary", key="valider_bas")

        if valider_haut or valider_bas:
            for ligne in lot:
                if cases[ligne["fichier"]]:
                    marquer(ligne["fichier"], "valide", ligne["prop1_id"])
                else:
                    marquer(ligne["fichier"], "a_revoir")
            remonter_en_haut()
            st.rerun()


# -------------------------------------------------------------- unitaire

with onglet_unitaire:
    restants = selection("a_revoir", 1)
    if not restants:
        restants = selection("a_valider", 1)

    if not restants:
        st.success("Rien à revoir avec ces filtres.")
    else:
        ligne = restants[0]
        gauche, droite = st.columns([1, 1])

        with gauche:
            photo = IMAGES / ligne["fichier"]
            if photo.exists():
                st.image(str(photo), use_container_width=True)
            st.caption(ligne["fichier"])
            if not ligne["detecte"]:
                st.warning("Contour non détecté : l'embedding est peu fiable.")

        with droite:
            st.write("**Propositions**")
            for rang in (1, 2, 3):
                type_id = ligne[f"prop{rang}_id"]
                if not type_id:
                    continue
                score = ligne[f"prop{rang}_score"] or 0
                col_img, col_txt = st.columns([1, 4])
                reference = image_reference(type_id)
                if reference:
                    col_img.image(str(reference), width=60)
                if col_txt.button(f"{libelle(type_id)} · {score:.0%}",
                                  key=f"p{rang}_{ligne['fichier']}",
                                  use_container_width=True):
                    marquer(ligne["fichier"], "valide", type_id)
                    st.rerun()

            st.divider()
            st.write("**Autre type**")
            # Recherche à la frappe : st_keyup renvoie le texte à chaque touche,
            # là où st.text_input attend Entrée. Repli sur text_input si le
            # composant n'est pas installé (pip install streamlit-keyup).
            try:
                from st_keyup import st_keyup
                recherche = st_keyup(
                    "Tous les mots doivent correspondre",
                    key=f"r_{ligne['fichier']}",
                    placeholder="erasmus · 2022 · drapeau",
                    debounce=250,
                )
            except ImportError:
                recherche = st.text_input(
                    "Tous les mots doivent correspondre (Entrée pour chercher)",
                    key=f"r_{ligne['fichier']}",
                    placeholder="erasmus · 2022 · drapeau",
                )

            if recherche:
                mots = [sans_accent(m) for m in recherche.split()]
                trouves = [
                    t for t in catalogue().values()
                    if all(m in sans_accent(libelle(t["id"])) for m in mots)
                ]
                intitule = None
            else:
                # Sans recherche, on affiche d'emblée les types du pays de
                # l'image : la plupart du temps, la bonne réponse est là et
                # il n'y a rien à taper.
                trouves = [t for t in catalogue().values()
                           if t["pays_code"] == ligne["pays_code"]]
                intitule = (f"Tous les types de ce pays ({len(trouves)}) — "
                            "tape pour chercher ailleurs")
            trouves.sort(key=lambda t: (t["annee"] or 0, libelle(t["id"])))

            if not trouves:
                st.caption("Aucun type ne correspond.")
            else:
                limite = 40 if not recherche else 15
                st.caption(intitule or (
                    f"{len(trouves)} types"
                    + (f", les {limite} premiers" if len(trouves) > limite else "")))
                for t in trouves[:limite]:
                    col_img, col_txt = st.columns([1, 5])
                    reference = image_reference(t["id"])
                    if reference:
                        col_img.image(str(reference), width=50)
                    if col_txt.button(libelle(t["id"]),
                                      key=f"a_{t['id']}_{ligne['fichier']}",
                                      use_container_width=True):
                        marquer(ligne["fichier"], "valide", t["id"])
                        st.rerun()

            st.divider()
            if st.button("Écarter cette image",
                         help="Plusieurs pièces, filigrane, image inutilisable",
                         key=f"e_{ligne['fichier']}"):
                marquer(ligne["fichier"], "ecarte")
                st.rerun()


# ------------------------------------------------------------------ revue

def deja_envoyee(fichier: str) -> bool:
    if not cx.execute("select 1 from sqlite_master where name = 'pousses'").fetchone():
        return False
    return cx.execute("select 1 from pousses where fichier = ?", (fichier,)).fetchone() is not None


with onglet_revue:
    # Pour relire ses choix : la photo à gauche, ce qui lui a été attribué à
    # droite. Le filtre « Pays » de la barre latérale s'applique ici aussi.
    conditions, params = ["statut = 'valide'"], []
    if pays != "tous":
        conditions.append("pays_dataset = ?")
        params.append(pays)
    validees = list(cx.execute(
        f"select * from candidats where {' and '.join(conditions)} order by fichier",
        params))

    if not validees:
        st.info("Aucune pièce validée avec ce filtre.")
    else:
        PAR_PAGE_REVUE = 20
        nb_pages = (len(validees) - 1) // PAR_PAGE_REVUE + 1
        haut_g, haut_d = st.columns([3, 1])
        haut_g.caption(
            f"{len(validees)} pièces validées"
            + ("" if pays != "tous" else " — choisis un pays dans la barre latérale pour réduire la liste"))
        st.session_state.setdefault("page_revue", 1)
        st.session_state["page_revue"] = min(st.session_state["page_revue"], nb_pages)

        def aller(delta: int) -> None:
            # Appelé avant l'affichage suivant : on peut modifier la page sans
            # conflit avec le widget qui l'affiche.
            st.session_state["page_revue"] = max(
                1, min(nb_pages, st.session_state["page_revue"] + delta))
            remonter_en_haut()

        page = haut_d.number_input("Page", 1, nb_pages, key="page_revue")

        debut = (page - 1) * PAR_PAGE_REVUE
        for ligne in validees[debut:debut + PAR_PAGE_REVUE]:
            col_photo, col_ref, col_info = st.columns([2, 1, 3])

            photo = IMAGES / ligne["fichier"]
            if photo.exists():
                col_photo.image(str(photo), use_container_width=True)

            reference = image_reference(ligne["type_valide"])
            if reference:
                col_ref.image(str(reference), use_container_width=True)
                col_ref.caption("attribué")

            col_info.write(f"**{libelle(ligne['type_valide'])}**")
            col_info.caption(ligne["fichier"])

            if deja_envoyee(ligne["fichier"]):
                col_info.warning(
                    "Déjà envoyée à Supabase. Pour la corriger, supprime aussi "
                    "sa ligne dans coin_embeddings (source = 'dataset').")
            elif col_info.button("Ce n'est pas ça — remettre à revoir",
                                 key=f"rv_{ligne['fichier']}"):
                marquer(ligne["fichier"], "a_revoir")
                st.rerun()

            st.divider()

        bas_prec, bas_page, bas_suiv = st.columns([1, 2, 1])
        bas_prec.button("← Page précédente", key="revue_prec",
                        disabled=page <= 1, on_click=aller, args=(-1,),
                        use_container_width=True)
        bas_page.markdown(
            f"<div style='text-align:center;padding-top:6px'>Page {page} / {nb_pages}</div>",
            unsafe_allow_html=True)
        bas_suiv.button("Page suivante →", key="revue_suiv",
                        disabled=page >= nb_pages, on_click=aller, args=(1,),
                        use_container_width=True)