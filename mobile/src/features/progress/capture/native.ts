// The `body-capture` native module (prd/07 §4.2, B5): mobile/modules/body-capture (Swift,
// MediaPipe Pose Landmarker lite at about 10 fps, plus the motion sensor). Expo Go can't load a
// custom native module, so there `bodyCapture()` is null and the screen offers the plain camera
// with the manual shutter; the server repeats every check either way.

import { requireOptionalNativeModule } from 'expo';

import type { Frame, Landmark } from './checks';

/** `error`: the native analysis failed on this frame (it carries no poses). */
export type LiveFrame = Frame & { mirrored: boolean; error?: string };
export type FrameListener = (frame: LiveFrame) => void;

export interface BodyCaptureModule {
  /** Start analysing the camera preview; frames arrive at about `fps` per second. */
  start(options: { fps: number }): Promise<void>;
  stop(): Promise<void>;
  addFrameListener(listener: FrameListener): { remove(): void };
  /** Take the photo: a file URI of the full-resolution JPEG. */
  capture(): Promise<{ uri: string; width: number; height: number }>;
  /**
   * Preview builds (E2E-7): analyse these images instead of the camera, in order, so a
   * Maestro flow runs the guided capture on a simulator, which has no camera.
   */
  injectImages(uris: string[]): Promise<void>;
}

/** What the Swift module sends with each `onFrame` event. */
export type NativeFrame = {
  poses: number[][][];
  width: number;
  height: number;
  mirrored: boolean;
  pitchDeg?: number;
  rollDeg?: number;
  person?: number;
  background?: number;
  error?: string;
};

type NativeShape = {
  start(fps: number): Promise<void>;
  stop(): Promise<void>;
  capture(): Promise<{ uri: string; width: number; height: number }>;
  injectImages(uris: string[]): Promise<void>;
  addListener(event: 'onFrame', listener: (frame: NativeFrame) => void): { remove(): void };
};

export function toFrame(n: NativeFrame): LiveFrame {
  return {
    poses: n.poses.map((pose) => pose.map(([x, y, v]) => [x ?? 0, y ?? 0, v ?? 0] as Landmark)),
    width: n.width,
    height: n.height,
    mirrored: n.mirrored,
    pitchDeg: n.pitchDeg,
    rollDeg: n.rollDeg,
    light: n.person !== undefined && n.background !== undefined
      ? { person: n.person, background: n.background }
      : undefined,
    ...(n.error !== undefined ? { error: n.error } : {}),
  };
}

export function bodyCapture(): BodyCaptureModule | null {
  const native = requireOptionalNativeModule<NativeShape>('BodyCapture');
  if (!native) return null;
  return {
    start: ({ fps }) => native.start(fps),
    stop: () => native.stop(),
    capture: () => native.capture(),
    injectImages: (uris) => native.injectImages(uris),
    addFrameListener: (listener) => native.addListener('onFrame', (n) => listener(toFrame(n))),
  };
}
