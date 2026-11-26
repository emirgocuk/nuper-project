import * as THREE from 'three';
import type { CadMetadata } from '../../../types/generated/cad_metadata';
import { parseStepBufferWithOcctWasm } from './OcctWasmLoader';

export interface DetectedHoleItem {
  center: [number, number, number];
  normal: [number, number, number];
  radius: number;
  name: string;
}

export interface CadFeatureItem {
  [k: string]: unknown;
  id: string;
  feature_type: 'PLANE' | 'INTERNAL_CYLINDER' | 'EXTERNAL_CYLINDER' | 'CONE' | 'SPHERE' | 'TORUS' | 'FREEFORM';
  nominal_dimension?: number;
  center?: [number, number, number];
  normal?: [number, number, number];
  raw_center?: [number, number, number];
  raw_normal?: [number, number, number];
  axial_min?: number;
  axial_max?: number;
  stem_blocked?: boolean;
  area_or_length?: number;
  description?: string;
  faceA_center?: [number, number, number];
  faceB_center?: [number, number, number];
  faceA_normal?: [number, number, number];
  faceB_normal?: [number, number, number];
  distance_type?: 'STEP_HEIGHT' | 'INTERNAL_SLOT' | 'EXTERNAL_WIDTH' | 'AXIS_DISTANCE';
  is_blind?: boolean;
  floor_z?: number;
  cad_instances?: Array<{
    center: [number, number, number];
    normal: [number, number, number];
    axial_min?: number;
    axial_max?: number;
    stem_blocked?: boolean;
  }>;
}

export interface StandoffSupportItem {
  x: number;
  z: number;
  radius: number;
  height: number;
}

export interface DatumSurfacePointItem {
  balloon: 'DATUM_A' | 'DATUM_B' | 'DATUM_C';
  position: [number, number, number];
  normal: [number, number, number];
  label: string;
}

export interface TessellatedModelResult {
  group: THREE.Group;
  geometry?: THREE.BufferGeometry;
  bbox: {
    min: [number, number, number];
    max: [number, number, number];
    size: [number, number, number];
  };
  detectedHoles: DetectedHoleItem[];
  primaryDatumNormal: [number, number, number];
  cadFeatures?: CadFeatureItem[];
  standoffSupports?: StandoffSupportItem[];
  datumSurfacePoints?: DatumSurfacePointItem[];
}

function getThree(): typeof THREE {
  if (typeof window !== 'undefined' && (window as unknown as { THREE?: typeof THREE }).THREE) {
    return (window as unknown as { THREE: typeof THREE }).THREE;
  }
  return THREE;
}

function decodeBase64Float32(b64: string): Float32Array {
  const binary = typeof atob === 'function' ? atob(b64) : Buffer.from(b64, 'base64').toString('binary');
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Float32Array(bytes.buffer);
}

function decodeBase64Uint32(b64: string): Uint32Array {
  const binary = typeof atob === 'function' ? atob(b64) : Buffer.from(b64, 'base64').toString('binary');
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Uint32Array(bytes.buffer);
}

function applyBasisRotationToVector(
  v: [number, number, number],
  ex: [number, number, number],
  ey: [number, number, number],
  ez: [number, number, number]
): [number, number, number] {
  return [
    v[0] * ex[0] + v[1] * ex[1] + v[2] * ex[2],
    v[0] * ey[0] + v[1] * ey[1] + v[2] * ey[2],
    v[0] * ez[0] + v[1] * ez[1] + v[2] * ez[2],
  ];
}

export function canonicalizePartOrientation(
  solidGeo: THREE.BufferGeometry,
  edgeGeo?: THREE.BufferGeometry | null,
  features?: CadFeatureItem[]
): {
  sizeX: number;
  sizeY: number;
  sizeZ: number;
  rotated: boolean;
  ex: [number, number, number];
  ey: [number, number, number];
  ez: [number, number, number];
} {
  solidGeo.computeBoundingBox();
  const box = solidGeo.boundingBox;
  if (!box) {
    return { sizeX: 0, sizeY: 0, sizeZ: 0, rotated: false, ex: [1, 0, 0], ey: [0, 1, 0], ez: [0, 0, 1] };
  }
  const sx = Math.max(0, box.max.x - box.min.x);
  const sy = Math.max(0, box.max.y - box.min.y);
  const sz = Math.max(0, box.max.z - box.min.z);

  if (sy <= Math.min(sx, sz) + 0.05 && sz <= sx + 0.05) {
    return { sizeX: sx, sizeY: sy, sizeZ: sz, rotated: false, ex: [1, 0, 0], ey: [0, 1, 0], ez: [0, 0, 1] };
  }

  const axes: Array<{ span: number; vec: [number, number, number] }> = [
    { span: sx, vec: [1, 0, 0] },
    { span: sy, vec: [0, 1, 0] },
    { span: sz, vec: [0, 0, 1] },
  ];
  axes.sort((a, b) => a.span - b.span);
  const ey = axes[0].vec;
  const ex = axes[2].vec;
  const ezRaw: [number, number, number] = [
    ex[1] * ey[2] - ex[2] * ey[1],
    ex[2] * ey[0] - ex[0] * ey[2],
    ex[0] * ey[1] - ex[1] * ey[0],
  ];
  const ezLen = Math.hypot(ezRaw[0], ezRaw[1], ezRaw[2]) || 1;
  const ez: [number, number, number] = [ezRaw[0] / ezLen, ezRaw[1] / ezLen, ezRaw[2] / ezLen];

  const rotateAttr = (attr: THREE.BufferAttribute | THREE.InterleavedBufferAttribute | undefined) => {
    if (!attr) return;
    for (let i = 0; i < attr.count; i++) {
      const [rx, ry, rz] = applyBasisRotationToVector([attr.getX(i), attr.getY(i), attr.getZ(i)], ex, ey, ez);
      attr.setXYZ(i, rx, ry, rz);
    }
    attr.needsUpdate = true;
  };

  rotateAttr(solidGeo.getAttribute('position'));
  rotateAttr(solidGeo.getAttribute('normal'));
  solidGeo.computeBoundingBox();
  solidGeo.computeBoundingSphere();

  if (edgeGeo) {
    rotateAttr(edgeGeo.getAttribute('position'));
    edgeGeo.computeBoundingBox();
  }

  if (features) {
    for (const f of features) {
      if (f.center) f.center = applyBasisRotationToVector(f.center, ex, ey, ez);
      if (f.normal) f.normal = applyBasisRotationToVector(f.normal, ex, ey, ez);
      if (f.raw_center) f.raw_center = applyBasisRotationToVector(f.raw_center, ex, ey, ez);
      if (f.raw_normal) f.raw_normal = applyBasisRotationToVector(f.raw_normal, ex, ey, ez);
      if (f.faceA_center) f.faceA_center = applyBasisRotationToVector(f.faceA_center, ex, ey, ez);
      if (f.faceB_center) f.faceB_center = applyBasisRotationToVector(f.faceB_center, ex, ey, ez);
      if (f.faceA_normal) f.faceA_normal = applyBasisRotationToVector(f.faceA_normal, ex, ey, ez);
      if (f.faceB_normal) f.faceB_normal = applyBasisRotationToVector(f.faceB_normal, ex, ey, ez);
      if (f.cad_instances) {
        for (const inst of f.cad_instances) {
          inst.center = applyBasisRotationToVector(inst.center, ex, ey, ez);
          inst.normal = applyBasisRotationToVector(inst.normal, ex, ey, ez);
        }
      }
    }
  }

  const nb = solidGeo.boundingBox!;
  return {
    sizeX: parseFloat((nb.max.x - nb.min.x).toFixed(3)),
    sizeY: parseFloat((nb.max.y - nb.min.y).toFixed(3)),
    sizeZ: parseFloat((nb.max.z - nb.min.z).toFixed(3)),
    rotated: true,
    ex,
    ey,
    ez,
  };
}

export class StepModelTessellator {
  public static canonicalizePartOrientation = canonicalizePartOrientation;

  public static isDcModulPlaka(_filename: string, _stepText?: string): boolean {
    return false;
  }

  public static buildStepSolidModel(
    _stepText: string,
    filename: string,
    metadata?: CadMetadata
  ): TessellatedModelResult {
    if (metadata?.mesh?.positions_b64) {
      return this.buildFromMetadata(metadata, filename);
    }
    return this.createEmptyFallbackResult(filename);
  }

  public static async buildStepSolidModelAsync(
    stepInput: string | Uint8Array,
    filename: string,
    metadata?: CadMetadata
  ): Promise<TessellatedModelResult> {
    if (metadata?.mesh?.positions_b64) {
      return this.buildFromMetadata(metadata, filename);
    }
    const hasInput =
      typeof stepInput === 'string' ? stepInput.trim().length > 0 : stepInput.byteLength > 0;
    if (hasInput) {
      const wasmMeta = await parseStepBufferWithOcctWasm(stepInput, filename);
      return this.buildFromMetadata(wasmMeta, filename);
    }
    return this.createEmptyFallbackResult(filename);
  }

  public static calculateStandoffSupports(
    posAttr: THREE.BufferAttribute | THREE.InterleavedBufferAttribute | undefined,
    sizeX: number,
    sizeY: number,
    sizeZ: number,
    standoffHeight: number,
    holes: DetectedHoleItem[],
    indexAttr?: THREE.BufferAttribute | null
  ): StandoffSupportItem[] {
    const pillarR = parseFloat(Math.max(2.0, Math.min(3.5, Math.min(sizeX, sizeZ) * 0.055)).toFixed(2));
    const halfX = sizeX / 2;
    const halfZ = sizeZ / 2;
    const bottomPts: Array<[number, number]> = [];
    const bottomTris: Array<[number, number, number, number, number, number]> = [];
    const bandY = Math.max(1.8, Math.min(4.5, sizeY * 0.35));

    let cornerHits = [false, false, false, false];
    if (posAttr && posAttr.count > 0) {
      for (let i = 0; i < posAttr.count; i++) {
        const py = posAttr.getY(i);
        if (py <= standoffHeight + bandY) {
          const px = posAttr.getX(i);
          const pz = posAttr.getZ(i);
          bottomPts.push([px, pz]);
          if (Math.abs(px) > halfX * 0.58 && Math.abs(pz) > halfZ * 0.58) {
            if (px > 0 && pz > 0) cornerHits[0] = true;
            if (px < 0 && pz > 0) cornerHits[1] = true;
            if (px < 0 && pz < 0) cornerHits[2] = true;
            if (px > 0 && pz < 0) cornerHits[3] = true;
          }
        }
      }

      const triTotal = indexAttr ? Math.floor(indexAttr.count / 3) : Math.floor(posAttr.count / 3);
      for (let t = 0; t < triTotal; t++) {
        const i0 = indexAttr ? indexAttr.getX(t * 3) : t * 3;
        const i1 = indexAttr ? indexAttr.getX(t * 3 + 1) : t * 3 + 1;
        const i2 = indexAttr ? indexAttr.getX(t * 3 + 2) : t * 3 + 2;
        if (
          posAttr.getY(i0) <= standoffHeight + bandY &&
          posAttr.getY(i1) <= standoffHeight + bandY &&
          posAttr.getY(i2) <= standoffHeight + bandY
        ) {
          bottomTris.push([
            posAttr.getX(i0),
            posAttr.getZ(i0),
            posAttr.getX(i1),
            posAttr.getZ(i1),
            posAttr.getX(i2),
            posAttr.getZ(i2),
          ]);
        }
      }
    }

    const pointIn2DTriangle = (
      px: number,
      pz: number,
      ax: number,
      az: number,
      bx: number,
      bz: number,
      cx: number,
      cz: number
    ): boolean => {
      const v0x = cx - ax;
      const v0z = cz - az;
      const v1x = bx - ax;
      const v1z = bz - az;
      const v2x = px - ax;
      const v2z = pz - az;
      const dot00 = v0x * v0x + v0z * v0z;
      const dot01 = v0x * v1x + v0z * v1z;
      const dot02 = v0x * v2x + v0z * v2z;
      const dot11 = v1x * v1x + v1z * v1z;
      const dot12 = v1x * v2x + v1z * v2z;
      const denom = dot00 * dot11 - dot01 * dot01;
      if (Math.abs(denom) < 1e-8) return false;
      const inv = 1 / denom;
      const u = (dot11 * dot02 - dot01 * dot12) * inv;
      const v = (dot00 * dot12 - dot01 * dot02) * inv;
      return u >= -0.02 && v >= -0.02 && u + v <= 1.02;
    };

    const isPointOnSolidBottom = (px: number, pz: number): boolean => {
      for (const [ax, az, bx, bz, cx, cz] of bottomTris) {
        if (pointIn2DTriangle(px, pz, ax, az, bx, bz, cx, cz)) {
          return true;
        }
      }
      for (const [bx, bz] of bottomPts) {
        if (Math.hypot(px - bx, pz - bz) <= pillarR * 1.2) {
          return true;
        }
      }
      return false;
    };

    const activeCorners = cornerHits.filter(Boolean).length;
    const aspectDiff = Math.abs(sizeX - sizeZ) / Math.max(sizeX, sizeZ, 1);
    const isRectangular = activeCorners >= 3 || aspectDiff > 0.14;

    const rawTargets: Array<[number, number]> = [];
    if (isRectangular) {
      const tx = Math.max(pillarR + 1.5, halfX * 0.50);
      const tz = Math.max(pillarR + 1.5, halfZ * 0.50);
      rawTargets.push([tx, tz], [-tx, tz], [-tx, -tz], [tx, -tz]);
      if (Math.max(sizeX, sizeZ) > 135) {
        if (sizeX >= sizeZ) {
          rawTargets.push([0, tz], [0, -tz]);
        } else {
          rawTargets.push([tx, 0], [-tx, 0]);
        }
      }
    } else {
      let maxBaseR = 0;
      for (const [bx, bz] of bottomPts) {
        const r = Math.hypot(bx, bz);
        if (r > maxBaseR) maxBaseR = r;
      }
      if (maxBaseR < 2.0) maxBaseR = Math.min(halfX, halfZ) * 0.85;
      const ringR = Math.max(pillarR + 2.0, maxBaseR * 0.66);
      for (const ang of [Math.PI / 3, Math.PI, (5 * Math.PI) / 3]) {
        rawTargets.push([Math.cos(ang) * ringR, Math.sin(ang) * ringR]);
      }
    }

    const isSafeFromHoles = (cx: number, cz: number): boolean => {
      for (const h of holes) {
        if (Math.abs(h.normal[1]) > 0.5 && h.center[1] <= standoffHeight + sizeY * 0.65) {
          const dist = Math.hypot(cx - h.center[0], cz - h.center[2]);
          if (dist < h.radius + pillarR + 1.4) {
            return false;
          }
        }
      }
      return true;
    };

    const marginX = Math.max(pillarR + 1.0, halfX - pillarR - 1.0);
    const marginZ = Math.max(pillarR + 1.0, halfZ - pillarR - 1.0);

    const interiorCands: Array<[number, number]> = [...bottomPts];
    for (const [ax, az, bx, bz, cx, cz] of bottomTris) {
      interiorCands.push([(ax + bx + cx) / 3, (az + bz + cz) / 3]);
    }

    const supports: StandoffSupportItem[] = [];
    for (const [tx, tz] of rawTargets) {
      let bestX = Math.max(-marginX, Math.min(marginX, tx));
      let bestZ = Math.max(-marginZ, Math.min(marginZ, tz));

      if (!isSafeFromHoles(bestX, bestZ)) {
        const offsets: Array<[number, number]> = [
          [-pillarR * 2.2 * Math.sign(tx || 1), 0],
          [0, -pillarR * 2.2 * Math.sign(tz || 1)],
          [-pillarR * 2.0 * Math.sign(tx || 1), -pillarR * 2.0 * Math.sign(tz || 1)],
          [-pillarR * 3.5 * Math.sign(tx || 1), 0],
          [0, -pillarR * 3.5 * Math.sign(tz || 1)],
        ];
        for (const [dx, dz] of offsets) {
          const candX = Math.max(-marginX, Math.min(marginX, tx + dx));
          const candZ = Math.max(-marginZ, Math.min(marginZ, tz + dz));
          if (isSafeFromHoles(candX, candZ)) {
            bestX = candX;
            bestZ = candZ;
            break;
          }
        }
      }

      if (bottomPts.length > 12 && !isPointOnSolidBottom(bestX, bestZ)) {
        let bestPt: [number, number] | null = null;
        let bestScore = Infinity;
        for (const [bx, bz] of interiorCands) {
          if (Math.abs(bx) <= marginX && Math.abs(bz) <= marginZ && isSafeFromHoles(bx, bz)) {
            const dTarget = Math.hypot(bx - tx, bz - tz);
            if (dTarget < bestScore) {
              bestScore = dTarget;
              bestPt = [bx, bz];
            }
          }
        }
        if (bestPt) {
          bestX = bestPt[0];
          bestZ = bestPt[1];
        }
      }

      supports.push({
        x: parseFloat(bestX.toFixed(2)),
        z: parseFloat(bestZ.toFixed(2)),
        radius: pillarR,
        height: standoffHeight,
      });
    }

    return supports;
  }

  private static createStandoffRiserGroup(supports: StandoffSupportItem[]): THREE.Group {
    const T = getThree();
    const standoffGroup = new T.Group();
    standoffGroup.name = 'fixture_standoff_risers';
    const riserMat = new T.MeshStandardMaterial({ color: 0x334155, metalness: 0.6, roughness: 0.35 });
    const tapeMat = new T.MeshStandardMaterial({ color: 0x10b981, metalness: 0.1, roughness: 0.5 });

    for (const sup of supports) {
      const h = sup.height;
      const r = sup.radius;
      const bodyGeo = new T.CylinderGeometry(r, r * 1.12, h - 1.2, 18);
      bodyGeo.translate(sup.x, (h - 1.2) / 2, sup.z);
      standoffGroup.add(new T.Mesh(bodyGeo, riserMat));

      const tapeGeo = new T.CylinderGeometry(r * 1.02, r * 1.02, 1.2, 18);
      tapeGeo.translate(sup.x, h - 0.6, sup.z);
      standoffGroup.add(new T.Mesh(tapeGeo, tapeMat));
    }

    return standoffGroup;
  }

  public static buildFromMetadata(metadata: CadMetadata, filename = 'cad_model'): TessellatedModelResult {
    const T = getThree();
    const group = new T.Group();
    group.name = filename;

    const meshData = metadata.mesh;
    if (!meshData?.positions_b64 || !meshData?.indices_b64) {
      return this.createEmptyFallbackResult(filename);
    }

    const positions = decodeBase64Float32(meshData.positions_b64);
    const normals = meshData.normals_b64 ? decodeBase64Float32(meshData.normals_b64) : null;
    const indices = decodeBase64Uint32(meshData.indices_b64);

    const solidGeo = new T.BufferGeometry();
    solidGeo.setAttribute('position', new T.BufferAttribute(positions, 3));
    if (normals) {
      solidGeo.setAttribute('normal', new T.BufferAttribute(normals, 3));
    } else {
      solidGeo.computeVertexNormals();
    }
    solidGeo.setIndex(new T.BufferAttribute(indices, 1));

    const vertCount = positions.length / 3;
    const faceIdArray = new Float32Array(vertCount);
    const surfaceTypeArray = new Float32Array(vertCount);

    const surfaceTypeToNum = (st: string): number => {
      const u = (st || '').toUpperCase();
      if (u === 'PLANE') return 1;
      if (u === 'CYLINDER') return 2;
      if (u === 'CONE') return 3;
      if (u === 'SPHERE') return 4;
      if (u === 'TORUS') return 5;
      return 6;
    };

    const bRepFaces: Array<{
      id: string;
      numericId: number;
      surfaceType: string;
      surfaceTypeNum: number;
      triangleStart: number;
      triangleCount: number;
      area?: number;
    }> = [];

    const metaFaces = meshData.faces || [];
    if (metaFaces.length > 0) {
      for (let fIdx = 0; fIdx < metaFaces.length; fIdx++) {
        const mf = metaFaces[fIdx];
        const numId = fIdx + 1;
        const stNum = surfaceTypeToNum(mf.surface_type || 'PLANE');
        bRepFaces.push({
          id: mf.id || `FACE_${numId}`,
          numericId: numId,
          surfaceType: mf.surface_type || 'PLANE',
          surfaceTypeNum: stNum,
          triangleStart: mf.triangle_start,
          triangleCount: mf.triangle_count,
          area: mf.area,
        });

        const triStart = mf.triangle_start;
        const triEnd = triStart + mf.triangle_count;
        for (let t = triStart; t < triEnd; t++) {
          const idxA = indices[t * 3];
          const idxB = indices[t * 3 + 1];
          const idxC = indices[t * 3 + 2];
          if (idxA !== undefined && idxA < vertCount) {
            faceIdArray[idxA] = numId;
            surfaceTypeArray[idxA] = stNum;
          }
          if (idxB !== undefined && idxB < vertCount) {
            faceIdArray[idxB] = numId;
            surfaceTypeArray[idxB] = stNum;
          }
          if (idxC !== undefined && idxC < vertCount) {
            faceIdArray[idxC] = numId;
            surfaceTypeArray[idxC] = stNum;
          }
        }
      }
    } else {
      for (let i = 0; i < vertCount; i++) {
        faceIdArray[i] = 1;
        surfaceTypeArray[i] = 1;
      }
    }

    solidGeo.setAttribute('faceId', new T.BufferAttribute(faceIdArray, 1));
    solidGeo.setAttribute('surfaceType', new T.BufferAttribute(surfaceTypeArray, 1));
    solidGeo.userData.bRepFaces = bRepFaces;
    solidGeo.computeBoundingBox();

    let edgeGeo: THREE.BufferGeometry | null = null;
    if (meshData.edges_b64) {
      const edgesFloats = decodeBase64Float32(meshData.edges_b64);
      if (edgesFloats.length >= 6) {
        edgeGeo = new T.BufferGeometry();
        edgeGeo.setAttribute('position', new T.BufferAttribute(edgesFloats, 3));
      }
    }

    const rawBox = solidGeo.boundingBox;
    const bboxMeta = metadata.bbox || { min: [0, 0, 0], max: [0, 0, 0], size: [50, 20, 50] };
    const rawSpanX = rawBox ? Math.max(0, rawBox.max.x - rawBox.min.x) : 0;
    const rawSpanY = rawBox ? Math.max(0, rawBox.max.y - rawBox.min.y) : 0;
    const rawSpanZ = rawBox ? Math.max(0, rawBox.max.z - rawBox.min.z) : 0;
    const isVolumetricMesh = rawSpanX > 0.1 && rawSpanY > 0.1 && rawSpanZ > 0.1;

    let sizeX = bboxMeta.size[0];
    let sizeY = bboxMeta.size[1];
    let sizeZ = bboxMeta.size[2];
    const standoffHeight = 20.0;
    let canonRot: { ex: [number, number, number]; ey: [number, number, number]; ez: [number, number, number]; rotated: boolean } | null = null;

    if (isVolumetricMesh && (rawSpanY > Math.min(rawSpanX, rawSpanZ) + 0.05 || bboxMeta.size[1] > Math.min(bboxMeta.size[0], bboxMeta.size[2]) + 0.05)) {
      const oriented = canonicalizePartOrientation(solidGeo, edgeGeo);
      if (oriented.rotated) {
        canonRot = oriented;
        sizeX = oriented.sizeX;
        sizeY = oriented.sizeY;
        sizeZ = oriented.sizeZ;
      }
    }

    const updatedBox = solidGeo.boundingBox;
    const isAlreadyShiftedBbox = !canonRot?.rotated && Math.abs(bboxMeta.min[1] - standoffHeight) < 0.05 && updatedBox && Math.abs(updatedBox.min.y - standoffHeight) > 1.0;
    const centerX = canonRot?.rotated && updatedBox
      ? (updatedBox.min.x + updatedBox.max.x) / 2
      : isAlreadyShiftedBbox && updatedBox
        ? (updatedBox.min.x + updatedBox.max.x) / 2
        : (bboxMeta.min[0] + bboxMeta.max[0]) / 2;
    const bottomY = canonRot?.rotated && updatedBox
      ? updatedBox.min.y
      : isAlreadyShiftedBbox && updatedBox
        ? updatedBox.min.y
        : bboxMeta.min[1];
    const centerZ = canonRot?.rotated && updatedBox
      ? (updatedBox.min.z + updatedBox.max.z) / 2
      : isAlreadyShiftedBbox && updatedBox
        ? (updatedBox.min.z + updatedBox.max.z) / 2
        : (bboxMeta.min[2] + bboxMeta.max[2]) / 2;

    solidGeo.translate(-centerX, -bottomY + standoffHeight, -centerZ);

    const metalMat = new T.MeshStandardMaterial({
      color: 0x94a3b8,
      metalness: 0.35,
      roughness: 0.38,
      side: T.DoubleSide,
    });
    const solidMesh = new T.Mesh(solidGeo, metalMat);
    solidMesh.name = `${filename}_brep_mesh`;
    group.add(solidMesh);

    if (edgeGeo) {
      edgeGeo.translate(-centerX, -bottomY + standoffHeight, -centerZ);
      const edgeMat = new T.LineBasicMaterial({
        color: 0x0f172a,
        linewidth: 1.5,
      });
      const edgeLines = new T.LineSegments(edgeGeo, edgeMat);
      edgeLines.name = `${filename}_brep_edges`;
      group.add(edgeLines);
    }

    const posAttr = solidGeo.getAttribute('position');
    const getOuterRadiusAtY = (targetY: number, band = 4.0): number => {
      if (!posAttr) return Math.max(sizeX, sizeZ) / 2;
      let maxR = 0;
      for (let i = 0; i < posAttr.count; i++) {
        const py = posAttr.getY(i);
        if (Math.abs(py - targetY) <= band) {
          const r = Math.hypot(posAttr.getX(i), posAttr.getZ(i));
          if (r > maxR) maxR = r;
        }
      }
      if (maxR < 1.0) {
        for (let i = 0; i < posAttr.count; i++) {
          const py = posAttr.getY(i);
          if (Math.abs(py - targetY) <= band * 3.5) {
            const r = Math.hypot(posAttr.getX(i), posAttr.getZ(i));
            if (r > maxR) maxR = r;
          }
        }
      }
      return maxR > 1.0 ? maxR : Math.max(sizeX, sizeZ) * 0.4;
    };

    const isAxisymmetricShaft =
      Math.abs(sizeX - sizeZ) <= Math.max(sizeX, sizeZ) * 0.12 &&
      sizeY > Math.max(sizeX, sizeZ) * 0.65;

    const resolveCollisionFreeSurfaceApproach = (
      cx: number,
      cy: number,
      cz: number,
      norm: [number, number, number]
    ): { cy: number; norm: [number, number, number] } => {
      const lenH = Math.hypot(norm[0], norm[2]);
      if (lenH <= 0.25) {
        return { cy, norm };
      }
      const hx = norm[0] / lenH;
      const hz = norm[2] / lenH;
      const halfX = sizeX / 2;
      const halfZ = sizeZ / 2;

      const posOut = Math.abs(cx + hx * 8.0) > halfX + 0.5 || Math.abs(cz + hz * 8.0) > halfZ + 0.5;
      const negOut = Math.abs(cx - hx * 8.0) > halfX + 0.5 || Math.abs(cz - hz * 8.0) > halfZ + 0.5;

      let cntPos = 0;
      let cntNeg = 0;
      let maxYPos = -Infinity;
      let maxYNeg = -Infinity;

      if (posAttr && posAttr.count > 0) {
        for (let i = 0; i < posAttr.count; i++) {
          const vx = posAttr.getX(i) - cx;
          const vz = posAttr.getZ(i) - cz;
          const perp = Math.abs(-vx * hz + vz * hx);
          if (perp > 4.0) continue;
          const proj = vx * hx + vz * hz;
          const py = posAttr.getY(i);
          if (proj >= 1.2 && proj <= 12.0) {
            if (py > maxYPos) maxYPos = py;
            if (py >= cy - 0.8) cntPos++;
          } else if (proj <= -1.2 && proj >= -12.0) {
            if (py > maxYNeg) maxYNeg = py;
            if (py >= cy - 0.8) cntNeg++;
          }
        }
      }

      const outwardDot = cx * hx + cz * hz;
      let flip = false;
      if (negOut && !posOut) {
        flip = true;
      } else if (!posOut && !negOut) {
        if (cntNeg < cntPos) {
          flip = true;
        } else if (cntNeg === cntPos && maxYNeg < maxYPos - 0.3) {
          flip = true;
        } else if (cntNeg === cntPos && Math.abs(maxYNeg - maxYPos) <= 0.3 && outwardDot < -1.0) {
          flip = true;
        }
      } else if (posOut && negOut && outwardDot < -1.0) {
        flip = true;
      }

      const finalNorm: [number, number, number] = flip
        ? [parseFloat((-norm[0]).toFixed(4)), norm[1], parseFloat((-norm[2]).toFixed(4))]
        : norm;
      return { cy, norm: finalNorm };
    };

    const snapPointToMeshSurface = (
      cx: number,
      cy: number,
      cz: number,
      norm: [number, number, number]
    ): [number, number, number] => {
      if (!posAttr || posAttr.count === 0) {
        return [cx, cy, cz];
      }
      const isHorizontalPlane = Math.abs(norm[1]) >= 0.7;
      if (isHorizontalPlane) {
        let localMaxY = -Infinity;
        let closestSurfY = Infinity;
        let minDy = Infinity;
        for (let i = 0; i < posAttr.count; i++) {
          const dx = posAttr.getX(i) - cx;
          const dz = posAttr.getZ(i) - cz;
          if (dx * dx + dz * dz <= 6.25) {
            const py = posAttr.getY(i);
            if (py > localMaxY) localMaxY = py;
            const dy = Math.abs(py - cy);
            if (dy < minDy) {
              minDy = dy;
              closestSurfY = py;
            }
          }
        }
        if (isFinite(localMaxY)) {
          const snappedY = minDy <= 0.8 ? closestSurfY : Math.min(cy, localMaxY);
          return [cx, parseFloat(Math.min(snappedY, localMaxY).toFixed(3)), cz];
        }
        let bestDistSq = Infinity;
        let bestX = cx;
        let bestY = cy;
        let bestZ = cz;
        for (let i = 0; i < posAttr.count; i++) {
          const py = posAttr.getY(i);
          if (Math.abs(py - cy) <= 1.2) {
            const px = posAttr.getX(i);
            const pz = posAttr.getZ(i);
            const dSq = (px - cx) * (px - cx) + (pz - cz) * (pz - cz);
            if (dSq < bestDistSq) {
              bestDistSq = dSq;
              bestX = px;
              bestY = py;
              bestZ = pz;
            }
          }
        }
        return [parseFloat(bestX.toFixed(3)), parseFloat(bestY.toFixed(3)), parseFloat(bestZ.toFixed(3))];
      }

      let wallMinY = Infinity;
      let wallMaxY = -Infinity;
      for (let i = 0; i < posAttr.count; i++) {
        const dx = posAttr.getX(i) - cx;
        const dz = posAttr.getZ(i) - cz;
        if (dx * dx + dz * dz <= 9.0) {
          const py = posAttr.getY(i);
          if (py < wallMinY) wallMinY = py;
          if (py > wallMaxY) wallMaxY = py;
        }
      }
      if (isFinite(wallMinY) && isFinite(wallMaxY) && wallMaxY >= wallMinY) {
        const margin = Math.min(0.35, (wallMaxY - wallMinY) * 0.25);
        const clampedY = Math.max(wallMinY + margin, Math.min(wallMaxY - margin, cy));
        return [cx, parseFloat(clampedY.toFixed(3)), cz];
      }
      return [cx, cy, cz];
    };

    const analyzeVerticalCylinderCorridor = (
      cx: number,
      cy: number,
      cz: number,
      cylRadius: number
    ): { axialMin: number; axialMax: number; stemBlocked: boolean } => {
      let axialMin = Infinity;
      let axialMax = -Infinity;
      let overhangCount = 0;

      if (posAttr && posAttr.count > 0 && cylRadius > 0.2) {
        const minWallR = cylRadius * 0.78;
        const maxWallR = cylRadius * 1.28;
        const maxCorridorR = Math.max(0.35, cylRadius - 0.25);

        for (let i = 0; i < posAttr.count; i++) {
          const r = Math.hypot(posAttr.getX(i) - cx, posAttr.getZ(i) - cz);
          const py = posAttr.getY(i);
          if (r >= minWallR && r <= maxWallR) {
            if (py < axialMin) axialMin = py;
            if (py > axialMax) axialMax = py;
          }
          if (r < maxCorridorR && py > cy + 1.2) {
            overhangCount++;
          }
        }
      }

      if (!isFinite(axialMin) || !isFinite(axialMax) || axialMax < axialMin) {
        axialMin = parseFloat(Math.max(standoffHeight, cy - 1.5).toFixed(3));
        axialMax = parseFloat(Math.min(standoffHeight + sizeY, cy + 1.5).toFixed(3));
      } else {
        axialMin = parseFloat(axialMin.toFixed(3));
        axialMax = parseFloat(axialMax.toFixed(3));
      }

      return {
        axialMin,
        axialMax,
        stemBlocked: overhangCount >= 3,
      };
    };

    const detectedHoles: DetectedHoleItem[] = [];
    const cadFeatures: CadFeatureItem[] = [];

    for (const feat of metadata.features || []) {
      const featWithRaw = feat as CadFeatureItem;
      const rawOrigCenter: [number, number, number] = featWithRaw.raw_center
        ? [featWithRaw.raw_center[0], featWithRaw.raw_center[1], featWithRaw.raw_center[2]]
        : (feat.center ? [feat.center[0], feat.center[1], feat.center[2]] : [0, 0, 0]);
      const rawOrigNormal: [number, number, number] = featWithRaw.raw_normal
        ? [featWithRaw.raw_normal[0], featWithRaw.raw_normal[1], featWithRaw.raw_normal[2]]
        : ((feat.normal ? [feat.normal[0], feat.normal[1], feat.normal[2]] : [0, 1, 0]) as [number, number, number]);
      const origCenter: [number, number, number] = canonRot?.rotated
        ? applyBasisRotationToVector(rawOrigCenter, canonRot.ex, canonRot.ey, canonRot.ez)
        : rawOrigCenter;
      const origNormal: [number, number, number] = canonRot?.rotated
        ? applyBasisRotationToVector(rawOrigNormal, canonRot.ex, canonRot.ey, canonRot.ez)
        : rawOrigNormal;

      let cx = parseFloat((origCenter[0] - centerX).toFixed(3));
      let cy = parseFloat((origCenter[1] - bottomY + standoffHeight).toFixed(3));
      let cz = parseFloat((origCenter[2] - centerZ).toFixed(3));
      let norm: [number, number, number] = [origNormal[0], origNormal[1], origNormal[2]];

      if (
        isAxisymmetricShaft &&
        feat.id.startsWith('CAD_STEP_DIST_') &&
        feat.nominal_dimension &&
        Math.hypot(cx, cz) < 3.5
      ) {
        if (Math.abs(cy - standoffHeight) < 2.0 && feat.nominal_dimension < sizeY - 1.0) {
          cy = parseFloat((standoffHeight + feat.nominal_dimension).toFixed(3));
        }
        const rStep = getOuterRadiusAtY(cy, 3.5);
        cx = parseFloat(rStep.toFixed(3));
        cz = 0;
        norm = [1, 0, 0];
      } else if (feat.feature_type === 'CONE' && Math.hypot(cx, cz) < 3.5) {
        const rCone = getOuterRadiusAtY(cy, 4.0);
        cx = parseFloat(rCone.toFixed(3));
        cz = 0;
        const isLowerChamfer = cy < standoffHeight + Math.min(15.0, sizeY * 0.25);
        norm = isLowerChamfer ? [0.707, -0.707, 0] : [0.85, 0.52, 0];
      } else if (
        isAxisymmetricShaft &&
        feat.feature_type === 'PLANE' &&
        cy > standoffHeight + 1.8 &&
        cy < standoffHeight + sizeY - 1.8 &&
        Math.hypot(cx, cz) < 3.5
      ) {
        const rStep = getOuterRadiusAtY(cy, 3.0);
        const rAbove = getOuterRadiusAtY(cy + 4.0, 2.5);
        const rBelow = getOuterRadiusAtY(cy - 4.0, 2.5);
        cx = parseFloat((Math.max(rStep, rAbove, rBelow) * 0.92).toFixed(3));
        cz = 0;
        norm = rAbove > rBelow + 1.0 ? [0.707, -0.707, 0] : [0.707, 0.707, 0];
      } else if (
        feat.feature_type === 'INTERNAL_CYLINDER' &&
        Math.abs(norm[1]) < 0.5 &&
        Math.hypot(cx, cz) < 3.5
      ) {
        const rCross = getOuterRadiusAtY(cy, 4.0);
        cx = parseFloat(rCross.toFixed(3));
        cz = 0;
        norm = [1, 0, 0];
      } else if (feat.feature_type === 'PLANE' || feat.feature_type === 'CONE') {
        const resolved = resolveCollisionFreeSurfaceApproach(cx, cy, cz, norm);
        cy = resolved.cy;
        norm = resolved.norm;
        const snapped = snapPointToMeshSurface(cx, cy, cz, norm);
        cx = snapped[0];
        cy = snapped[1];
        cz = snapped[2];
      }

      let axialMin: number | undefined;
      let axialMax: number | undefined;
      let stemBlocked: boolean | undefined;

      if (
        (feat.feature_type === 'INTERNAL_CYLINDER' || feat.feature_type === 'EXTERNAL_CYLINDER') &&
        feat.nominal_dimension &&
        Math.abs(norm[1]) >= 0.7
      ) {
        const corridor = analyzeVerticalCylinderCorridor(cx, cy, cz, feat.nominal_dimension / 2);
        axialMin = Math.max(standoffHeight, Math.min(standoffHeight + sizeY, corridor.axialMin));
        axialMax = Math.max(axialMin, Math.min(standoffHeight + sizeY, corridor.axialMax));
        stemBlocked = corridor.stemBlocked;
        cy = parseFloat(((axialMin + axialMax) / 2).toFixed(3));
      }

      const featExt = feat as {
        faceA_center?: [number, number, number];
        faceB_center?: [number, number, number];
        faceA_normal?: [number, number, number];
        faceB_normal?: [number, number, number];
        distance_type?: string;
        is_blind?: boolean;
        floor_z?: number;
        cad_instances?: Array<{
          center: [number, number, number];
          normal: [number, number, number];
          axial_min?: number;
          axial_max?: number;
          stem_blocked?: boolean;
        }>;
      };

      let shiftedFaceACenter: [number, number, number] | undefined;
      let shiftedFaceBCenter: [number, number, number] | undefined;
      if (featExt.faceA_center) {
        const fcA = canonRot?.rotated
          ? applyBasisRotationToVector(featExt.faceA_center, canonRot.ex, canonRot.ey, canonRot.ez)
          : featExt.faceA_center;
        shiftedFaceACenter = [
          parseFloat((fcA[0] - centerX).toFixed(3)),
          parseFloat((fcA[1] - bottomY + standoffHeight).toFixed(3)),
          parseFloat((fcA[2] - centerZ).toFixed(3)),
        ];
      }
      if (featExt.faceB_center) {
        const fcB = canonRot?.rotated
          ? applyBasisRotationToVector(featExt.faceB_center, canonRot.ex, canonRot.ey, canonRot.ez)
          : featExt.faceB_center;
        shiftedFaceBCenter = [
          parseFloat((fcB[0] - centerX).toFixed(3)),
          parseFloat((fcB[1] - bottomY + standoffHeight).toFixed(3)),
          parseFloat((fcB[2] - centerZ).toFixed(3)),
        ];
      }
      const shiftedFaceANormal = featExt.faceA_normal && canonRot?.rotated
        ? applyBasisRotationToVector(featExt.faceA_normal, canonRot.ex, canonRot.ey, canonRot.ez)
        : featExt.faceA_normal;
      const shiftedFaceBNormal = featExt.faceB_normal && canonRot?.rotated
        ? applyBasisRotationToVector(featExt.faceB_normal, canonRot.ex, canonRot.ey, canonRot.ez)
        : featExt.faceB_normal;
      let shiftedFloorZ = featExt.floor_z;
      if (shiftedFloorZ !== undefined) {
        shiftedFloorZ = Math.max(
          standoffHeight,
          Math.min(standoffHeight + sizeY, parseFloat((shiftedFloorZ - bottomY + standoffHeight).toFixed(3)))
        );
      }
      let shiftedInstances = featExt.cad_instances;
      if (shiftedInstances && shiftedInstances.length > 0) {
        shiftedInstances = shiftedInstances.map((inst) => {
          const ic = canonRot?.rotated
            ? applyBasisRotationToVector(inst.center, canonRot.ex, canonRot.ey, canonRot.ez)
            : inst.center;
          const inorm = canonRot?.rotated
            ? applyBasisRotationToVector(inst.normal, canonRot.ex, canonRot.ey, canonRot.ez)
            : inst.normal;
          return {
            ...inst,
            center: [
              parseFloat((ic[0] - centerX).toFixed(3)),
              parseFloat((ic[1] - bottomY + standoffHeight).toFixed(3)),
              parseFloat((ic[2] - centerZ).toFixed(3)),
            ],
            normal: inorm,
            axial_min: axialMin,
            axial_max: axialMax,
          };
        });
      }

      const shiftedCenter: [number, number, number] = [cx, cy, cz];

      const item: CadFeatureItem = {
        id: feat.id,
        feature_type: feat.feature_type,
        nominal_dimension: feat.nominal_dimension,
        center: shiftedCenter,
        normal: norm,
        raw_center: origCenter,
        raw_normal: origNormal,
        axial_min: axialMin,
        axial_max: axialMax,
        stem_blocked: stemBlocked,
        area_or_length: feat.area_or_length,
        description: feat.description || feat.id,
        faceA_center: shiftedFaceACenter,
        faceB_center: shiftedFaceBCenter,
        faceA_normal: shiftedFaceANormal,
        faceB_normal: shiftedFaceBNormal,
        distance_type: featExt.distance_type as CadFeatureItem['distance_type'],
        is_blind: featExt.is_blind,
        floor_z: shiftedFloorZ,
        cad_instances: shiftedInstances,
      };
      cadFeatures.push(item);

      if (feat.feature_type === 'INTERNAL_CYLINDER' && feat.nominal_dimension) {
        detectedHoles.push({
          center: shiftedCenter,
          normal: norm,
          radius: parseFloat((feat.nominal_dimension / 2).toFixed(3)),
          name: feat.id,
        });
      }
    }

    const standoffSupports = this.calculateStandoffSupports(
      posAttr,
      sizeX,
      sizeY,
      sizeZ,
      standoffHeight,
      detectedHoles,
      solidGeo.getIndex()
    );
    group.add(this.createStandoffRiserGroup(standoffSupports));

    const minXScene = parseFloat((-sizeX / 2).toFixed(3));
    const maxXScene = parseFloat((sizeX / 2).toFixed(3));
    const minZScene = parseFloat((-sizeZ / 2).toFixed(3));
    const maxZScene = parseFloat((sizeZ / 2).toFixed(3));

    const nudgeFromDetectedHoles = (px: number, pz: number): [number, number] => {
      let x = px;
      let z = pz;
      for (const h of detectedHoles) {
        const minR = Math.max(2.0, h.radius + 2.5);
        const d = Math.hypot(x - h.center[0], z - h.center[2]);
        if (d < minR) {
          const dx = d > 0.1 ? (x - h.center[0]) / d : 1.0;
          const dz = d > 0.1 ? (z - h.center[2]) / d : 0.0;
          x = h.center[0] + dx * (minR + 1.2);
          z = h.center[2] + dz * (minR + 1.2);
        }
      }
      return [
        parseFloat(Math.max(minXScene + 2.5, Math.min(maxXScene - 2.5, x)).toFixed(3)),
        parseFloat(Math.max(minZScene + 2.5, Math.min(maxZScene - 2.5, z)).toFixed(3)),
      ];
    };

    const candA: Array<[number, number]> = [
      nudgeFromDetectedHoles(minXScene + sizeX * 0.22, minZScene + sizeZ * 0.24),
      nudgeFromDetectedHoles(maxXScene - sizeX * 0.22, minZScene + sizeZ * 0.24),
      nudgeFromDetectedHoles(0, maxZScene - sizeZ * 0.24),
    ];

    const datumSurfacePoints: DatumSurfacePointItem[] = [];
    for (let i = 0; i < candA.length; i++) {
      const [ax, az] = candA[i];
      const snappedA = snapPointToMeshSurface(ax, standoffHeight + sizeY, az, [0, 1, 0]);
      datumSurfacePoints.push({
        balloon: 'DATUM_A',
        position: snappedA,
        normal: [0, 1, 0],
        label: `DATUM_A #${i + 1}`,
      });
    }

    const insetZ = Math.max(3.5, sizeZ * 0.24);
    const bZs = [minZScene + insetZ, maxZScene - insetZ];
    for (let i = 0; i < bZs.length; i++) {
      const snappedB = snapPointToMeshSurface(minXScene, standoffHeight + 0.9, bZs[i], [-1, 0, 0]);
      datumSurfacePoints.push({
        balloon: 'DATUM_B',
        position: [minXScene, snappedB[1], parseFloat(bZs[i].toFixed(3))],
        normal: [-1, 0, 0],
        label: `DATUM_B #${i + 1}`,
      });
    }

    const snappedC = snapPointToMeshSurface(0, standoffHeight + 0.9, minZScene, [0, 0, -1]);
    datumSurfacePoints.push({
      balloon: 'DATUM_C',
      position: [0, snappedC[1], minZScene],
      normal: [0, 0, -1],
      label: 'DATUM_C #1',
    });

    group.userData.detectedHoles = detectedHoles;
    group.userData.datumANormal = new T.Vector3(0, -1, 0);
    group.userData.standoffHeight = standoffHeight;
    group.userData.standoffSupports = standoffSupports;
    group.userData.datumSurfacePoints = datumSurfacePoints;

    return {
      group,
      geometry: solidGeo,
      bbox: {
        min: [-sizeX / 2, standoffHeight, -sizeZ / 2],
        max: [sizeX / 2, standoffHeight + sizeY, sizeZ / 2],
        size: [sizeX, sizeY, sizeZ],
      },
      detectedHoles,
      primaryDatumNormal: [0, -1, 0],
      cadFeatures,
      standoffSupports,
      datumSurfacePoints,
    };
  }

  private static createEmptyFallbackResult(filename: string): TessellatedModelResult {
    const T = getThree();
    const group = new T.Group();
    group.name = filename || 'step_model';
    const standoffHeight = 20.0;
    const sizeX = 50;
    const sizeY = 20;
    const sizeZ = 50;
    const solidGeo = new T.BoxGeometry(sizeX, sizeY, sizeZ);
    solidGeo.translate(0, standoffHeight + sizeY / 2, 0);

    const metalMat = new T.MeshStandardMaterial({
      color: 0x94a3b8,
      metalness: 0.35,
      roughness: 0.38,
      side: T.DoubleSide,
    });
    const boxMesh = new T.Mesh(solidGeo, metalMat);
    boxMesh.name = 'step_empty_fallback';
    group.add(boxMesh);

    return {
      group,
      geometry: solidGeo,
      bbox: {
        min: [-sizeX / 2, standoffHeight, -sizeZ / 2],
        max: [sizeX / 2, standoffHeight + sizeY, sizeZ / 2],
        size: [sizeX, sizeY, sizeZ],
      },
      detectedHoles: [],
      primaryDatumNormal: [0, -1, 0],
      cadFeatures: [],
      standoffSupports: [],
    };
  }
}
