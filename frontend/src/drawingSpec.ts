import type { ExcalidrawElementSkeleton } from '@excalidraw/excalidraw/data/transform'

const MAX_DRAWING_ELEMENTS = 80
const MAX_DRAWING_COORDINATE = 2_000

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function parseDrawingSource(source: string) {
  const parsed: unknown = JSON.parse(source)
  if (!isRecord(parsed) || !Array.isArray(parsed.elements) || parsed.elements.length === 0 || parsed.elements.length > MAX_DRAWING_ELEMENTS) {
    throw new Error('Drawing must contain between 1 and 80 elements.')
  }

  const title = typeof parsed.title === 'string' ? parsed.title.trim().slice(0, 100) : ''
  const elements: ExcalidrawElementSkeleton[] = parsed.elements.map((item, index) => {
    if (!isRecord(item)) throw new Error(`Drawing element ${index + 1} must be an object.`)

    const type = item.type
    const coordinate = (value: unknown): value is number =>
      typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= MAX_DRAWING_COORDINATE
    const dimension = (value: unknown): value is number =>
      typeof value === 'number' && Number.isFinite(value) && value >= 1 && value <= MAX_DRAWING_COORDINATE
    const strokeColor = item.strokeColor === undefined ? '#2b1d14' : item.strokeColor
    if (typeof strokeColor !== 'string' || !/^#[\da-f]{6}$/i.test(strokeColor)) {
      throw new Error(`Drawing element ${index + 1} has an invalid stroke color.`)
    }
    const backgroundColor = item.backgroundColor === undefined ? 'transparent' : item.backgroundColor
    if (typeof backgroundColor !== 'string' || (backgroundColor !== 'transparent' && !/^#[\da-f]{6}$/i.test(backgroundColor))) {
      throw new Error(`Drawing element ${index + 1} has an invalid fill color.`)
    }
    const style = { strokeColor, backgroundColor }
    const label = typeof item.label === 'string' && item.label.trim()
      ? { text: item.label.trim().slice(0, 160), fontSize: 18 }
      : undefined

    if (type === 'rectangle' || type === 'ellipse' || type === 'diamond') {
      if (!coordinate(item.x) || !coordinate(item.y) || !dimension(item.width) || !dimension(item.height)) {
        throw new Error(`Drawing element ${index + 1} has invalid geometry.`)
      }
      return { type, x: item.x, y: item.y, width: item.width, height: item.height, label, ...style }
    }

    if (type === 'text') {
      if (!coordinate(item.x) || !coordinate(item.y) || typeof item.text !== 'string' || !item.text.trim() || item.text.length > 200) {
        throw new Error(`Drawing element ${index + 1} has invalid text or position.`)
      }
      return { type, x: item.x, y: item.y, text: item.text.trim(), fontSize: 18, strokeColor }
    }

    if (type === 'line' || type === 'arrow') {
      const { x1, y1, x2, y2 } = item
      if (!coordinate(x1) || !coordinate(y1) || !coordinate(x2) || !coordinate(y2) || (x1 === x2 && y1 === y2)) {
        throw new Error(`Drawing element ${index + 1} has invalid endpoints.`)
      }
      const x = Math.min(x1, x2)
      const y = Math.min(y1, y2)
      const labelText = typeof item.label === 'string' ? item.label.trim().slice(0, 100) : ''
      return {
        type,
        x,
        y,
        width: Math.abs(x2 - x1),
        height: Math.abs(y2 - y1),
        points: [[x1 - x, y1 - y] as [number, number], [x2 - x, y2 - y] as [number, number]],
        ...(labelText ? { label: { text: labelText, fontSize: 16 } } : {}),
        ...style,
      }
    }

    throw new Error(`Drawing element ${index + 1} uses an unsupported type.`)
  })

  return { title: title || 'Illustration', elements, files: {} }
}
