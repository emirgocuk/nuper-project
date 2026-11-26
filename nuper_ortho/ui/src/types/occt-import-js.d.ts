declare module 'occt-import-js' {
  export interface OcctImportFactoryOptions {
    locateFile?: (file: string) => string;
  }

  export interface OcctImportModule {
    ReadStepFile: (
      content: Uint8Array,
      params?: {
        linearUnit?: 'millimeter' | 'centimeter' | 'meter' | 'inch' | 'foot';
        linearDeflectionType?: 'bounding_box_ratio' | 'absolute_value';
        linearDeflection?: number;
        angularDeflection?: number;
      } | null
    ) => {
      success: boolean;
      meshes: Array<{
        name?: string;
        color?: [number, number, number];
        brep_faces?: Array<{
          first: number;
          last: number;
          color?: [number, number, number] | null;
        }>;
        attributes: {
          position: { array: ArrayLike<number> };
          normal?: { array: ArrayLike<number> };
        };
        index: { array: ArrayLike<number> };
      }>;
      root?: unknown;
    };
  }

  export default function initOcctImport(
    options?: OcctImportFactoryOptions
  ): Promise<OcctImportModule>;
}
