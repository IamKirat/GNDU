const R = 6371008.8 // Earth radius in metres
const rad = (d: number) => (d * Math.PI) / 180

/**
 * Calculates great-circle distance between two coordinates in metres using Haversine formula.
 */
export function haversineDistance(
  aLat: number,
  aLon: number,
  bLat: number,
  bLon: number
): number {
  const dLat = rad(bLat - aLat)
  const dLon = rad(bLon - aLon)
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(rad(aLat)) * Math.cos(rad(bLat)) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(s))
}

export function pointInRing(lon: number, lat: number, ring: number[][]): boolean {
  let inside = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i]
    const [xj, yj] = ring[j]
    if ((yi > lat) !== (yj > lat) && lon < xi + (xj - xi) * (lat - yi) / (yj - yi)) inside = !inside
  }
  return inside
}

function ringCentroid(ring: number[][]) {
  const [originX, originY] = ring[0]
  let doubleArea = 0
  let cx = 0
  let cy = 0
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    // Translate before multiplying to preserve precision for small footprints.
    const ax = ring[j][0] - originX
    const ay = ring[j][1] - originY
    const bx = ring[i][0] - originX
    const by = ring[i][1] - originY
    const cross = ax * by - bx * ay
    doubleArea += cross
    cx += (ax + bx) * cross
    cy += (ay + by) * cross
  }
  const area = Math.abs(doubleArea) / 2
  const point: [number, number] = area
    ? [originX + cx / (3 * doubleArea), originY + cy / (3 * doubleArea)]
    : [originX, originY]
  return { area, point }
}

/** Picks an interior anchor in the largest part of a polygon or multipolygon. */
export function polygonLabelPoint(polygons: number[][][][]): [number, number] | undefined {
  const largest = polygons
    .filter(([exterior]) => exterior && exterior.length >= 4)
    .map((rings) => ({ rings, ...ringCentroid(rings[0]) }))
    .sort((a, b) => b.area - a.area)[0]
  if (!largest?.area) return

  const { point, rings } = largest
  const [exterior, ...holes] = rings
  if (pointInRing(...point, exterior) && !holes.some((hole) => pointInRing(...point, hole))) return point

  // A scanline between vertex latitudes avoids corners. The paired crossings
  // delimit the filled intervals, including when the shape has holes.
  const latitudes = rings.flatMap((ring) => ring.map(([, lat]) => lat)).sort((a, b) => a - b)
  let gap = 0
  let lat = latitudes[0]
  for (let i = 1; i < latitudes.length; i++) {
    const span = latitudes[i] - latitudes[i - 1]
    if (span > gap) {
      gap = span
      lat = latitudes[i - 1] + span / 2
    }
  }

  const crossings: number[] = []
  for (const ring of rings) {
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [ax, ay] = ring[j]
      const [bx, by] = ring[i]
      if ((ay > lat) !== (by > lat)) crossings.push(ax + (bx - ax) * (lat - ay) / (by - ay))
    }
  }
  crossings.sort((a, b) => a - b)
  let width = 0
  let anchor: [number, number] | undefined
  for (let i = 1; i < crossings.length; i += 2) {
    const span = crossings[i] - crossings[i - 1]
    if (span > width) {
      width = span
      anchor = [crossings[i - 1] + span / 2, lat]
    }
  }
  return anchor
}

export function formatDistance(metres: number): string {
  if (metres < 950) {
    return `${Math.round(metres / 10) * 10} m`
  }
  return `${(metres / 1000).toFixed(1)} km`
}

export function formatEta(seconds: number): string {
  const mins = Math.round(seconds / 60)
  if (mins < 1) return '< 1 min'
  if (mins < 60) return `${mins} min`
  const hrs = Math.floor(mins / 60)
  const rem = mins % 60
  return rem === 0 ? `${hrs} hr` : `${hrs} hr ${rem} min`
}
