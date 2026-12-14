#!/usr/bin/env python3
"""
Prépare les images de 2 euros du EURO-Coin Dataset pour l'étiquetage.

    pip install huggingface_hub pillow numpy torch transformers python-dotenv supabase
    python dataset_prepare.py

Déroulé :
  1. télécharge Dataset_Value/2-euro depuis Hugging Face (~809 Mo, 3 483 images)
  2. charge une fois les vecteurs des types de 2 euros depuis Supabase
  3. pour chaque image : détourage, embedding CLIP, comparaison aux types
     du MÊME pays (le nom de fichier le donne) -> trois propositions
  4. écrit tout dans un SQLite local, prêt pour l'étape de validation

Tout le calcul de similarité se fait en mémoire avec numpy : une seule
requête réseau au début, plutôt que 3 483 allers-retours vers Supabase.
Le script est reprenable — une image déjà traitée est sautée.

Licence du dataset : CC BY-NC 4.0, usage non commercial.
Cirillo, Solimando & Virgili (2023), Neural Computing and Applications.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import unicodedata
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from PIL import Image

import detourage

load_dotenv()

DEPOT = "DAISLab-Unisa/EURO_Coin_Dataset"
SOUS_DOSSIER = "Dataset_Value/2-euro"
VALEUR = 200  # centimes

RACINE = Path(__file__).resolve().parent
CACHE = RACINE / "dataset_hf"
BASE = RACINE / "etiquetage.db"

# Noms de pays tels qu'ils apparaissent dans les fichiers du dataset.
CODES = {
    "andorra": "ad", "austria": "at", "belgium": "be", "bulgaria": "bg",
    "croatia": "hr", "cyprus": "cy", "estonia": "ee", "finland": "fi",
    "france": "fr", "germany": "de", "greece": "gr", "ireland": "ie",
    "italy": "it", "latvia": "lv", "lithuania": "lt", "luxembourg": "lu",
    "malta": "mt", "monaco": "mc", "netherlands": "nl", "portugal": "pt",
    "san marino": "sm", "slovakia": "sk", "slovenia": "si", "spain": "es",
    "vatican city": "va", "vatican": "va",   
    "belgio": "be", "cipro": "cy", "finlandia": "fi",
    "lettonia": "lv", "lituania": "lt", "paesi bassi": "nl",
}


# --------------------------------------------------------------------- base

def ouvrir_base() -> sqlite3.Connection:
    cx = sqlite3.connect(BASE)
    cx.executescript("""
        create table if not exists candidats (
            fichier       text primary key,
            pays_dataset  text not null,
            pays_code     text not null,
            detecte       int  not null,
            embedding     blob not null,
            prop1_id      text, prop1_score real,
            prop2_id      text, prop2_score real,
            prop3_id      text, prop3_score real,
            -- a_valider | valide | ecarte
            statut        text not null default 'a_valider',
            type_valide   text
        );
        create index if not exists candidats_statut on candidats (statut);
        create index if not exists candidats_score  on candidats (prop1_score desc);

        -- Copie locale du catalogue, pour que l'app de validation n'ait
        -- besoin d'aucune connexion réseau.
        create table if not exists types (
            id text primary key,
            pays text, pays_code text, annee int, theme text, image_url text
        );
    """)
    return cx


# ------------------------------------------------------------------ modèle

_modele = None


def charger_modele():
    global _modele
    if _modele is None:
        import torch
        from transformers import CLIPModel, CLIPProcessor

        nom = "openai/clip-vit-base-patch32"
        modele = CLIPModel.from_pretrained(nom)
        modele.eval()
        _modele = (modele, CLIPProcessor.from_pretrained(nom), torch)
    return _modele


def embed(image: Image.Image) -> np.ndarray:
    """Vecteur CLIP normalisé, identique à celui calculé par le navigateur."""
    modele, processor, torch = charger_modele()
    entrees = processor(images=image, return_tensors="pt")
    with torch.no_grad():
        sortie = modele.get_image_features(**entrees)

    # Selon la version de transformers, get_image_features renvoie le tenseur
    # projeté ou un objet qui l'enveloppe ; la projection est déjà faite.
    if not torch.is_tensor(sortie):
        sortie = getattr(sortie, "image_embeds", None) or sortie.pooler_output

    v = sortie[0].numpy().astype(np.float32)
    return v / np.linalg.norm(v)


# ------------------------------------------------------------------ données

def pays_du_fichier(nom: str) -> tuple[str, str]:
    """`2-euro-Vatican-City_42.jpg` -> ('Vatican City', 'va')."""
    tige = Path(nom).stem
    tige = re.sub(r"^\d+-(euro|cent)-", "", tige)   # préfixe de valeur
    tige = re.sub(r"_\d+$", "", tige)               # index final
    libelle = tige.replace("-", " ").strip()

    cle = unicodedata.normalize("NFKD", libelle).encode("ascii", "ignore").decode().lower()
    return libelle, CODES.get(cle, "")


def charger_catalogue(cx: sqlite3.Connection) -> dict[str, list[tuple[str, np.ndarray]]]:
    """
    Récupère les vecteurs des types de 2 euros et les range par pays.

    Une seule requête : la comparaison se fait ensuite en mémoire, ce qui
    évite 3 483 allers-retours et les coupures de flux qui vont avec.
    """
    from supabase import create_client

    sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])

    types = {}
    debut, page = 0, 1000
    while True:
        lot = (sb.table("coin_types")
                 .select("id, pays, pays_code, annee, theme, image_url")
                 .eq("valeur", VALEUR)
                 .range(debut, debut + page - 1)
                 .execute().data)
        if not lot:
            break
        for t in lot:
            types[t["id"]] = t
        debut += page

    cx.executemany(
        "insert or replace into types values (?,?,?,?,?,?)",
        [(t["id"], t["pays"], t["pays_code"], t["annee"], t["theme"], t["image_url"])
         for t in types.values()],
    )
    cx.commit()

    vecteurs = {}
    debut = 0
    while True:
        lot = (sb.table("coin_embeddings")
                 .select("coin_type_id, embedding")
                 .eq("valeur", VALEUR)
                 .range(debut, debut + page - 1)
                 .execute().data)
        if not lot:
            break
        for e in lot:
            v = e["embedding"]
            if isinstance(v, str):          # pgvector peut revenir en texte
                v = [float(x) for x in v.strip("[]").split(",")]
            vecteurs.setdefault(e["coin_type_id"], []).append(
                np.asarray(v, dtype=np.float32))
        debut += page

    par_pays: dict[str, list[tuple[str, np.ndarray]]] = {}
    for type_id, liste in vecteurs.items():
        code = types.get(type_id, {}).get("pays_code", "")
        for v in liste:
            par_pays.setdefault(code, []).append((type_id, v))

    total = sum(len(v) for v in par_pays.values())
    print(f"  {len(types)} types de 2 euros, {total} vecteurs, "
          f"{len(par_pays)} pays")
    return par_pays


def proposer(vecteur: np.ndarray,
             references: list[tuple[str, np.ndarray]],
             k: int = 3) -> list[tuple[str, float]]:
    """Les k types les plus proches, en gardant le meilleur score par type."""
    if not references:
        return []

    matrice = np.stack([v for _, v in references])
    scores = matrice @ vecteur  # vecteurs normalisés : produit scalaire = cosinus

    meilleur: dict[str, float] = {}
    for (type_id, _), score in zip(references, scores):
        if score > meilleur.get(type_id, -1):
            meilleur[type_id] = float(score)

    return sorted(meilleur.items(), key=lambda kv: -kv[1])[:k]


# -------------------------------------------------------------------- main

def telecharger() -> Path:
    from huggingface_hub import snapshot_download

    print(f"Téléchargement de {SOUS_DOSSIER} (~809 Mo, reprise automatique)")
    chemin = snapshot_download(
        repo_id=DEPOT,
        repo_type="dataset",
        allow_patterns=f"{SOUS_DOSSIER}/*",
        local_dir=CACHE,
    )
    return Path(chemin) / SOUS_DOSSIER


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limite", type=int, help="ne traiter que N images (test)")
    ap.add_argument("--sans-telechargement", action="store_true",
                    help="utiliser les images déjà présentes dans dataset_hf/")
    args = ap.parse_args()

    dossier = (CACHE / SOUS_DOSSIER) if args.sans_telechargement else telecharger()
    if not dossier.exists():
        raise SystemExit(f"Dossier introuvable : {dossier}")

    images = sorted(p for p in dossier.iterdir()
                    if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    print(f"{len(images)} images trouvées")

    cx = ouvrir_base()
    print("Chargement du catalogue depuis Supabase")
    par_pays = charger_catalogue(cx)

    deja = {r[0] for r in cx.execute("select fichier from candidats")}
    restants = [p for p in images if p.name not in deja]
    if args.limite:
        restants = restants[:args.limite]
    print(f"{len(deja)} déjà traitées, {len(restants)} à faire")

    sans_pays, echecs = set(), 0

    for n, chemin in enumerate(restants, 1):
        libelle, code = pays_du_fichier(chemin.name)
        if not code:
            sans_pays.add(libelle)

        try:
            image, detecte = detourage.detourer_fichier(chemin)
            vecteur = embed(image)
        except Exception as e:
            echecs += 1
            print(f"  ! {chemin.name} : {type(e).__name__}")
            continue

        props = proposer(vecteur, par_pays.get(code, []))
        props += [(None, None)] * (3 - len(props))

        cx.execute(
            "insert or replace into candidats "
            "(fichier, pays_dataset, pays_code, detecte, embedding, "
            " prop1_id, prop1_score, prop2_id, prop2_score, prop3_id, prop3_score) "
            "values (?,?,?,?,?,?,?,?,?,?,?)",
            (chemin.name, libelle, code, int(detecte), vecteur.tobytes(),
             props[0][0], props[0][1], props[1][0], props[1][1],
             props[2][0], props[2][1]),
        )

        if n % 100 == 0 or n == len(restants):
            cx.commit()
            print(f"  {n} / {len(restants)}")

    cx.commit()

    total = cx.execute("select count(*) from candidats").fetchone()[0]
    surs = cx.execute(
        "select count(*) from candidats where prop1_score >= 0.9").fetchone()[0]
    print(f"\n{total} candidats dans {BASE}")
    print(f"{surs} avec une proposition au-dessus de 0,90")
    if echecs:
        print(f"{echecs} images illisibles, ignorées")
    if sans_pays:
        print(f"Pays non reconnus, à ajouter dans CODES : {sorted(sans_pays)}")

    cx.close()


if __name__ == "__main__":
    main()
