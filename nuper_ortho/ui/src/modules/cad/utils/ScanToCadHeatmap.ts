import * as THREE from 'three';
import {
  MeshBVH,
  acceleratedRaycast,
  computeBoundsTree,
  disposeBoundsTree,
  type HitPointInfo,
} from 'three-mesh-bvh';

export interface DeviationAnalysisResult {
  deviations: Float32Array;
  colorsRgb: Float32Array;
  minDeviation: number;
  maxDeviation: number;
  meanDeviation: number;
  stdDeviation: number;
  pointCount: number;
}

type BvhBufferGeometry = THREE.BufferGeometry & {
  boundsTree?: MeshBVH;
  computeBoundsTree?: typeof computeBoundsTree;
  disposeBoundsTree?: typeof disposeBoundsTree;
};

let _bvhPatched = false;

export function enableBvhRaycasting(): void {
  if (_bvhPatched) return;
  const geomProto = THREE.BufferGeometry.prototype as BvhBufferGeometry;
  geomProto.computeBoundsTree = computeBoundsTree;
  geomProto.disposeBoundsTree = disposeBoundsTree;
  (THREE.Mesh.prototype as THREE.Mesh & { raycast: typeof acceleratedRaycast }).raycast = acceleratedRaycast;
  _bvhPatched = true;
}

export function attachGeometryBvh(geometry: THREE.BufferGeometry): MeshBVH {
  const bvhGeom = geometry as BvhBufferGeometry;
  if (bvhGeom.boundsTree) {
    if (typeof bvhGeom.disposeBoundsTree === 'function') {
      bvhGeom.disposeBoundsTree();
    } else {
      delete bvhGeom.boundsTree;
    }
  }
  const tree = new MeshBVH(geometry);
  bvhGeom.boundsTree = tree;
  return tree;
}

export function disposeGeometryBvh(geometry: THREE.BufferGeometry | null | undefined): void {
  if (!geometry) return;
  const bvhGeom = geometry as BvhBufferGeometry;
  if (typeof bvhGeom.disposeBoundsTree === 'function') {
    bvhGeom.disposeBoundsTree();
  }
  if ('boundsTree' in bvhGeom) {
    delete bvhGeom.boundsTree;
  }
}

export function deviationToRgb(deviation: number, maxTol: number): [number, number, number] {
  const safeTol = Math.max(1e-6, maxTol);
  const normVal = Math.max(-1.0, Math.min(1.0, deviation / safeTol));

  if (normVal < 0.0) {
    const t = normVal + 1.0;
    return [0.0, t, 1.0 - t];
  } else {
    const t = normVal;
    return [t, 1.0 - t, 0.0];
  }
}

function summarizeDeviations(
  deviations: Float32Array,
  colorsRgb: Float32Array,
  minDev: number,
  maxDev: number,
  sumDev: number,
  pointCount: number
): DeviationAnalysisResult {
  const meanDev = pointCount > 0 ? sumDev / pointCount : 0;
  let varSum = 0;
  for (let i = 0; i < pointCount; i++) {
    const err = deviations[i] - meanDev;
    varSum += err * err;
  }
  const stdDev = pointCount > 0 ? Math.sqrt(varSum / pointCount) : 0;

  return {
    deviations,
    colorsRgb,
    minDeviation: pointCount > 0 ? minDev : 0,
    maxDeviation: pointCount > 0 ? maxDev : 0,
    meanDeviation: meanDev,
    stdDeviation: stdDev,
    pointCount,
  };
}

export function computePlaneDeviations(
  pointsXyz: Float32Array,
  planeOrigin: [number, number, number],
  planeNormal: [number, number, number],
  toleranceBand: number
): DeviationAnalysisResult {
  const pointCount = Math.floor(pointsXyz.length / 3);
  const deviations = new Float32Array(pointCount);
  const colorsRgb = new Float32Array(pointCount * 3);

  const nLen = Math.hypot(planeNormal[0], planeNormal[1], planeNormal[2]) || 1.0;
  const nx = planeNormal[0] / nLen;
  const ny = planeNormal[1] / nLen;
  const nz = planeNormal[2] / nLen;

  let minDev = Infinity;
  let maxDev = -Infinity;
  let sumDev = 0;

  for (let i = 0; i < pointCount; i++) {
    const idx = i * 3;
    const dx = pointsXyz[idx] - planeOrigin[0];
    const dy = pointsXyz[idx + 1] - planeOrigin[1];
    const dz = pointsXyz[idx + 2] - planeOrigin[2];

    const signedDev = dx * nx + dy * ny + dz * nz;
    deviations[i] = signedDev;

    if (signedDev < minDev) minDev = signedDev;
    if (signedDev > maxDev) maxDev = signedDev;
    sumDev += signedDev;

    const [r, g, b] = deviationToRgb(signedDev, toleranceBand);
    colorsRgb[idx] = r;
    colorsRgb[idx + 1] = g;
    colorsRgb[idx + 2] = b;
  }

  return summarizeDeviations(deviations, colorsRgb, minDev, maxDev, sumDev, pointCount);
}

export function computeMeshDeviationsWithBvh(
  pointsXyz: Float32Array,
  geometry: THREE.BufferGeometry,
  toleranceBand: number
): DeviationAnalysisResult {
  const pointCount = Math.floor(pointsXyz.length / 3);
  const deviations = new Float32Array(pointCount);
  const colorsRgb = new Float32Array(pointCount * 3);
  const posAttr = geometry.getAttribute('position');

  if (pointCount === 0 || !posAttr || posAttr.count === 0) {
    return summarizeDeviations(deviations, colorsRgb, 0, 0, 0, 0);
  }

  const bvhGeom = geometry as BvhBufferGeometry;
  const bvh = bvhGeom.boundsTree ?? attachGeometryBvh(geometry);
  const indexAttr = geometry.getIndex();

  const pt = new THREE.Vector3();
  const vA = new THREE.Vector3();
  const vB = new THREE.Vector3();
  const vC = new THREE.Vector3();
  const ab = new THREE.Vector3();
  const ac = new THREE.Vector3();
  const triNormal = new THREE.Vector3();
  const delta = new THREE.Vector3();
  const hitTarget: HitPointInfo = { point: new THREE.Vector3(), distance: 0, faceIndex: -1 };

  let minDev = Infinity;
  let maxDev = -Infinity;
  let sumDev = 0;

  for (let i = 0; i < pointCount; i++) {
    const idx = i * 3;
    pt.set(pointsXyz[idx], pointsXyz[idx + 1], pointsXyz[idx + 2]);
    const hit = bvh.closestPointToPoint(pt, hitTarget);

    let signedDev = 0;
    if (hit) {
      const fIdx = hit.faceIndex;
      if (fIdx >= 0) {
        const i0 = indexAttr ? indexAttr.getX(fIdx * 3) : fIdx * 3;
        const i1 = indexAttr ? indexAttr.getX(fIdx * 3 + 1) : fIdx * 3 + 1;
        const i2 = indexAttr ? indexAttr.getX(fIdx * 3 + 2) : fIdx * 3 + 2;
        vA.fromBufferAttribute(posAttr, i0);
        vB.fromBufferAttribute(posAttr, i1);
        vC.fromBufferAttribute(posAttr, i2);
        ab.subVectors(vB, vA);
        ac.subVectors(vC, vA);
        triNormal.crossVectors(ab, ac);
        if (triNormal.lengthSq() > 1e-12) {
          triNormal.normalize();
          const proj = delta.subVectors(pt, hit.point).dot(triNormal);
          signedDev = Math.abs(proj) > 1e-9 ? proj : (proj >= 0 ? hit.distance : -hit.distance);
        } else {
          signedDev = hit.distance;
        }
      } else {
        signedDev = hit.distance;
      }
    }

    deviations[i] = signedDev;
    if (signedDev < minDev) minDev = signedDev;
    if (signedDev > maxDev) maxDev = signedDev;
    sumDev += signedDev;

    const [r, g, b] = deviationToRgb(signedDev, toleranceBand);
    colorsRgb[idx] = r;
    colorsRgb[idx + 1] = g;
    colorsRgb[idx + 2] = b;
  }

  return summarizeDeviations(deviations, colorsRgb, minDev, maxDev, sumDev, pointCount);
}
