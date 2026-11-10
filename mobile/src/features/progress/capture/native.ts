// The `body-capture` native module (prd/07 B5 and §4.2): mobile/modules/body-capture (Swift,
// the camera, the motion sensor, and MediaPipe Pose Landmarker lite run once on each taken
// photo). Expo Go can't load a custom native module, so there `bodyCapture()` is null and the
// screen offers the plain camera with the shutter; the server repeats every check either way.

import { requireOptionalNativeModule } from 'expo';

import type { Analysis } from './capture';
import type { Landmark } from './checks';

/** Development readout (capture lab): the camera's exposure and frame rate. */
export type CaptureDiag = {
  iso: number; exposureMs: number; bias: number; cameraFps?: number;
};

/** The live level indicator: the phone's tilt, a few times a second while the camera runs. */
export type Level = { pitchDeg: number; rollDeg: number; diag?: CaptureDiag };

/** A taken photo, with the tilt the motion sensor read when the shutter fired. */
export type Shot = { uri: string; width: number; height: number; pitchDeg?: number; rollDeg?: number };

export interface BodyCaptureModule {
  /** Start the camera preview and the level events (about `fps` per second). */
  start(options: { fps: number }): Promise<void>;
  stop(): Promise<void>;
  addLevelListener(listener: (level: Level) => void): { remove(): void };
  /** Take the photo: a file URI of the full-resolution JPEG, and the tilt at that moment. */
  capture(): Promise<Shot>;
  /** The instant check's input: pose landmarks and light for one photo (≤ 1 s on an iPhone 12). */
  analyzePhoto(uri: string): Promise<Analysis & { analyzeMs?: number }>;
  /**
   * Preview builds (E2E-7): the next `capture()` calls return these images, in order, instead
   * of the camera's, so a Maestro flow runs on a simulator, which has no camera.
   */
  injectImages(uris: string[]): Promise<void>;
}

/** What the Swift module returns from `analyzePhoto`. */
export type NativeAnalysis = {
  poses: number[][][];
  width: number;
  height: number;
  person?: number;
  background?: number;
  error?: string;
  analyzeMs?: number;
};

type NativeShape = {
  start(fps: number): Promise<void>;
  stop(): Promise<void>;
  capture(): Promise<Shot>;
  analyzePhoto(uri: string): Promise<NativeAnalysis>;
  injectImages(uris: string[]): Promise<void>;
  addListener(event: 'onLevel', listener: (level: Level) => void): { remove(): void };
};

export function toAnalysis(n: NativeAnalysis): Analysis & { analyzeMs?: number } {
  return {
    poses: n.poses.map((pose) => pose.map(([x, y, v]) => [x ?? 0, y ?? 0, v ?? 0] as Landmark)),
    width: n.width,
    height: n.height,
    light: n.person !== undefined && n.background !== undefined
      ? { person: n.person, background: n.background }
      : undefined,
    ...(n.error !== undefined ? { error: n.error } : {}),
    ...(n.analyzeMs !== undefined ? { analyzeMs: n.analyzeMs } : {}),
  };
}

let cached: BodyCaptureModule | undefined;

/** The one handle (the same object every call, so it is safe in a hook's dependency list). */
export function bodyCapture(): BodyCaptureModule | null {
  if (cached) return cached;
  const native = requireOptionalNativeModule<NativeShape>('BodyCapture');
  if (!native) return null;
  cached = {
    start: ({ fps }) => native.start(fps),
    stop: () => native.stop(),
    capture: () => native.capture(),
    analyzePhoto: async (uri) => toAnalysis(await native.analyzePhoto(uri)),
    injectImages: (uris) => native.injectImages(uris),
    addLevelListener: (listener) => native.addListener('onLevel', listener),
  };
  return cached;
}
