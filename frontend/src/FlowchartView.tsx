import { useEffect, useMemo, useRef, useState } from 'react'
import { Excalidraw, convertToExcalidrawElements } from '@excalidraw/excalidraw'
import type { BinaryFiles } from '@excalidraw/excalidraw/types'
import type { OrderedExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import { parseMermaidToExcalidraw } from '@excalidraw/mermaid-to-excalidraw'
import { Pencil, Save, X } from 'lucide-react'
import { parseDrawingSource } from './drawingSpec'
import '@excalidraw/excalidraw/index.css'
import './FlowchartView.css'

type FlowchartScene = {
  elements: readonly OrderedExcalidrawElement[]
  files: BinaryFiles
}

type FlowchartResult = {
  source: string
  title?: string
  scene?: FlowchartScene
  error?: string
}

type ViewFormat = 'mermaid' | 'drawing'

const MAX_DIAGRAM_SIZE = 20_000
const MAX_DIAGRAM_EDGES = 80

function getInitialData(scene: FlowchartScene, zenModeEnabled = false) {
  return {
    elements: [...scene.elements],
    appState: { viewBackgroundColor: '#ffffff', zenModeEnabled },
    files: scene.files,
    scrollToContent: true,
  }
}

export default function FlowchartView({ source, format = 'mermaid' }: { source: string; format?: ViewFormat }) {
  const [result, setResult] = useState<FlowchartResult | null>(null)
  const [editorOpen, setEditorOpen] = useState(false)
  const [editorScene, setEditorScene] = useState<FlowchartScene | null>(null)
  const editorSceneRef = useRef<FlowchartScene | null>(null)
  const [previewVersion, setPreviewVersion] = useState(0)
  const sceneForPreview = result?.scene
  const previewData = useMemo(() => sceneForPreview ? getInitialData(sceneForPreview, true) : null, [sceneForPreview])
  const editorData = useMemo(() => editorScene ? getInitialData(editorScene) : null, [editorScene])

  useEffect(() => {
    let cancelled = false
    const conversion = source.length > MAX_DIAGRAM_SIZE
      ? Promise.reject(new Error('This diagram is too large to render.'))
      : format === 'drawing'
        ? Promise.resolve().then(() => parseDrawingSource(source))
        : parseMermaidToExcalidraw(source, {
          maxEdges: MAX_DIAGRAM_EDGES,
          maxTextSize: MAX_DIAGRAM_SIZE,
          themeVariables: { fontSize: '18px' },
        })

    conversion
      .then(converted => {
        if (!cancelled) {
          const title = 'title' in converted ? converted.title : undefined
          setResult({
            source,
            title,
            scene: {
              elements: convertToExcalidrawElements(converted.elements),
              files: converted.files || {},
            },
          })
        }
      })
      .catch(() => {
        if (!cancelled) setResult({ source, error: 'Could not render this drawing. Check its syntax and try again.' })
      })

    return () => { cancelled = true }
  }, [source, format])

  if (!result || result.source !== source) {
    return <div className="flowchart-status" role="status">Preparing Excalidraw drawing…</div>
  }

  if (!result.scene) {
    return (
      <section className="flowchart-error" role="status">
        <strong>Drawing unavailable</strong>
        <p>{result.error}</p>
        <details><summary>Show Mermaid source</summary><pre>{source}</pre></details>
      </section>
    )
  }
  const readyScene = result.scene

  function openEditor() {
    editorSceneRef.current = readyScene
    setEditorScene(readyScene)
    setEditorOpen(true)
  }

  function closeEditor() {
    setEditorOpen(false)
    setEditorScene(null)
    editorSceneRef.current = null
  }

  function saveEditor() {
    const updatedScene = editorSceneRef.current
    if (!updatedScene) return
    setResult({ source, scene: updatedScene })
    setPreviewVersion(version => version + 1)
    closeEditor()
  }

  return (
    <section className="flowchart-card" aria-label={format === 'drawing' ? 'Interactive illustration' : 'Interactive diagram'}>
      <header className="flowchart-heading">
        <strong>{format === 'drawing' ? result.title || 'Illustration' : 'Diagram'}</strong>
        <button type="button" className="flowchart-edit-button" onClick={openEditor}>
          <Pencil size={14} /> Edit
        </button>
      </header>
      {!editorOpen && (
        <div className="flowchart-preview">
          <Excalidraw
            key={`preview-${source}-${previewVersion}`}
            initialData={previewData}
            viewModeEnabled
            theme="light"
          />
        </div>
      )}
      {editorOpen && editorScene && (
        <div className="flowchart-editor-backdrop">
          <section className="flowchart-editor-dialog" role="dialog" aria-modal="true" aria-label="Edit flowchart">
            <header className="flowchart-editor-heading">
              <div><h3>Edit flowchart</h3><p>Arrange shapes and connections, then save to update the preview.</p></div>
              <button type="button" aria-label="Close editor" onClick={closeEditor}><X size={18} /></button>
            </header>
            <div className="flowchart-editor-canvas">
              <Excalidraw
                key={`editor-${source}`}
                initialData={editorData}
                theme="light"
                onChange={(elements, _appState, files) => {
                  editorSceneRef.current = { elements: Array.from(elements), files }
                }}
              />
            </div>
            <footer className="flowchart-editor-actions">
              <button type="button" className="flowchart-cancel-button" onClick={closeEditor}>Cancel</button>
              <button type="button" className="flowchart-save-button" onClick={saveEditor}><Save size={15} /> Save changes</button>
            </footer>
          </section>
        </div>
      )}
    </section>
  )
}
