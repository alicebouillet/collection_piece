/**
 * Isolation du disque de la pièce sur une photo.
 *
 * Les images de référence de la BCE sont des disques centrés sur fond blanc.
 * Une photo prise à la main ne leur ressemble que de loin : table, tissu,
 * ombres, pièce décentrée n'occupant qu'une partie du cadre. Détourer
 * rapproche les deux, et c'est le geste qui change le plus la qualité de la
 * reconnaissance.
 *
 * La pièce est trouvée par son contour rond (transformée de Hough sur le
 * gradient), pas par sa couleur : la première version comparait chaque pixel
 * à la couleur des coins de l'image, ce qui ne marchait que sur un fond uni
 * et clair. Sur un tissu, un papier imprimé ou un fond sombre, elle gardait
 * surtout le fond.
 *
 * Même algorithme que data/detourage.py, qui prépare les références : les
 * deux côtés doivent produire des images comparables.
 */

const TAILLE = 320 // grand côté de l'image de travail pour la détection
const SORTIE = 224 // entrée attendue par CLIP
const PART_CONTOURS = 0.92 // quantile du gradient au-delà duquel un pixel est un contour

/** Flou en boîte séparable, bords à zéro comme np.convolve(mode="same"). */
function flou(a, w, h, rayon) {
  const n = 2 * rayon + 1
  const tmp = new Float32Array(w * h)
  const out = new Float32Array(w * h)
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let somme = 0
      for (let k = -rayon; k <= rayon; k++) {
        const yy = y + k
        if (yy >= 0 && yy < h) somme += a[yy * w + x]
      }
      tmp[y * w + x] = somme / n
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let somme = 0
      for (let k = -rayon; k <= rayon; k++) {
        const xx = x + k
        if (xx >= 0 && xx < w) somme += tmp[y * w + xx]
      }
      out[y * w + x] = somme / n
    }
  }
  return out
}

/**
 * Cherche le disque dans une image en niveaux de gris (w×h, valeurs 0–255).
 * Fonction pure, sans canvas, pour pouvoir la tester hors du navigateur.
 * Renvoie {cx, cy, rayon} en pixels de cette image, ou null.
 */
export function detecterCercle(gris, w, h) {
  const g = flou(gris, w, h, 1)
  const px = (x, y) => g[Math.min(h - 1, Math.max(0, y)) * w + Math.min(w - 1, Math.max(0, x))]

  // Sobel : colonne de gauche moins colonne de droite, ligne du haut moins ligne du bas.
  const gx = new Float32Array(w * h)
  const gy = new Float32Array(w * h)
  const mag = new Float32Array(w * h)
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x
      gx[i] = px(x - 1, y - 1) + 2 * px(x - 1, y) + px(x - 1, y + 1)
        - px(x + 1, y - 1) - 2 * px(x + 1, y) - px(x + 1, y + 1)
      gy[i] = px(x - 1, y - 1) + 2 * px(x, y - 1) + px(x + 1, y - 1)
        - px(x - 1, y + 1) - 2 * px(x, y + 1) - px(x + 1, y + 1)
      mag[i] = Math.hypot(gx[i], gy[i])
    }
  }

  // Seuil au quantile, interpolé comme np.quantile.
  const tri = Float32Array.from(mag).sort()
  const pos = PART_CONTOURS * (tri.length - 1)
  const bas = Math.floor(pos)
  const seuil = Math.max(1e-3, tri[bas] + (tri[Math.min(bas + 1, tri.length - 1)] - tri[bas]) * (pos - bas))

  const xs = [], ys = [], dxs = [], dys = []
  for (let i = 0; i < mag.length; i++) {
    if (mag[i] > seuil) {
      xs.push(i % w); ys.push((i - (i % w)) / w)
      dxs.push(gx[i] / mag[i]); dys.push(gy[i] / mag[i])
    }
  }
  if (xs.length < 20) return null

  const rmin = Math.max(4, Math.floor(Math.min(w, h) * 0.08))
  const rmax = Math.floor(Math.max(w, h) * 0.5)

  // Chaque contour vote le long de sa normale, dans les deux sens : la pièce
  // peut être plus claire ou plus sombre que le fond.
  let acc = new Float32Array(w * h)
  for (let k = 0; k < xs.length; k++) {
    const x = xs[k], y = ys[k], dx = dxs[k], dy = dys[k]
    for (let r = rmin; r <= rmax; r++) {
      for (const sens of [1, -1]) {
        const cx = Math.round(x + sens * dx * r)
        const cy = Math.round(y + sens * dy * r)
        if (cx >= 0 && cx < w && cy >= 0 && cy < h) acc[cy * w + cx] += 1
      }
    }
  }
  acc = flou(acc, w, h, 2)
  let meilleur = 0
  for (let i = 1; i < acc.length; i++) if (acc[i] > acc[meilleur]) meilleur = i
  const cx0 = meilleur % w
  const cy0 = (meilleur - cx0) / w

  // Rayon : à chaque distance du centre, la part du cercle couverte par des
  // contours orientés vers lui. On retient le plus grand rayon bien couvert,
  // c'est-à-dire le bord de la pièce plutôt que celui du cœur doré.
  const hist = new Float32Array(rmax + 3)
  for (let k = 0; k < xs.length; k++) {
    const vx = xs[k] - cx0, vy = ys[k] - cy0
    const dist = Math.hypot(vx, vy)
    if (Math.abs((vx * dxs[k] + vy * dys[k]) / Math.max(dist, 1e-6)) <= 0.85) continue
    const d = Math.round(dist)
    if (d < hist.length) hist[d] += 1
  }
  const couverture = new Float32Array(hist.length)
  let maxi = 0
  for (let d = rmin; d < hist.length; d++) {
    const lisse = (hist[d - 1] || 0) + hist[d] + (hist[d + 1] || 0)
    couverture[d] = lisse / Math.max(2 * Math.PI * d, 1)
    if (couverture[d] > maxi) maxi = couverture[d]
  }
  if (maxi < 0.15) return null
  let r = rmin
  for (let d = rmin; d < couverture.length; d++) if (couverture[d] >= 0.5 * maxi) r = d

  return { cx: cx0, cy: cy0, rayon: r }
}

/** Centre et rayon du disque, en pixels de la photo d'origine, ou null. */
export function trouverDisque(bitmap) {
  const e = TAILLE / Math.max(bitmap.width, bitmap.height)
  const w = Math.max(1, Math.round(bitmap.width * e))
  const h = Math.max(1, Math.round(bitmap.height * e))

  const canvas = document.createElement('canvas')
  canvas.width = w
  canvas.height = h
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  ctx.imageSmoothingEnabled = true
  ctx.imageSmoothingQuality = 'medium'
  ctx.drawImage(bitmap, 0, 0, w, h)
  const { data } = ctx.getImageData(0, 0, w, h)

  // Niveaux de gris avec les coefficients de Pillow (ITU-R 601).
  const gris = new Float32Array(w * h)
  for (let i = 0; i < gris.length; i++) {
    gris[i] = (data[4 * i] * 299 + data[4 * i + 1] * 587 + data[4 * i + 2] * 114) / 1000
  }

  const disque = detecterCercle(gris, w, h)
  if (!disque) return null
  return { cx: disque.cx / e, cy: disque.cy / e, rayon: disque.rayon / e }
}

/**
 * Prépare une photo : décodage et proposition d'un cercle de recadrage.
 *
 * Le cercle est une proposition, pas un verdict — l'interface laisse
 * l'ajuster. `detecte` indique si la détection a abouti ou si on retombe
 * sur un cercle centré par défaut.
 */
export async function preparer(fichier) {
  const bitmap = await createImageBitmap(fichier)
  const disque = trouverDisque(bitmap)

  if (disque) return { bitmap, cercle: disque, detecte: true }

  const cote = Math.min(bitmap.width, bitmap.height)
  return {
    bitmap,
    cercle: { cx: bitmap.width / 2, cy: bitmap.height / 2, rayon: cote / 2 },
    detecte: false,
  }
}

/**
 * Rend la pièce détourée dans un canvas 224×224, sur fond blanc.
 *
 * Le fond est blanc et non noir, contrairement à la version serveur : les
 * images de référence de la BCE sont sur blanc, et leur ressembler compte
 * plus que de supprimer un maximum d'information.
 */
export function rendre(bitmap, cercle) {
  const r = cercle.rayon * 1.08
  const source = { x: cercle.cx - r, y: cercle.cy - r, cote: r * 2 }

  // Réduction par paliers de moitié. Un navigateur qui passe de 3000 px à
  // 224 en une seule fois sous-échantillonne brutalement : il ne retient
  // qu'un pixel sur treize et le résultat est mou. En divisant par deux à
  // chaque étape, chaque pixel conserve la moyenne de ses voisins.
  let courant = document.createElement('canvas')
  let cote = Math.min(Math.ceil(source.cote), 2048)
  courant.width = cote
  courant.height = cote
  let ctx = courant.getContext('2d')
  ctx.imageSmoothingEnabled = true
  ctx.imageSmoothingQuality = 'high'
  ctx.drawImage(bitmap, source.x, source.y, source.cote, source.cote, 0, 0, cote, cote)

  while (cote > SORTIE * 2) {
    const suivant = document.createElement('canvas')
    const nouveau = Math.max(SORTIE, Math.round(cote / 2))
    suivant.width = nouveau
    suivant.height = nouveau
    const c = suivant.getContext('2d')
    c.imageSmoothingEnabled = true
    c.imageSmoothingQuality = 'high'
    c.drawImage(courant, 0, 0, cote, cote, 0, 0, nouveau, nouveau)
    courant = suivant
    cote = nouveau
  }

  const canvas = document.createElement('canvas')
  canvas.width = SORTIE
  canvas.height = SORTIE
  const final = canvas.getContext('2d')
  final.fillStyle = '#ffffff'
  final.fillRect(0, 0, SORTIE, SORTIE)
  final.imageSmoothingEnabled = true
  final.imageSmoothingQuality = 'high'

  final.save()
  final.beginPath()
  final.arc(SORTIE / 2, SORTIE / 2, SORTIE / 2, 0, Math.PI * 2)
  final.clip()
  final.drawImage(courant, 0, 0, cote, cote, 0, 0, SORTIE, SORTIE)
  final.restore()

  accentuer(final)
  return canvas
}

/**
 * Légère accentuation, pour compenser l'adoucissement inévitable de la
 * réduction. Masque flou simplifié : on soustrait une version moyennée.
 */
function accentuer(ctx, force = 0.45) {
  const image = ctx.getImageData(0, 0, SORTIE, SORTIE)
  const src = image.data
  const copie = new Uint8ClampedArray(src)

  for (let y = 1; y < SORTIE - 1; y++) {
    for (let x = 1; x < SORTIE - 1; x++) {
      const i = (y * SORTIE + x) * 4
      for (let c = 0; c < 3; c++) {
        const moyenne =
          (copie[i - SORTIE * 4 + c] +
            copie[i + SORTIE * 4 + c] +
            copie[i - 4 + c] +
            copie[i + 4 + c]) / 4
        src[i + c] = copie[i + c] + (copie[i + c] - moyenne) * force
      }
    }
  }

  ctx.putImageData(image, 0, 0)
}
