#!/usr/bin/env python3
"""
Ajoute des variantes simulées de chaque image BCE comme références.

    python augmenter_bce.py --apercu          # 1 planche d'exemples, rien n'est envoyé
    python augmenter_bce.py --limite 20       # test sur 20 pièces
    python augmenter_bce.py                   # toutes les pièces
    python augmenter_bce.py --supprimer       # retire toutes les variantes de Supabase

Chaque image studio de la BCE est déclinée en VARIANTES photos simulées :
pièce tournée, vue de biais, plus ou moins éclairée, reflet, flou, bruit,
compression. Chaque variante passe ensuite par le même détourage que les
photos prises dans l'app, puis par CLIP, et part dans coin_embeddings avec
source = 'augmente'.

Toutes les pièces reçoivent le même nombre de variantes. La recherche garde
la meilleure ressemblance par pièce : une pièce mieux dotée en références
aurait plus de chances de sortir en tête, et la reconnaissance pencherait
vers elle.

Reprenable : une pièce qui a déjà ses variantes est sautée.
"""

from __future__ import annotations

import argparse
import io
import os
import zlib
import random
from pathlib import Path
from time import sleep

import numpy as np
from dotenv import load_dotenv
from PIL import Image, ImageEnhance, ImageFilter

import detourage

load_dotenv()

RACINE = Path(__file__).resolve().parent
ORIGINAUX = RACINE / "images"                               # pleine résolution
ALLEGEES = RACINE.parent / "frontend" / "public" / "coins"  # repli
VARIANTES = 8
LOT = 25
SOURCE = "augmente"


# --------------------------------------------------------- transformations

def sur_fond(piece: Image.Image, rng: random.Random) -> Image.Image:
    """
    Pose la pièce sur un fond clair plus grand, un peu décentrée et plus ou
    moins grande : le détourage doit la retrouver, comme sur une vraie photo.
    """
    cote = piece.width
    toile = int(cote * rng.uniform(1.15, 1.6))
    teinte = rng.randint(225, 255)
    fond = Image.new("RGB", (toile, toile), (teinte, teinte, max(200, teinte - rng.randint(0, 15))))
    marge = toile - cote
    x = int(marge / 2 + rng.uniform(-0.3, 0.3) * marge)
    y = int(marge / 2 + rng.uniform(-0.3, 0.3) * marge)
    masque = Image.new("L", piece.size, 0)
    from PIL import ImageDraw
    ImageDraw.Draw(masque).ellipse((1, 1, cote - 2, cote - 2), fill=255)
    fond.paste(piece, (x, y), masque)
    return fond


def de_biais(piece: Image.Image, rng: random.Random) -> Image.Image:
    """Vue de biais : la pièce devient une ellipse, puis tourne."""
    blanc = (255, 255, 255)
    aplati = piece.resize((max(1, int(piece.width * rng.uniform(0.82, 1.0))), piece.height),
                          Image.LANCZOS)
    carre = Image.new("RGB", piece.size, blanc)
    carre.paste(aplati, ((piece.width - aplati.width) // 2, 0))
    return carre.rotate(rng.uniform(0, 180), resample=Image.BICUBIC, fillcolor=blanc)


def reflet(image: Image.Image, rng: random.Random) -> Image.Image:
    """Tache de lumière diffuse : le reflet d'une lampe sur le métal."""
    a = np.asarray(image, dtype=np.float32)
    h, w = a.shape[:2]
    cy, cx = rng.uniform(0.25, 0.75) * h, rng.uniform(0.25, 0.75) * w
    rayon = rng.uniform(0.12, 0.3) * min(h, w)
    yy, xx = np.ogrid[:h, :w]
    tache = np.exp(-((yy - cy) ** 2 + (xx - cx) ** 2) / (2 * rayon ** 2))
    force = rng.uniform(0.25, 0.6)
    a = a + (255 - a) * (tache[..., None] * force)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def variante(piece: Image.Image, graine: int) -> Image.Image:
    rng = random.Random(graine)
    blanc = (255, 255, 255)

    image = piece.rotate(rng.uniform(0, 360), resample=Image.BICUBIC, fillcolor=blanc)
    if rng.random() < 0.6:
        image = de_biais(image, rng)

    image = ImageEnhance.Brightness(image).enhance(rng.uniform(0.7, 1.15))
    image = ImageEnhance.Contrast(image).enhance(rng.uniform(0.7, 1.25))
    image = ImageEnhance.Color(image).enhance(rng.uniform(0.6, 1.3))
    if rng.random() < 0.5:  # lumière chaude d'intérieur
        r, v, b = image.split()
        b = b.point(lambda p: p * rng.uniform(0.82, 0.95))
        image = Image.merge("RGB", (r, v, b))
    if rng.random() < 0.5:
        image = reflet(image, rng)

    image = sur_fond(image, rng)

    if rng.random() < 0.7:
        image = image.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 1.6)))
    if rng.random() < 0.6:
        a = np.asarray(image, dtype=np.float32)
        a += np.random.default_rng(graine).normal(0, rng.uniform(2, 9), a.shape)
        image = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))

    # Compression d'un téléphone ou d'une messagerie.
    tampon = io.BytesIO()
    image.save(tampon, "JPEG", quality=rng.randint(45, 85))
    tampon.seek(0)
    return Image.open(tampon).convert("RGB")


def image_bce(image_url: str) -> Image.Image | None:
    nom = Path(image_url).name
    for dossier in (ORIGINAUX, ALLEGEES):
        if (dossier / nom).exists():
            with Image.open(dossier / nom) as im:
                return im.convert("RGB")
    return None


# ----------------------------------------------------------------- envoi

def client():
    from supabase import create_client
    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])


def reessayer(appel):
    for tentative in range(1, 6):
        try:
            return appel()
        except Exception as e:
            if tentative == 5:
                raise
            attente = 2 ** tentative
            print(f"    réseau instable ({type(e).__name__}), nouvel essai dans {attente}s")
            sleep(attente)


def tous(sb, table: str, colonnes: str, filtre=None) -> list[dict]:
    lignes, debut = [], 0
    while True:
        requete = sb.table(table).select(colonnes)
        if filtre:
            requete = filtre(requete)
        lot = reessayer(lambda: requete.range(debut, debut + 999).execute().data)
        lignes += lot
        if len(lot) < 1000:
            return lignes
        debut += 1000


# ------------------------------------------------------------------ main

def apercu() -> None:
    images = sorted(ALLEGEES.glob("*.jpg"))[:3] or sorted(ORIGINAUX.glob("*.jpg"))[:3]
    cases = []
    for chemin in images:
        with Image.open(chemin) as im:
            piece = im.convert("RGB")
        rangee = [piece.resize((180, 180))]
        for k in range(VARIANTES):
            brute = variante(piece, zlib.crc32(f'{chemin.name}-{k}'.encode()))
            detouree, _ = detourage.detourer(brute)
            rangee.append(detouree.resize((180, 180)))
        cases.append(rangee)
    planche = Image.new("RGB", (180 * (VARIANTES + 1), 180 * len(cases)), "white")
    for i, rangee in enumerate(cases):
        for j, case in enumerate(rangee):
            planche.paste(case, (j * 180, i * 180))
    sortie = RACINE / "apercu_augmentation.jpg"
    planche.save(sortie, quality=90)
    print(f"Planche enregistrée : {sortie}")
    print("Première colonne : l'image BCE. Les suivantes : les variantes, telles que CLIP les verra.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apercu", action="store_true", help="planche d'exemples, sans envoi")
    ap.add_argument("--limite", type=int, help="ne traiter que N pièces (test)")
    ap.add_argument("--supprimer", action="store_true", help="retirer toutes les variantes")
    args = ap.parse_args()

    if args.apercu:
        apercu()
        return

    sb = client()

    if args.supprimer:
        reessayer(lambda: sb.table("coin_embeddings").delete().eq("source", SOURCE).execute())
        print("Variantes supprimées. Pense à : reindex index coin_embeddings_vector_idx;")
        return

    from dataset_prepare import embed  # même CLIP, même normalisation

    types = tous(sb, "coin_types", "id, valeur, image_url")
    deja = {r["coin_type_id"] for r in
            tous(sb, "coin_embeddings", "coin_type_id", lambda q: q.eq("source", SOURCE))}
    restants = [t for t in types if t["id"] not in deja]
    if args.limite:
        restants = restants[:args.limite]
    print(f"{len(types)} pièces, {len(deja)} déjà augmentées, {len(restants)} à faire "
          f"({VARIANTES} variantes chacune)")

    lot, manquantes = [], []
    for n, t in enumerate(restants, 1):
        piece = image_bce(t["image_url"])
        if piece is None:
            manquantes.append(t["id"])
            continue
        for k in range(VARIANTES):
            brute = variante(piece, zlib.crc32(f'{t["id"]}-{k}'.encode()))
            detouree, _ = detourage.detourer(brute)
            lot.append({
                "coin_type_id": t["id"],
                "valeur": t["valeur"],
                "embedding": embed(detouree).tolist(),
                "source": SOURCE,
                "image_url": f"{t['image_url']}#variante-{k + 1}",
            })
        if len(lot) >= LOT * VARIANTES // 4 or n == len(restants):
            envoi = list(lot)
            reessayer(lambda: sb.table("coin_embeddings").insert(envoi).execute())
            lot.clear()
            print(f"  {n} / {len(restants)}")
            sleep(0.3)

    if manquantes:
        print(f"{len(manquantes)} images BCE introuvables sur le disque : {manquantes[:5]}")
    print("\nTerminé. Dans le SQL Editor de Supabase :")
    print("  reindex index coin_embeddings_vector_idx;")


if __name__ == "__main__":
    main()
