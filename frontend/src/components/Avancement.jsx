import { useMemo, useState } from 'react'
import Drapeau from './Drapeau'

const part = (n, total) => (total ? Math.round((n / total) * 100) : 0)

function compter(pieces) {
  const possedees = pieces.filter((p) => p.possedee).length
  return { possedees, total: pieces.length, part: part(possedees, pieces.length) }
}

/** Une jauge fine avec « possédées / total » à côté. */
function Jauge({ compte, vide = '—' }) {
  if (!compte.total) return <span className="stat-vide">{vide}</span>
  return (
    <span className="stat-jauge">
      <span className="stat-jauge-ligne">
        <span className="stat-jauge-part" style={{ width: `${compte.part}%` }} />
      </span>
      <span className="stat-jauge-texte">
        {compte.possedees}<span className="stat-sur"> / {compte.total}</span>
      </span>
    </span>
  )
}

const TRIS = {
  avancement: (a, b) => b.total.part - a.total.part || a.pays.localeCompare(b.pays, 'fr'),
  manquantes: (a, b) =>
    b.total.total - b.total.possedees - (a.total.total - a.total.possedees)
    || a.pays.localeCompare(b.pays, 'fr'),
  alphabetique: (a, b) => a.pays.localeCompare(b.pays, 'fr'),
}

/**
 * Statistiques de remplissage : le total, la répartition courantes /
 * commémoratives, et le détail par pays. Un clic sur un pays filtre l'album.
 */
export default function Avancement({ pieces, paysActif, onChoisirPays }) {
  const [tri, setTri] = useState('avancement')

  const stats = useMemo(() => {
    const parPays = new Map()
    for (const p of pieces) {
      if (!parPays.has(p.pays)) parPays.set(p.pays, [])
      parPays.get(p.pays).push(p)
    }
    const pays = [...parPays.entries()].map(([nom, liste]) => ({
      pays: nom,
      total: compter(liste),
      courantes: compter(liste.filter((p) => p.type === 'courante')),
      commemoratives: compter(liste.filter((p) => p.type === 'commemorative')),
    }))

    return {
      total: compter(pieces),
      courantes: compter(pieces.filter((p) => p.type === 'courante')),
      commemoratives: compter(pieces.filter((p) => p.type === 'commemorative')),
      pays,
      paysComplets: pays.filter((p) => p.total.total && p.total.possedees === p.total.total).length,
    }
  }, [pieces])

  const lignes = useMemo(() => [...stats.pays].sort(TRIS[tri]), [stats.pays, tri])

  return (
    <div className="avancement">
      <p className="avancement-chiffre">
        <strong>{stats.total.possedees}</strong>
        <span> sur {stats.total.total} pièces · {stats.total.part} %</span>
      </p>

      <div className="avancement-ligne">
        <div className="avancement-part" style={{ width: `${stats.total.part}%` }} />
      </div>

      <div className="stat-types">
        <div className="stat-type">
          <span className="stat-type-nom">Courantes</span>
          <Jauge compte={stats.courantes} />
          <span className="stat-type-part">{stats.courantes.part} %</span>
        </div>
        <div className="stat-type">
          <span className="stat-type-nom">Commémoratives</span>
          <Jauge compte={stats.commemoratives} />
          <span className="stat-type-part">{stats.commemoratives.part} %</span>
        </div>
      </div>

      <details className="stat-pays">
        <summary>
          Détail par pays
          <span className="stat-pays-resume">
            {stats.paysComplets} complet{stats.paysComplets > 1 ? 's' : ''} sur {stats.pays.length}
          </span>
        </summary>

        <div className="stat-pays-outils">
          <label>
            Trier par
            <select value={tri} onChange={(e) => setTri(e.target.value)}>
              <option value="avancement">avancement</option>
              <option value="manquantes">pièces manquantes</option>
              <option value="alphabetique">ordre alphabétique</option>
            </select>
          </label>
          {paysActif !== 'tous' && (
            <button className="lien" onClick={() => onChoisirPays('tous')}>
              Afficher tous les pays
            </button>
          )}
        </div>

        <div className="stat-table-boite">
          <table className="stat-table">
            <thead>
              <tr>
                <th>Pays</th>
                <th>Courantes</th>
                <th>Commémoratives</th>
                <th className="stat-num">Total</th>
              </tr>
            </thead>
            <tbody>
              {lignes.map((l) => {
                const complet = l.total.total && l.total.possedees === l.total.total
                return (
                  <tr
                    key={l.pays}
                    className={l.pays === paysActif ? 'stat-actif' : undefined}
                    onClick={() => onChoisirPays(l.pays === paysActif ? 'tous' : l.pays)}
                    title="Afficher ce pays dans l'album"
                  >
                    <td className="stat-nom"><Drapeau pays={l.pays} />{l.pays}</td>
                    <td><Jauge compte={l.courantes} /></td>
                    <td><Jauge compte={l.commemoratives} vide="aucune" /></td>
                    <td className={`stat-num${complet ? ' stat-complet' : ''}`}>
                      {complet ? 'complet' : `${l.total.part} %`}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  )
}
