import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect } from 'vitest';
import {
  convertOcctResultToCadMetadata,
  parseStepBufferWithOcctWasm,
  resolveBrepFaceFromTriangle,
  type OcctReadStepResult,
} from './OcctWasmLoader';

describe('OcctWasmLoader', () => {
  it('convertOcctResultToCadMetadata maps inclusive brep_faces [first, last] across multiple meshes', () => {
    const mockResult: OcctReadStepResult = {
      success: true,
      meshes: [
        {
          attributes: {
            position: { array: [0, 0, 0, 10, 0, 0, 0, 10, 0, 10, 10, 0] },
            normal: { array: [0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1] },
          },
          index: { array: [0, 1, 2, 1, 3, 2] },
          brep_faces: [
            { first: 0, last: 0 },
            { first: 1, last: 1 },
          ],
        },
        {
          attributes: {
            position: { array: [0, 0, 5, 10, 0, 5, 0, 10, 5] },
          },
          index: { array: [0, 1, 2] },
          brep_faces: [{ first: 0, last: 0 }],
        },
      ],
    };

    const meta = convertOcctResultToCadMetadata(mockResult, 'multi.stp');
    expect(meta.kernel).toContain('occt-import-js');
    expect(meta.vertex_count).toBe(7);
    expect(meta.triangle_count).toBe(3);
    expect(meta.bbox.size).toEqual([10, 10, 5]);
    expect(meta.mesh?.faces).toEqual([
      { id: 'FACE_1', surface_type: 'OTHER', triangle_start: 0, triangle_count: 1 },
      { id: 'FACE_2', surface_type: 'OTHER', triangle_start: 1, triangle_count: 1 },
      { id: 'FACE_3', surface_type: 'OTHER', triangle_start: 2, triangle_count: 1 },
    ]);

    expect(resolveBrepFaceFromTriangle(meta.mesh!.faces, 0)?.faceId).toBe('FACE_1');
    expect(resolveBrepFaceFromTriangle(meta.mesh!.faces, 1)?.faceId).toBe('FACE_2');
    expect(resolveBrepFaceFromTriangle(meta.mesh!.faces, 2)?.faceId).toBe('FACE_3');
    expect(resolveBrepFaceFromTriangle(meta.mesh!.faces, 3)).toBeNull();
  });

  it('parseStepBufferWithOcctWasm parses real STEP file via WASM and maps brep_faces', async () => {
    const repoRoot = path.resolve(__dirname, '../../../../..');
    const realStepPath = path.join(repoRoot, 'test_assets', 'Askı Kulbu', '164849_aski_kancasi.stp');
    if (!fs.existsSync(realStepPath)) {
      return;
    }

    const bytes = new Uint8Array(fs.readFileSync(realStepPath));
    const meta = await parseStepBufferWithOcctWasm(bytes, '164849_aski_kancasi.stp');

    expect(meta.vertex_count).toBeGreaterThan(100);
    expect(meta.triangle_count).toBeGreaterThan(100);
    expect(meta.mesh?.faces.length).toBeGreaterThan(10);

    const hitFace = resolveBrepFaceFromTriangle(meta.mesh!.faces, 0);
    expect(hitFace?.faceId).toBe('FACE_1');
  });
});
