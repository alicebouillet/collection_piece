/**
 * Drapeau d'un pays de la zone euro, à partir de son nom français.
 *
 * Images SVG du paquet flag-icons : les émojis drapeaux ne s'affichent pas
 * sous Windows (on y voit « FR » au lieu du drapeau). Seuls les drapeaux
 * utiles sont embarqués dans le site.
 */
const FICHIERS = import.meta.glob(
  '../../node_modules/flag-icons/flags/4x3/{ad,at,be,bg,cy,de,ee,es,eu,fi,fr,gr,hr,ie,it,lt,lu,lv,mc,mt,nl,pt,si,sk,sm,va}.svg',
  { eager: true, query: '?url', import: 'default' },
)

const CODES = {
  Andorre: 'ad', Autriche: 'at', Belgique: 'be', Bulgarie: 'bg', Chypre: 'cy',
  Allemagne: 'de', Estonie: 'ee', Espagne: 'es', Finlande: 'fi', France: 'fr',
  Grèce: 'gr', Croatie: 'hr', Irlande: 'ie', Italie: 'it', Lituanie: 'lt',
  Luxembourg: 'lu', Lettonie: 'lv', Monaco: 'mc', Malte: 'mt', 'Pays-Bas': 'nl',
  Portugal: 'pt', Slovénie: 'si', Slovaquie: 'sk', 'Saint-Marin': 'sm',
  Vatican: 'va', 'Zone euro': 'eu',
}

export default function Drapeau({ pays }) {
  const code = CODES[pays]
  const url = code && Object.entries(FICHIERS).find(([f]) => f.endsWith(`/${code}.svg`))?.[1]
  if (!url) return null
  return <img className="drapeau" src={url} alt="" aria-hidden="true" />
}
