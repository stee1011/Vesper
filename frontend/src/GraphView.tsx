import { useState } from 'react'
import type { PointerEvent } from 'react'
import { Minus, Palette, Plus, RotateCcw } from 'lucide-react'
import './GraphView.css'

type Point = [number, number]
type Series = { name: string; color?: string; points: Point[] }
type GraphSpec = { title: string; xLabel: string; yLabel: string; series: Series[] }
type Domain = [number, number]
type HoverPoint = { seriesIndex: number; pointIndex: number; x: number; y: number }

const WIDTH = 720
const HEIGHT = 390
const PLOT = { left: 76, right: 24, top: 34, bottom: 62 }
const SERIES_PALETTE = [
  { name: 'Brown', value: '#81543a' },
  { name: 'Blue', value: '#2563eb' },
  { name: 'Green', value: '#15803d' },
  { name: 'Purple', value: '#7c3aed' },
  { name: 'Rose', value: '#c0265a' },
  { name: 'Teal', value: '#0f766e' },
]
const TICK_COUNT = 5

function getSeriesColor(series: Series, index: number, overrides: Record<number, string>) {
  return overrides[index] || series.color || SERIES_PALETTE[index % SERIES_PALETTE.length].value
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseGraphSpec(source: string): { data?: GraphSpec; error?: string } {
  if (source.length > 200_000) return { error: 'The graph data is too large to render.' }

  let value: unknown
  try {
    value = JSON.parse(source)
  } catch {
    return { error: 'The graph data is not valid JSON.' }
  }

  if (!isRecord(value) || !Array.isArray(value.series) || value.series.length === 0 || value.series.length > 6) {
    return { error: 'Expected a graph object with between 1 and 6 data series.' }
  }

  const series: Series[] = []
  for (const item of value.series) {
    if (
      !isRecord(item) ||
      typeof item.name !== 'string' ||
      !item.name.trim() ||
      item.name.length > 80 ||
      !Array.isArray(item.points) ||
      item.points.length < 2 ||
      item.points.length > 256 ||
      (item.color !== undefined && (typeof item.color !== 'string' || !/^#[\da-f]{6}$/i.test(item.color)))
    ) {
      return { error: 'Each series needs a name, 2–256 numeric points, and an optional six-digit hex color.' }
    }

    const points: Point[] = []
    for (const point of item.points) {
      if (
        !Array.isArray(point) ||
        point.length !== 2 ||
        typeof point[0] !== 'number' ||
        typeof point[1] !== 'number' ||
        !Number.isFinite(point[0]) ||
        !Number.isFinite(point[1]) ||
        Math.abs(point[0]) > 1e100 ||
        Math.abs(point[1]) > 1e100
      ) {
        return { error: 'Graph coordinates must be finite numbers within a plottable range.' }
      }
      points.push([point[0], point[1]])
    }
    series.push({
      name: item.name.trim(),
      ...(typeof item.color === 'string' ? { color: item.color.toLowerCase() } : {}),
      points,
    })
  }

  const label = (candidate: unknown, fallback: string, limit: number) =>
    typeof candidate === 'string' ? candidate.trim().slice(0, limit) || fallback : fallback

  return {
    data: {
      title: label(value.title, 'Interactive graph', 120),
      xLabel: label(value.xLabel, 'x', 40),
      yLabel: label(value.yLabel, 'y', 40),
      series,
    },
  }
}

function createDomain(values: number[]): Domain {
  const min = Math.min(...values)
  const max = Math.max(...values)
  const range = max - min
  const padding = range === 0 ? Math.max(Math.abs(min) * 0.1, 1) : range * 0.06
  return [min - padding, max + padding]
}

function zoomDomain([min, max]: Domain, zoom: number): Domain {
  const center = min / 2 + max / 2
  const halfRange = (max - min) / (2 * zoom)
  return [center - halfRange, center + halfRange]
}

function formatNumber(value: number) {
  return new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 }).format(value)
}

export default function GraphView({ source }: { source: string }) {
  const result = parseGraphSpec(source)
  const [zoom, setZoom] = useState(1)
  const [hiddenSeries, setHiddenSeries] = useState<Set<number>>(() => new Set())
  const [colorOverrides, setColorOverrides] = useState<Record<number, string>>({})
  const [openColorPicker, setOpenColorPicker] = useState<number | null>(null)
  const [hover, setHover] = useState<HoverPoint | null>(null)

  if (!result.data) {
    return (
      <section className="graph-error" role="status">
        <strong>Couldn’t render this graph.</strong>
        <p>{result.error}</p>
        <details>
          <summary>Show graph data</summary>
          <pre>{source}</pre>
        </details>
      </section>
    )
  }

  const graph = result.data
  const allPoints = graph.series.flatMap(series => series.points)
  const baseXDomain = createDomain(allPoints.map(point => point[0]))
  const baseYDomain = createDomain(allPoints.map(point => point[1]))
  const xDomain = zoomDomain(baseXDomain, zoom)
  const yDomain = zoomDomain(baseYDomain, zoom)
  const plotWidth = WIDTH - PLOT.left - PLOT.right
  const plotHeight = HEIGHT - PLOT.top - PLOT.bottom
  const xToSvg = (x: number) => PLOT.left + ((x - xDomain[0]) / (xDomain[1] - xDomain[0])) * plotWidth
  const yToSvg = (y: number) => PLOT.top + (1 - (y - yDomain[0]) / (yDomain[1] - yDomain[0])) * plotHeight
  const xTicks = Array.from({ length: TICK_COUNT }, (_, index) =>
    xDomain[0] + ((xDomain[1] - xDomain[0]) * index) / (TICK_COUNT - 1),
  )
  const yTicks = Array.from({ length: TICK_COUNT }, (_, index) =>
    yDomain[1] - ((yDomain[1] - yDomain[0]) * index) / (TICK_COUNT - 1),
  )
  function handlePointerMove(event: PointerEvent<SVGSVGElement>) {
    const bounds = event.currentTarget.getBoundingClientRect()
    const pointerX = ((event.clientX - bounds.left) / bounds.width) * WIDTH
    const pointerY = ((event.clientY - bounds.top) / bounds.height) * HEIGHT
    let nearest: HoverPoint | null = null
    let nearestDistance = 24 * 24

    graph.series.forEach((series, seriesIndex) => {
      if (hiddenSeries.has(seriesIndex)) return
      series.points.forEach(([x, y], pointIndex) => {
        const svgX = xToSvg(x)
        const svgY = yToSvg(y)
        const distance = (svgX - pointerX) ** 2 + (svgY - pointerY) ** 2
        if (distance < nearestDistance) {
          nearestDistance = distance
          nearest = { seriesIndex, pointIndex, x: svgX, y: svgY }
        }
      })
    })
    setHover(nearest)
  }

  function toggleSeries(index: number) {
    setHiddenSeries(current => {
      const next = new Set(current)
      if (next.has(index)) next.delete(index)
      else next.add(index)
      return next
    })
    setHover(null)
  }

  const activeHover = hover && !hiddenSeries.has(hover.seriesIndex) ? hover : null
  const hoveredSeries = activeHover ? graph.series[activeHover.seriesIndex] : null
  const hoveredPoint = activeHover
    ? graph.series[activeHover.seriesIndex].points[activeHover.pointIndex]
    : undefined
  const hoveredColor = activeHover && hoveredSeries
    ? getSeriesColor(hoveredSeries, activeHover.seriesIndex, colorOverrides)
    : undefined

  return (
    <section className="graph-card" aria-label={graph.title}>
      <header className="graph-heading">
        <h3>{graph.title}</h3>
        <div className="graph-controls" aria-label="Graph zoom controls">
          <button type="button" aria-label="Zoom out" onClick={() => { setZoom(value => Math.max(0.5, value / 1.25)); setHover(null) }}>
            <Minus size={17} />
          </button>
          <span aria-live="polite">{Math.round(zoom * 100)}%</span>
          <button type="button" aria-label="Zoom in" onClick={() => { setZoom(value => Math.min(8, value * 1.25)); setHover(null) }}>
            <Plus size={17} />
          </button>
          <button type="button" aria-label="Reset graph zoom" onClick={() => { setZoom(1); setHover(null) }}>
            <RotateCcw size={16} />
          </button>
        </div>
      </header>

      <div className="graph-series" aria-label="Toggle graph series">
        {graph.series.map((series, index) => {
          const color = getSeriesColor(series, index, colorOverrides)
          return (
            <div className="graph-series-item" key={`${series.name}-${index}`}>
              <button
                type="button"
                aria-pressed={!hiddenSeries.has(index)}
                className={`graph-series-toggle ${hiddenSeries.has(index) ? 'is-hidden' : ''}`}
                onClick={() => toggleSeries(index)}
              >
                <span style={{ backgroundColor: color }} />
                {series.name}
              </button>
              <div className="graph-color-picker">
                <button
                  type="button"
                  className="graph-color-trigger"
                  aria-label={`Change ${series.name} color`}
                  aria-expanded={openColorPicker === index}
                  onClick={() => setOpenColorPicker(current => current === index ? null : index)}
                >
                  <Palette size={15} />
                </button>
                {openColorPicker === index && (
                  <div className="graph-color-options" role="group" aria-label={`Colors for ${series.name}`}>
                    {SERIES_PALETTE.map(option => (
                      <button
                        type="button"
                        key={option.name}
                        title={`${option.name} for ${series.name}`}
                        aria-label={`Use ${option.name} for ${series.name}`}
                        aria-pressed={color === option.value}
                        onClick={() => {
                          setColorOverrides(current => ({ ...current, [index]: option.value }))
                          setOpenColorPicker(null)
                          setHover(null)
                        }}
                      >
                        <span style={{ backgroundColor: option.value }} />
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )
        })}
      </div>

      <div className="graph-plot-wrap">
        <svg
          className="graph-svg"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          role="img"
          aria-label={`${graph.title}. Interactive line graph. Hover over the curve for values; use the controls to zoom.`}
          onPointerMove={handlePointerMove}
          onPointerLeave={() => setHover(null)}
        >
          <title>{graph.title}</title>
          <desc>{graph.series.map(series => series.name).join(', ')}</desc>
          <rect
            className="graph-plot-bg"
            x={PLOT.left}
            y={PLOT.top}
            width={plotWidth}
            height={plotHeight}
            rx="12"
          />

          {yTicks.map((tick, index) => {
            const y = yToSvg(tick)
            return (
              <g key={`y-${index}`}>
                <line className="graph-grid-line" x1={PLOT.left} x2={WIDTH - PLOT.right} y1={y} y2={y} />
                <text className="graph-tick-label" x={PLOT.left - 10} y={y + 4} textAnchor="end">{formatNumber(tick)}</text>
              </g>
            )
          })}
          {xTicks.map((tick, index) => {
            const x = xToSvg(tick)
            return (
              <g key={`x-${index}`}>
                <line className="graph-grid-line" x1={x} x2={x} y1={PLOT.top} y2={HEIGHT - PLOT.bottom} />
                <text className="graph-tick-label" x={x} y={HEIGHT - PLOT.bottom + 22} textAnchor="middle">{formatNumber(tick)}</text>
              </g>
            )
          })}

          <line className="graph-axis-line" x1={PLOT.left} x2={PLOT.left} y1={PLOT.top} y2={HEIGHT - PLOT.bottom} />
          <line className="graph-axis-line" x1={PLOT.left} x2={WIDTH - PLOT.right} y1={HEIGHT - PLOT.bottom} y2={HEIGHT - PLOT.bottom} />
          <text className="graph-axis-label" x={PLOT.left + plotWidth / 2} y={HEIGHT - 8} textAnchor="middle">{graph.xLabel}</text>
          <text className="graph-axis-label" transform={`rotate(-90 17 ${PLOT.top + plotHeight / 2})`} x="17" y={PLOT.top + plotHeight / 2} textAnchor="middle">{graph.yLabel}</text>

          {graph.series.map((series, seriesIndex) => {
            if (hiddenSeries.has(seriesIndex)) return null
            const path = series.points
              .map(([x, y], pointIndex) => `${pointIndex === 0 ? 'M' : 'L'} ${xToSvg(x).toFixed(2)} ${yToSvg(y).toFixed(2)}`)
              .join(' ')
            return (
              <path
                key={`${series.name}-path`}
                className="graph-line"
                d={path}
                stroke={getSeriesColor(series, seriesIndex, colorOverrides)}
              />
            )
          })}
          {activeHover && (
            <circle className="graph-hover-point" cx={activeHover.x} cy={activeHover.y} r="5.5" stroke={hoveredColor} />
          )}
        </svg>

        {activeHover && hoveredSeries && hoveredPoint && (
          <div
            className="graph-tooltip"
            role="status"
            style={{ left: `${(activeHover.x / WIDTH) * 100}%`, top: `${(activeHover.y / HEIGHT) * 100}%`, borderColor: hoveredColor }}
          >
            <strong style={{ color: hoveredColor }}>{hoveredSeries.name}</strong>
            <span>{graph.xLabel}: {formatNumber(hoveredPoint[0])}</span>
            <span>{graph.yLabel}: {formatNumber(hoveredPoint[1])}</span>
          </div>
        )}
      </div>

      <details className="graph-values">
        <summary>View plotted values</summary>
        <div className="graph-tables">
          {graph.series.map((series, index) => (
            <table key={`${series.name}-table-${index}`}>
              <caption>{series.name}</caption>
              <thead><tr><th scope="col">{graph.xLabel}</th><th scope="col">{graph.yLabel}</th></tr></thead>
              <tbody>
                {series.points.map(([x, y], pointIndex) => (
                  <tr key={`${pointIndex}-${x}`}><td>{formatNumber(x)}</td><td>{formatNumber(y)}</td></tr>
                ))}
              </tbody>
            </table>
          ))}
        </div>
      </details>
    </section>
  )
}
