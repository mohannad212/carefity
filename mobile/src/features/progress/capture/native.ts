// The `body-capture` native module's contract (prd/07 §4.2, B5). S6b fills it in Swift
// (MediaPipe Pose Landmarker lite at about 10 fps, plus the motion sensor). Expo Go can't load a
// custom native module, so there `bodyCapture()` is null and the screen offers the plain camera
// with the manual shutter; the server repeats every check either way.

import { requireOptionalNativeModule } from 'expo';

import type { Frame } from './checks';

export type FrameListener = (frame: Frame) => void;

export interface BodyCaptureModule {
  /** Start analysing the camera preview; frames arrive at about 10 per second. */
  start(options: { maxPoses: 2; fps: number }): Promise<void>;
  stop(): Promise<void>;
  addFrameListener(listener: FrameListener): { remove(): void };
  /** Take the photo: a file URI of the full-resolution JPEG. */
  capture(): Promise<{ uri: string; width: number; height: number }>;
  /**
   * Preview builds only (E2E-7): analyse these images instead of the camera, in order, so a
   * Maestro flow runs the whole guided capture on a simulator, which has no camera.
   */
  injectImages?(uris: string[]): Promise<void>;
}

export function bodyCapture(): BodyCaptureModule | null {
  return requireOptionalNativeModule<BodyCaptureModule>('BodyCapture');
}
