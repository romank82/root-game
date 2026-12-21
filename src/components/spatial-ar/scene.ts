import * as THREE from 'three'
import { FontLoader } from 'three/addons/loaders/FontLoader.js'
import { TextGeometry } from 'three/addons/geometries/TextGeometry.js'
import rootFont from '../../../public/models/root-font.json'

export function createSpatialScene(objectType: string | null, color: string) {
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera()
  scene.add(new THREE.HemisphereLight(0xffffff, 0x715a50, 2.5))
  const key = new THREE.DirectionalLight(0xffffff, 3)
  key.position.set(1, 3, 2)
  scene.add(key)

  const object = new THREE.Group()
  object.matrixAutoUpdate = false
  object.visible = false
  scene.add(object)
  const tint = new THREE.Color(color)
  if (objectType === 'root_logo') {
    const gold = new THREE.MeshStandardMaterial({ color: 0xffc937, metalness: 0.35, roughness: 0.32 })
    const shape = new THREE.Shape().absarc(0, 0, 1.5, 0, Math.PI * 2, false)
    shape.holes.push(new THREE.Path().absarc(0, 0, 1.3, 0, Math.PI * 2, true))
    const emblem = new THREE.Group()
    const ring = new THREE.Mesh(new THREE.ExtrudeGeometry(shape, { depth: 0.2, bevelEnabled: false, curveSegments: 32 }), gold)
    ring.position.z = -0.1
    const text = new THREE.Mesh(new TextGeometry('ROOT', {
      font: new FontLoader().parse({ ...rootFont, familyName: 'ROOT', original_font_information: {} }), size: 0.5, depth: 0.15, curveSegments: 8,
    }).center(), gold)
    emblem.add(ring, text)
    emblem.scale.setScalar(0.2)
    emblem.position.y = 0.305
    object.add(emblem)
  } else if (objectType === 'quantum_shield') {
    const frame = new THREE.Mesh(new THREE.TorusGeometry(0.27, 0.012, 8, 6), new THREE.MeshBasicMaterial({ color: tint }))
    const core = new THREE.Mesh(new THREE.OctahedronGeometry(0.17), new THREE.MeshStandardMaterial({ color: tint, emissive: tint, emissiveIntensity: 0.25, transparent: true, opacity: 0.85 }))
    const inner = new THREE.Mesh(new THREE.TorusGeometry(0.235, 0.006, 8, 6), new THREE.MeshBasicMaterial({ color: tint }))
    frame.position.y = core.position.y = inner.position.y = 0.29
    object.add(frame, inner, core)
  } else {
    const cube = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.42, 0.42), new THREE.MeshStandardMaterial({ color: tint, transparent: true, opacity: 0.72 }))
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(cube.geometry), new THREE.LineBasicMaterial({ color: tint }))
    cube.add(edges)
    cube.position.y = 0.211
    object.add(cube)
  }

  // Keep a small, visible ground target for models with a hole (ROOT / shield).
  const target = new THREE.Mesh(new THREE.CircleGeometry(0.13, 24).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ color: tint, side: THREE.DoubleSide, transparent: true, opacity: 0.62 }))
  target.position.y = 0.007
  object.add(target)
  const reticle = new THREE.Mesh(new THREE.RingGeometry(0.075, 0.095, 32).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ color: 0x50ff94, side: THREE.DoubleSide }))
  reticle.matrixAutoUpdate = false
  reticle.visible = false
  scene.add(reticle)

  const raycast = new THREE.Raycaster()
  raycast.far = 3
  const origin = new THREE.Vector3()
  const direction = new THREE.Vector3()
  const rotation = new THREE.Quaternion()
  const scale = new THREE.Vector3()
  const rayMatrix = new THREE.Matrix4()
  return {
    scene, camera, object, reticle,
    intersects(matrix: Float32Array) {
      scene.updateMatrixWorld(true)
      rayMatrix.fromArray(matrix).decompose(origin, rotation, scale)
      direction.set(0, 0, -1).applyQuaternion(rotation).normalize()
      raycast.set(origin, direction)
      return raycast.intersectObject(object, true).some(({ object: hit }) => hit instanceof THREE.Mesh)
    },
    dispose() {
      const geometries = new Set<THREE.BufferGeometry>()
      const materials = new Set<THREE.Material>()
      scene.traverse(node => {
        if (node instanceof THREE.Mesh || node instanceof THREE.LineSegments) {
          geometries.add(node.geometry)
          for (const material of Array.isArray(node.material) ? node.material : [node.material]) materials.add(material)
        }
      })
      geometries.forEach(geometry => geometry.dispose())
      materials.forEach(material => material.dispose())
      scene.clear()
    },
  }
}
