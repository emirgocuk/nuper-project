import type { CadMetadata } from '../../../types/generated/cad_metadata';

export interface OcctBrepFace {
  first: number;
  last: number;
  color?: [number, number, number] | null;
}

export interface OcctImportMesh {
  name?: string;
  color?: [number, number, number];
  brep_faces?: OcctBrepFace[];
  attributes: {
    position: { array: ArrayLike<number> };
    normal?: { array: ArrayLike<number> };
  };
  index: { array: ArrayLike<number> };
}

export interface OcctReadStepResult {
  success: boolean;
  meshes: OcctImportMesh[];
  root?: unknown;
}

export interface OcctImportParams {
  linearUnit?: 'millimeter' | 'centimeter' | 'meter' | 'inch' | 'foot';
  linearDeflectionType?: 'bounding_box_ratio' | 'absolute_value';
  linearDeflection?: number;
  angularDeflection?: number;
}

export interface OcctWasmModule {
  ReadStepFile: (content: Uint8Array, params?: OcctImportParams | null) => OcctReadStepResult;
}

export interface ResolvedBrepFace {
  faceId: string;
  numericId: number;
  surfaceType: string;
}

type OcctFactory = (options?: { locateFile?: (file: string) => string }) => Promise<OcctWasmModule>;

let occtModulePromise: Promise<OcctWasmModule> | null = null;

function isNodeEnvironment(): boolean {
  return typeof process !== 'undefined' && Boolean(process.versions?.node);
}

function encodeFloat32Base64(arr: Float32Array): string {
  const bytes = new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength);
  if (typeof Buffer !== 'undefined' && typeof btoa !== 'function') {
    return Buffer.from(bytes).toString('base64');
  }
  let binary = '';
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, Math.min(i + chunkSize, bytes.length));
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

function encodeUint32Base64(arr: Uint32Array): string {
  const bytes = new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength);
  if (typeof Buffer !== 'undefined' && typeof btoa !== 'function') {
    return Buffer.from(bytes).toString('base64');
  }
  let binary = '';
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, Math.min(i + chunkSize, bytes.length));
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

export async function initOcctWasm(): Promise<OcctWasmModule> {
  if (!occtModulePromise) {
    occtModulePromise = (async () => {
      const mod = (await import('occt-import-js')) as { default?: OcctFactory } | OcctFactory;
      const factory: OcctFactory =
        typeof mod === 'function' ? mod : (mod.default as OcctFactory);
      if (typeof factory !== 'function') {
        throw new Error('occt-import-js WASM factory bulunamadı.');
      }
      if (isNodeEnvironment()) {
        return factory();
      }
      return factory({
        locateFile: (file: string) => (file.endsWith('.wasm') ? `./vendor/${file}` : file),
      });
    })().catch((err) => {
      occtModulePromise = null;
      throw err;
    });
  }
  return occtModulePromise;
}

export function resolveBrepFaceFromTriangle(
  faces: NonNullable<CadMetadata['mesh']>['faces'],
  triangleIndex: number
): ResolvedBrepFace | null {
  if (!Array.isArray(faces) || triangleIndex < 0) {
    return null;
  }
  for (let i = 0; i < faces.length; i++) {
    const f = faces[i];
    const start = f.triangle_start;
    const end = start + f.triangle_count;
    if (triangleIndex >= start && triangleIndex < end) {
      return {
        faceId: f.id,
        numericId: i + 1,
        surfaceType: f.surface_type,
      };
    }
  }
  return null;
}

export function convertOcctResultToCadMetadata(
  result: OcctReadStepResult,
  filename: string
): CadMetadata {
  if (!result || !result.success || !Array.isArray(result.meshes) || result.meshes.length === 0) {
    throw new Error(`occt-import-js STEP dosyasını çözümleyemedi: ${filename}`);
  }

  let totalFloats = 0;
  let totalIndices = 0;
  for (const mesh of result.meshes) {
    const posLen = mesh.attributes?.position?.array?.length ?? 0;
    const idxLen = mesh.index?.array?.length ?? 0;
    totalFloats += posLen;
    totalIndices += idxLen;
  }

  if (totalFloats === 0 || totalIndices === 0) {
    throw new Error(`STEP dosyası geçerli üçgen ağı içermiyor: ${filename}`);
  }

  const positions = new Float32Array(totalFloats);
  const normals = new Float32Array(totalFloats);
  const indices = new Uint32Array(totalIndices);
  const faces: NonNullable<CadMetadata['mesh']>['faces'] = [];

  let minX = Infinity;
  let minY = Infinity;
  let minZ = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  let maxZ = -Infinity;

  let floatOffset = 0;
  let vertexOffset = 0;
  let indexOffset = 0;
  let triangleOffset = 0;
  let globalFaceIndex = 1;

  for (const mesh of result.meshes) {
    const posArr = mesh.attributes.position.array;
    const normArr = mesh.attributes.normal?.array;
    const idxArr = mesh.index.array;
    const posCount = posArr.length;
    const vertCount = Math.floor(posCount / 3);
    const idxCount = idxArr.length;
    const meshTriCount = Math.floor(idxCount / 3);

    for (let i = 0; i < posCount; i += 3) {
      const x = Number(posArr[i]);
      const y = Number(posArr[i + 1]);
      const z = Number(posArr[i + 2]);
      positions[floatOffset + i] = x;
      positions[floatOffset + i + 1] = y;
      positions[floatOffset + i + 2] = z;

      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (z < minZ) minZ = z;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
      if (z > maxZ) maxZ = z;

      if (normArr && i + 2 < normArr.length) {
        normals[floatOffset + i] = Number(normArr[i]);
        normals[floatOffset + i + 1] = Number(normArr[i + 1]);
        normals[floatOffset + i + 2] = Number(normArr[i + 2]);
      } else {
        normals[floatOffset + i] = 0;
        normals[floatOffset + i + 1] = 1;
        normals[floatOffset + i + 2] = 0;
      }
    }

    for (let i = 0; i < idxCount; i++) {
      indices[indexOffset + i] = Number(idxArr[i]) + vertexOffset;
    }

    const brepFaces = Array.isArray(mesh.brep_faces) ? mesh.brep_faces : [];
    if (brepFaces.length > 0) {
      for (const bf of brepFaces) {
        const triCount = Math.max(0, bf.last - bf.first + 1);
        if (triCount === 0) continue;
        faces.push({
          id: `FACE_${globalFaceIndex}`,
          surface_type: 'OTHER',
          triangle_start: triangleOffset + bf.first,
          triangle_count: triCount,
        });
        globalFaceIndex++;
      }
    } else if (meshTriCount > 0) {
      faces.push({
        id: `FACE_${globalFaceIndex}`,
        surface_type: 'OTHER',
        triangle_start: triangleOffset,
        triangle_count: meshTriCount,
      });
      globalFaceIndex++;
    }

    floatOffset += posCount;
    vertexOffset += vertCount;
    indexOffset += idxCount;
    triangleOffset += meshTriCount;
  }

  const sizeX = isFinite(maxX - minX) ? parseFloat((maxX - minX).toFixed(4)) : 0;
  const sizeY = isFinite(maxY - minY) ? parseFloat((maxY - minY).toFixed(4)) : 0;
  const sizeZ = isFinite(maxZ - minZ) ? parseFloat((maxZ - minZ).toFixed(4)) : 0;

  return {
    model_name: filename,
    file_format: filename.toLowerCase().endsWith('.step') ? 'step' : 'stp',
    kernel: 'occt-import-js (OpenCASCADE WASM)',
    vertex_count: vertexOffset,
    triangle_count: triangleOffset,
    bbox: {
      min: [
        isFinite(minX) ? parseFloat(minX.toFixed(4)) : 0,
        isFinite(minY) ? parseFloat(minY.toFixed(4)) : 0,
        isFinite(minZ) ? parseFloat(minZ.toFixed(4)) : 0,
      ],
      max: [
        isFinite(maxX) ? parseFloat(maxX.toFixed(4)) : 0,
        isFinite(maxY) ? parseFloat(maxY.toFixed(4)) : 0,
        isFinite(maxZ) ? parseFloat(maxZ.toFixed(4)) : 0,
      ],
      size: [sizeX, sizeY, sizeZ],
    },
    features: [],
    mesh: {
      positions_b64: encodeFloat32Base64(positions),
      normals_b64: encodeFloat32Base64(normals),
      indices_b64: encodeUint32Base64(indices),
      edges_b64: '',
      linear_deflection: 0.001,
      faces,
    },
  };
}

export async function parseStepBufferWithOcctWasm(
  stepInput: Uint8Array | string,
  filename = 'model.stp'
): Promise<CadMetadata> {
  const bytes = typeof stepInput === 'string' ? new TextEncoder().encode(stepInput) : stepInput;
  if (!bytes || bytes.byteLength === 0) {
    throw new Error(`Boş STEP içeriği: ${filename}`);
  }
  const occt = await initOcctWasm();
  const result = occt.ReadStepFile(bytes, {
    linearUnit: 'millimeter',
    linearDeflectionType: 'bounding_box_ratio',
    linearDeflection: 0.001,
    angularDeflection: 0.5,
  });
  return convertOcctResultToCadMetadata(result, filename);
}
