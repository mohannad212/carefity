// The adapter between the Swift module's shape and the screens' contract (native.ts).
import type * as Capture from '@/features/progress/capture';

const mockRequireOptional = jest.fn();
jest.mock('expo', () => ({
  requireOptionalNativeModule: (name: string) => mockRequireOptional(name),
}));

// native.ts caches the handle, so each test loads a fresh copy of the module.
const load = (): typeof Capture => {
  let mod: typeof Capture | undefined;
  jest.isolateModules(() => {
    mod = jest.requireActual('@/features/progress/capture');
  });
  return mod!;
};

function fakeNative() {
  let emit: (l: unknown) => void = () => undefined;
  const native = {
    start: jest.fn(async () => undefined),
    stop: jest.fn(async () => undefined),
    capture: jest.fn(async () => ({ uri: 'file:///tmp/a.jpg', width: 3024, height: 4032, pitchDeg: 1, rollDeg: -2 })),
    analyzePhoto: jest.fn(async () => ({
      poses: [[[0.5, 0.2, 0.9]]], width: 3024, height: 4032, person: 120, background: 130, analyzeMs: 180,
    })),
    injectImages: jest.fn(async () => undefined),
    addListener: jest.fn((_event: string, listener: (l: unknown) => void) => {
      emit = listener;
      return { remove: jest.fn() };
    }),
  };
  return { native, emit: (l: unknown) => emit(l) };
}

describe('the BodyCapture native module', () => {
  beforeEach(() => mockRequireOptional.mockReset());

  it("is null in Expo Go, where custom native modules can't load", () => {
    mockRequireOptional.mockReturnValue(null);
    expect(load().bodyCapture()).toBeNull();
    expect(mockRequireOptional).toHaveBeenCalledWith('BodyCapture');
  });

  it('passes the camera calls through, with the tilt recorded at the shot', async () => {
    const { native } = fakeNative();
    mockRequireOptional.mockReturnValue(native);
    const module = load().bodyCapture()!;
    await module.start({ fps: 5 });
    expect(native.start).toHaveBeenCalledWith(5);
    await expect(module.capture()).resolves.toEqual(
      { uri: 'file:///tmp/a.jpg', width: 3024, height: 4032, pitchDeg: 1, rollDeg: -2 });
    await module.injectImages(['file:///a.jpg']);
    expect(native.injectImages).toHaveBeenCalledWith(['file:///a.jpg']);
    await module.stop();
    expect(native.stop).toHaveBeenCalled();
  });

  it('turns a native photo analysis into a checkable frame', async () => {
    const { native } = fakeNative();
    mockRequireOptional.mockReturnValue(native);
    const { bodyCapture, checkShot } = load();
    const analysis = await bodyCapture()!.analyzePhoto('file:///tmp/a.jpg');
    expect(native.analyzePhoto).toHaveBeenCalledWith('file:///tmp/a.jpg');
    expect(analysis).toEqual({ poses: [[[0.5, 0.2, 0.9]]], width: 3024, height: 4032,
                               light: { person: 120, background: 130 }, analyzeMs: 180 });
    // one landmark isn't a body: a malformed pose fails with a hint instead of crashing the rules
    expect(checkShot(analysis, { pitchDeg: 0 }, 'front')).toEqual({ reason: 'no_person', check: 'one_person' });
  });

  it('an analysis without light or with an error is still checkable', () => {
    const { toAnalysis, checkShot } = load();
    const empty = toAnalysis({ poses: [], width: 10, height: 10 });
    expect(empty.light).toBeUndefined();
    expect(checkShot(empty, {}, 'front')).toEqual({ reason: 'no_person', check: 'one_person' });
    const failed = toAnalysis({ poses: [], width: 10, height: 10, error: 'decode failed' });
    expect(failed.error).toBe('decode failed');
  });

  it('level events reach the listener as they are', () => {
    const { native, emit } = fakeNative();
    mockRequireOptional.mockReturnValue(native);
    const levels: unknown[] = [];
    load().bodyCapture()!.addLevelListener((l) => levels.push(l));
    expect(native.addListener).toHaveBeenCalledWith('onLevel', expect.any(Function));
    emit({ pitchDeg: 2, rollDeg: -1 });
    expect(levels).toEqual([{ pitchDeg: 2, rollDeg: -1 }]);
  });

  it('returns the same handle every call (safe in hook deps)', () => {
    mockRequireOptional.mockReturnValue(fakeNative().native);
    const { bodyCapture } = load();
    expect(bodyCapture()).not.toBeNull();
    expect(bodyCapture()).toBe(bodyCapture());
  });
});
