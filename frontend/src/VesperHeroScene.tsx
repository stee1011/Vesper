import { Component, useEffect, useMemo, useRef, useState, type ErrorInfo, type ReactNode } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import * as THREE from 'three'

function createLunarTexture() {
  const canvas = document.createElement('canvas')
  canvas.width = 1024
  canvas.height = 512
  const context = canvas.getContext('2d')
  if (!context) throw new Error('Could not create the Vesper 3D surface texture.')

  const base = context.createLinearGradient(0, 0, canvas.width, canvas.height)
  base.addColorStop(0, '#d7a47c')
  base.addColorStop(0.48, '#9d6d50')
  base.addColorStop(1, '#5d4b48')
  context.fillStyle = base
  context.fillRect(0, 0, canvas.width, canvas.height)

  let seed = 101
  const random = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0
    return seed / 4294967296
  }

  for (let index = 0; index < 620; index += 1) {
    const x = random() * canvas.width
    const y = random() * canvas.height
    const radius = 1.5 + random() * (index < 90 ? 20 : 8)
    const shade = random() > 0.48
    const crater = context.createRadialGradient(x - radius * 0.24, y - radius * 0.3, radius * 0.05, x, y, radius)
    crater.addColorStop(0, shade ? 'rgba(57, 39, 36, 0.72)' : 'rgba(255, 220, 184, 0.38)')
    crater.addColorStop(0.62, shade ? 'rgba(67, 45, 40, 0.34)' : 'rgba(190, 132, 91, 0.2)')
    crater.addColorStop(0.84, shade ? 'rgba(237, 187, 143, 0.45)' : 'rgba(69, 49, 45, 0.3)')
    crater.addColorStop(1, 'rgba(77, 54, 46, 0)')
    context.fillStyle = crater
    context.beginPath()
    context.ellipse(x, y, radius, radius * (0.72 + random() * 0.45), random() * Math.PI, 0, Math.PI * 2)
    context.fill()
  }

  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  texture.wrapS = THREE.RepeatWrapping
  texture.anisotropy = 4
  return texture
}

function SurfaceStars() {
  const positions = useMemo(() => {
    const values = new Float32Array(420 * 3)
    let seed = 271
    for (let index = 0; index < values.length; index += 1) {
      seed = (seed * 1664525 + 1013904223) >>> 0
      values[index] = (seed / 4294967296 - 0.5) * 10
    }
    return values
  }, [])

  return (
    <points>
      <bufferGeometry>
        <bufferAttribute attach="attributes-position" args={[positions, 3]} />
      </bufferGeometry>
      <pointsMaterial color="#f0d7bc" size={0.018} transparent opacity={0.7} sizeAttenuation depthWrite={false} />
    </points>
  )
}

function OrbitalSatellite() {
  const satellite = useRef<THREE.Mesh>(null)

  useFrame(({ clock }) => {
    const mesh = satellite.current
    if (!mesh) return
    const angle = clock.elapsedTime * 0.42
    mesh.position.set(Math.cos(angle) * 1.56, Math.sin(angle * 2) * 0.16, Math.sin(angle) * 0.66)
    mesh.rotation.x = angle
    mesh.rotation.y = angle * 0.7
  })

  return (
    <mesh ref={satellite}>
      <icosahedronGeometry args={[0.105, 1]} />
      <meshStandardMaterial color="#efd2ae" emissive="#a7613d" emissiveIntensity={0.45} roughness={0.32} metalness={0.5} />
    </mesh>
  )
}

function VesperPlanet() {
  const texture = useMemo(() => createLunarTexture(), [])
  const rig = useRef<THREE.Group>(null)
  const planet = useRef<THREE.Group>(null)

  useEffect(() => () => texture.dispose(), [texture])

  useFrame((state, delta) => {
    const elapsed = state.clock.elapsedTime
    const scroll = Math.min(window.scrollY / Math.max(window.innerHeight, 1), 1)
    if (rig.current) {
      const targetX = -state.pointer.y * 0.18 + scroll * 0.08
      const targetY = state.pointer.x * 0.28 + scroll * 0.32
      const easing = Math.min(delta * 2, 1)
      rig.current.rotation.x += (targetX - rig.current.rotation.x) * easing
      rig.current.rotation.y += (targetY - rig.current.rotation.y) * easing
      rig.current.position.y = Math.sin(elapsed * 0.65) * 0.035 - scroll * 0.16
    }
    if (planet.current) planet.current.rotation.y += delta * 0.075
  })

  return (
    <>
      <group ref={rig}>
        <group ref={planet}>
          <mesh>
            <sphereGeometry args={[1.06, 72, 72]} />
            <meshStandardMaterial map={texture} bumpMap={texture} bumpScale={0.055} roughness={0.92} metalness={0.04} />
          </mesh>
          <mesh scale={1.045}>
            <sphereGeometry args={[1.06, 48, 48]} />
            <meshBasicMaterial color="#efb27f" transparent opacity={0.14} side={THREE.BackSide} depthWrite={false} />
          </mesh>
        </group>

        <group rotation={[1.08, -0.3, -0.18]}>
          <mesh>
            <torusGeometry args={[1.52, 0.012, 8, 180]} />
            <meshStandardMaterial color="#e1af83" emissive="#945d43" emissiveIntensity={0.38} metalness={0.82} roughness={0.28} />
          </mesh>
          <mesh rotation={[0.04, 0.02, 0.09]}>
            <torusGeometry args={[1.72, 0.006, 6, 180]} />
            <meshBasicMaterial color="#a8c1bd" transparent opacity={0.6} />
          </mesh>
          <OrbitalSatellite />
        </group>
        <mesh position={[-0.86, 0.82, 0.68]} scale={0.045}>
          <icosahedronGeometry args={[1, 1]} />
          <meshBasicMaterial color="#f6d4ad" />
        </mesh>
        <mesh position={[0.98, -0.64, -0.15]} scale={0.026}>
          <icosahedronGeometry args={[1, 1]} />
          <meshBasicMaterial color="#c0d2c8" />
        </mesh>
      </group>
      <SurfaceStars />
    </>
  )
}

class SceneErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: Error, _info: ErrorInfo) {
    console.error('Vesper 3D scene could not be rendered; using the static logo fallback.', error)
  }

  render() {
    return this.state.failed ? null : this.props.children
  }
}

export default function VesperHeroScene() {
  const container = useRef<HTMLDivElement>(null)
  const [active, setActive] = useState(true)
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  const [smallScreen, setSmallScreen] = useState(() => window.matchMedia('(max-width: 700px)').matches)

  useEffect(() => {
    const motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
    const screenQuery = window.matchMedia('(max-width: 700px)')
    const syncPreferences = () => {
      setReducedMotion(motionQuery.matches)
      setSmallScreen(screenQuery.matches)
    }
    motionQuery.addEventListener('change', syncPreferences)
    screenQuery.addEventListener('change', syncPreferences)

    const element = container.current
    const observer = element && 'IntersectionObserver' in window
      ? new IntersectionObserver(([entry]) => setActive(entry.isIntersecting), { threshold: 0.05 })
      : null
    if (element && observer) observer.observe(element)

    return () => {
      motionQuery.removeEventListener('change', syncPreferences)
      screenQuery.removeEventListener('change', syncPreferences)
      observer?.disconnect()
    }
  }, [])

  return (
    <div className="landing-scene-canvas" ref={container} aria-hidden="true">
      <SceneErrorBoundary>
        <Canvas
          camera={{ position: [0, 0, 4.65], fov: 36, near: 0.1, far: 40 }}
          dpr={smallScreen ? 1 : [1, 1.5]}
          frameloop={active && !reducedMotion ? 'always' : 'demand'}
          gl={{ alpha: true, antialias: !smallScreen, powerPreference: 'low-power' }}
          onCreated={({ gl }) => {
            gl.setClearColor(0x000000, 0)
            gl.outputColorSpace = THREE.SRGBColorSpace
            gl.toneMapping = THREE.ACESFilmicToneMapping
            gl.toneMappingExposure = 1.12
          }}
        >
          <ambientLight intensity={0.72} />
          <directionalLight position={[-3, 3, 4]} intensity={2.25} color="#ffe1c1" />
          <pointLight position={[3, -1.5, 1]} intensity={1.1} color="#b87961" />
          <pointLight position={[-2, 1, -3]} intensity={1.5} color="#849a9b" />
          <VesperPlanet />
        </Canvas>
      </SceneErrorBoundary>
    </div>
  )
}
