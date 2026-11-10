// The adapter between the Swift module's shape and the screens' contract (native.ts).
const mockRequireOptional = jest.fn();
jest.mock('expo', () => ({
  requireOptionalNativeModule: (name: string) => mockRequireOptional(name),
}));

import { bodyCapture, evaluate, toFrame } from '@/features/progress/capture';

describe('the BodyCapture native module', () => {
  beforeEach(() => mockRequireOptional.mockReset());

  it('is null in Expo Go, where custom native modules can\'t load', () => {
    mockRequireOptional.mockReturnValue(null);
    expect(bodyCapture()).toBeNull();
    expect(mockRequireOptional).toHaveBeenCalledWith('BodyCapture');
  });

  it('passes calls through and turns native frames into checkable frames', async () => {
    let emit: (f: unknown) => void = () => undefined;
    const native = {
      start: jest.fn(async () => undefined), stop: jest.fn(async () => undefined),
      capture: jest.fn(async () => ({ uri: 'file:///tmp/a.jpg', width: 3024, height: 4032 })),
      injectImages: jest.fn(async () => undefined),
      addListener: jest.fn((_event: string, listener: (f: unknown) => void) => {
        emit = listener;
        return { remove: jest.fn() };
      }),
    };
    mockRequireOptional.mockReturnValue(native);
    const module = bodyCapture()!;
    await module.start({ fps: 10 });
    expect(native.start).toHaveBeenCalledWith(10);
    await expect(module.capture()).resolves.toEqual({ uri: 'file:///tmp/a.jpg', width: 3024, height: 4032 });
    await module.injectImages(['file:///a.jpg']);
    expect(native.injectImages).toHaveBeenCalledWith(['file:///a.jpg']);

    const frames: unknown[] = [];
    module.addFrameListener((f) => frames.push(f));
    expect(native.addListener).toHaveBeenCalledWith('onFrame', expect.any(Function));
    emit({ poses: [], width: 1080, height: 1440, mirrored: true, pitchDeg: 1, rollDeg: -2,
           person: 120, background: 130 });
    expect(frames).toEqual([{ poses: [], width: 1080, height: 1440, mirrored: true, pitchDeg: 1,
                              rollDeg: -2, light: { person: 120, background: 130 } }]);
  });

  it('a frame without light (no pose found) is still checkable', () => {
    const frame = toFrame({ poses: [], width: 10, height: 10, mirrored: false });
    expect(frame.light).toBeUndefined();
    expect(evaluate(frame, 'front')).toEqual({ reason: 'no_person', check: 'one_person' });
  });
});

test('bodyCapture returns the same handle every call (safe in hook deps)', () => {
  mockRequireOptional.mockReturnValue({
    start: jest.fn(), stop: jest.fn(), capture: jest.fn(), injectImages: jest.fn(), addListener: jest.fn(),
  });
  expect(bodyCapture()).not.toBeNull();
  expect(bodyCapture()).toBe(bodyCapture());
});
