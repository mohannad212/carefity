// The guided check-in camera's native half (prd/07 §4.2, B5). It only measures: the checks
// themselves are TypeScript (src/features/progress/capture/checks.ts), so the phone and the
// server judge every frame with the same rules.
//
// - The front camera (the phone stands 2-3 m away, facing the person, so they can see the
//   hints), upright, at the photo preset (3:4).
// - About 10 frames a second go to MediaPipe Pose Landmarker lite (video mode, up to 2 poses,
//   so a second person is reported rather than ignored). Late frames are dropped.
// - Each frame reports the landmarks (normalised), the device's pitch and roll from gravity
//   (0° when the phone stands upright), and the light: mean luminance of the person's box and of
//   the rest of the frame, from the camera buffer (BGRA, which MediaPipe requires).
// - `injectImages` runs the same analysis on image files instead of the camera, so a simulator
//   (which has no camera) runs the whole guided flow for E2E-7.

import AVFoundation
import CoreMotion
import ExpoModulesCore
import MediaPipeTasksVision
import UIKit

final class CameraNotAuthorizedException: Exception {
  override var reason: String { "Camera access hasn't been granted" }
}

final class NoCameraException: Exception {
  override var reason: String { "This device has no camera; use injectImages" }
}

final class ModelMissingException: Exception {
  override var reason: String { "The pose model isn't bundled (run modules/body-capture/scripts/fetch-model.sh)" }
}

/// Mean luminance on a coarse grid (0-255), enough for the §4.2 light rule.
struct LumaGrid {
  static let columns = 48
  static let rows = 64
  var cells: [Double]

  init(cells: [Double]) { self.cells = cells }

  /// From a camera buffer: 32-bit BGRA (what MediaPipe needs; luma = Rec. 601 weights) or the
  /// luminance (Y) plane of a bi-planar YCbCr buffer.
  init?(pixelBuffer: CVPixelBuffer) {
    CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
    defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
    let bgra = CVPixelBufferGetPixelFormatType(pixelBuffer) == kCVPixelFormatType_32BGRA
    let base: UnsafeMutableRawPointer?
    let width: Int, height: Int, stride: Int
    if bgra {
      base = CVPixelBufferGetBaseAddress(pixelBuffer)
      (width, height) = (CVPixelBufferGetWidth(pixelBuffer), CVPixelBufferGetHeight(pixelBuffer))
      stride = CVPixelBufferGetBytesPerRow(pixelBuffer)
    } else {
      guard CVPixelBufferGetPlaneCount(pixelBuffer) >= 1 else { return nil }
      base = CVPixelBufferGetBaseAddressOfPlane(pixelBuffer, 0)
      (width, height) = (CVPixelBufferGetWidthOfPlane(pixelBuffer, 0), CVPixelBufferGetHeightOfPlane(pixelBuffer, 0))
      stride = CVPixelBufferGetBytesPerRowOfPlane(pixelBuffer, 0)
    }
    guard let base, width > 0, height > 0 else { return nil }
    let bytes = base.assumingMemoryBound(to: UInt8.self)
    func luma(_ x: Int, _ y: Int) -> Double {
      if !bgra { return Double(bytes[y * stride + x]) }
      let p = y * stride + x * 4 // B, G, R, A
      return 0.114 * Double(bytes[p]) + 0.587 * Double(bytes[p + 1]) + 0.299 * Double(bytes[p + 2])
    }
    var cells = [Double](repeating: 0, count: Self.columns * Self.rows)
    for row in 0..<Self.rows {
      for column in 0..<Self.columns {
        // a 3 × 3 sample at the cell's centre
        let cx = (column * width + width / 2) / Self.columns
        let cy = (row * height + height / 2) / Self.rows
        var sum = 0.0
        for dy in -1...1 {
          for dx in -1...1 {
            sum += luma(min(max(cx + dx, 0), width - 1), min(max(cy + dy, 0), height - 1))
          }
        }
        cells[row * Self.columns + column] = sum / 9
      }
    }
    self.cells = cells
  }

  /// From a picture (the injected images), drawn into a small grey bitmap.
  init?(cgImage: CGImage) {
    var pixels = [UInt8](repeating: 0, count: Self.columns * Self.rows)
    let drawn: Bool = pixels.withUnsafeMutableBytes { buffer in
      guard let context = CGContext(
        data: buffer.baseAddress, width: Self.columns, height: Self.rows, bitsPerComponent: 8,
        bytesPerRow: Self.columns, space: CGColorSpaceCreateDeviceGray(),
        bitmapInfo: CGImageAlphaInfo.none.rawValue
      ) else { return false }
      context.interpolationQuality = .medium
      context.draw(cgImage, in: CGRect(x: 0, y: 0, width: Self.columns, height: Self.rows))
      return true
    }
    guard drawn else { return nil }
    // CoreGraphics' origin is bottom-left: flip so row 0 is the top of the picture
    var cells = [Double](repeating: 0, count: pixels.count)
    for row in 0..<Self.rows {
      for column in 0..<Self.columns {
        cells[row * Self.columns + column] = Double(pixels[(Self.rows - 1 - row) * Self.columns + column])
      }
    }
    self.cells = cells
  }

  /// (person, background): inside and outside a normalised box.
  func split(box: (Double, Double, Double, Double)) -> (Double, Double) {
    var inside = 0.0, insideCount = 0.0, outside = 0.0, outsideCount = 0.0
    for row in 0..<Self.rows {
      for column in 0..<Self.columns {
        let x = (Double(column) + 0.5) / Double(Self.columns)
        let y = (Double(row) + 0.5) / Double(Self.rows)
        let value = cells[row * Self.columns + column]
        if x >= box.0 && x <= box.2 && y >= box.1 && y <= box.3 {
          inside += value; insideCount += 1
        } else {
          outside += value; outsideCount += 1
        }
      }
    }
    let person = insideCount > 0 ? inside / insideCount : 0
    return (person, outsideCount > 0 ? outside / outsideCount : person)
  }
}

final class CaptureController: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
  static let shared = CaptureController()

  let session = AVCaptureSession()
  var onFrame: (([String: Any]) -> Void)?

  private let queue = DispatchQueue(label: "app.carefity.bodycapture")
  private let videoOutput = AVCaptureVideoDataOutput()
  private let photoOutput = AVCapturePhotoOutput()
  private let motion = CMMotionManager()
  private var videoLandmarker: PoseLandmarker?
  private var imageLandmarker: PoseLandmarker?
  private var configured = false
  private var minInterval: CFTimeInterval = 0.1
  private var lastFrameAt: CFTimeInterval = 0
  private var injecting = false
  private var photoDelegates: [PhotoDelegate] = []
  private var camera: AVCaptureDevice?
  /// Diagnostics for the capture lab: the last detect's duration and the camera's exposure.
  private var detectMs: Double = 0
  private var probe: [String: Any] = [:]
  // frame-rate counters (diagnostics): camera deliveries vs frames sent to JavaScript
  private var cameraFrames = 0, emittedFrames = 0
  private var rateWindowStart: CFTimeInterval = 0
  private var cameraFps = 0.0, emitFps = 0.0
  private var lastMeterAt: CFTimeInterval = 0

  // MARK: the model

  private func modelPath() throws -> String {
    let owner = Bundle(for: CaptureController.self)
    guard let bundleURL = owner.url(forResource: "BodyCaptureModels", withExtension: "bundle"),
          let models = Bundle(url: bundleURL),
          let path = models.path(forResource: "pose_landmarker_lite", ofType: "task")
    else { throw ModelMissingException() }
    return path
  }

  private func landmarker(_ mode: RunningMode) throws -> PoseLandmarker {
    let options = PoseLandmarkerOptions()
    options.baseOptions.modelAssetPath = try modelPath()
    options.runningMode = mode
    options.numPoses = 2
    return try PoseLandmarker(options: options)
  }

  // MARK: the camera

  func start(fps: Double) throws {
    guard AVCaptureDevice.authorizationStatus(for: .video) == .authorized else {
      throw CameraNotAuthorizedException()
    }
    minInterval = 1.0 / max(fps, 1)
    try queue.sync { try configureIfNeeded() }
    if motion.isDeviceMotionAvailable {
      motion.deviceMotionUpdateInterval = 0.1
      motion.startDeviceMotionUpdates()
    }
    queue.async { [session] in if !session.isRunning { session.startRunning() } }
  }

  func stop() {
    motion.stopDeviceMotionUpdates()
    if let camera, camera.exposureTargetBias != 0, (try? camera.lockForConfiguration()) != nil {
      camera.setExposureTargetBias(0)
      camera.unlockForConfiguration()
    }
    queue.async { [session] in if session.isRunning { session.stopRunning() } }
  }

  private func configureIfNeeded() throws {
    if configured { return }
    guard let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .front)
      ?? AVCaptureDevice.default(for: .video) else { throw NoCameraException() }
    camera = device
    videoLandmarker = try landmarker(.video)
    session.beginConfiguration()
    defer { session.commitConfiguration() }
    session.sessionPreset = .photo
    let input = try AVCaptureDeviceInput(device: device)
    if session.canAddInput(input) { session.addInput(input) }
    videoOutput.alwaysDiscardsLateVideoFrames = true
    videoOutput.videoSettings = [
      // MediaPipe's MPImage(sampleBuffer:) only takes 32-bit BGRA; YUV frames fail every detect
      kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    ]
    videoOutput.setSampleBufferDelegate(self, queue: queue)
    if session.canAddOutput(videoOutput) { session.addOutput(videoOutput) }
    if session.canAddOutput(photoOutput) { session.addOutput(photoOutput) }
    for output in [videoOutput as AVCaptureOutput, photoOutput] {
      if let connection = output.connection(with: .video) { upright(connection) }
    }
    configured = true
  }

  private func upright(_ connection: AVCaptureConnection) {
    if #available(iOS 17.0, *) {
      if connection.isVideoRotationAngleSupported(90) { connection.videoRotationAngle = 90 }
    } else if connection.isVideoOrientationSupported {
      connection.videoOrientation = .portrait
    }
  }

  func captureOutput(
    _ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection
  ) {
    let now = CACurrentMediaTime()
    cameraFrames += 1
    if now - rateWindowStart >= 1 {
      if rateWindowStart > 0 {
        cameraFps = Double(cameraFrames) / (now - rateWindowStart)
        emitFps = Double(emittedFrames) / (now - rateWindowStart)
      }
      (cameraFrames, emittedFrames, rateWindowStart) = (0, 0, now)
    }
    guard !injecting, now - lastFrameAt >= minInterval,
          let landmarker = videoLandmarker,
          let pixels = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
    lastFrameAt = now
    let stamp = Int(CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sampleBuffer)) * 1000)
    let (width, height) = (CVPixelBufferGetWidth(pixels), CVPixelBufferGetHeight(pixels))
    do {
      let image = try MPImage(sampleBuffer: sampleBuffer, orientation: .up)
      let began = CACurrentMediaTime()
      let result = try landmarker.detect(videoFrame: image, timestampInMilliseconds: stamp)
      detectMs = (CACurrentMediaTime() - began) * 1000
      let luma = LumaGrid(pixelBuffer: pixels)
      probe = Self.probe(pixels, luma)
      emit(result, width: width, height: height, luma: luma, mirrored: true)
    } catch {
      // still a frame (no poses), so the screen can say what went wrong instead of freezing
      onFrame?(["poses": [[[Double]]](), "width": width, "height": height, "mirrored": true,
                "error": String(describing: error)])
    }
  }

  /// Development probe: the buffer's pixel format, its centre pixel's raw bytes and the grid's range.
  private static func probe(_ pixels: CVPixelBuffer, _ luma: LumaGrid?) -> [String: Any] {
    let code = CVPixelBufferGetPixelFormatType(pixels)
    let fourcc = String((0..<4).map { Character(UnicodeScalar(UInt8((code >> (24 - $0 * 8)) & 0xff))) })
    var centre: [Int] = []
    CVPixelBufferLockBaseAddress(pixels, .readOnly)
    if CVPixelBufferGetPlaneCount(pixels) == 0, let base = CVPixelBufferGetBaseAddress(pixels) {
      let bytes = base.assumingMemoryBound(to: UInt8.self)
      let p = CVPixelBufferGetHeight(pixels) / 2 * CVPixelBufferGetBytesPerRow(pixels) + CVPixelBufferGetWidth(pixels) / 2 * 4
      centre = (0..<4).map { Int(bytes[p + $0]) }
    }
    CVPixelBufferUnlockBaseAddress(pixels, .readOnly)
    let cells = luma?.cells ?? []
    return [
      "format": fourcc, "centre": centre,
      "lumaMin": cells.min() ?? -1, "lumaMax": cells.max() ?? -1,
      "lumaMean": cells.isEmpty ? -1 : cells.reduce(0, +) / Double(cells.count),
    ]
  }

  // MARK: frames out

  private func emit(
    _ result: PoseLandmarkerResult, width: Int, height: Int, luma: LumaGrid?, mirrored: Bool
  ) {
    let poses: [[[Double]]] = result.landmarks.map { pose in
      pose.map { [Double($0.x), Double($0.y), Double($0.visibility?.floatValue ?? 0)] }
    }
    var payload: [String: Any] = [
      "poses": poses, "width": width, "height": height, "mirrored": mirrored,
    ]
    if let gravity = motion.deviceMotion?.gravity {
      // 0° when the phone stands upright in portrait: gravity points down its long edge
      payload["pitchDeg"] = atan2(gravity.z, -gravity.y) * 180 / .pi
      payload["rollDeg"] = atan2(gravity.x, -gravity.y) * 180 / .pi
    }
    var personLuma: Double?
    if let luma, let first = poses.first, !first.isEmpty {
      let (person, background) = luma.split(box: personBox(first))
      payload["person"] = person
      payload["background"] = background
      personLuma = person
    }
    if let luma, mirrored { meter(person: personLuma, frame: luma) }
    emittedFrames += 1
    if let camera {
      payload["diag"] = [
        "detectMs": detectMs,
        "iso": Double(camera.iso),
        "exposureMs": CMTimeGetSeconds(camera.exposureDuration) * 1000,
        "bias": Double(camera.exposureTargetBias),
        "lowLight": camera.isLowLightBoostEnabled,
        "cameraFps": cameraFps, "emitFps": emitFps,
      ].merging(probe) { a, _ in a } as [String: Any]
    }
    onFrame?(payload)
  }

  /// Exposure for the person, not the room. A propped-up phone leans back and sees the ceiling
  /// lamp, and the camera's own metering then exposes for the lamp: the person reads ~4/255 in a
  /// lit room. The camera keeps its continuous auto-exposure; this nudges its target bias (at most
  /// 1 EV every half second, with a ¼ EV dead band) until the person's box reads about 110/255,
  /// from the same luminance the §4.2 light rule uses. Provisional: tuned on one iPhone 12.
  static let meterTarget = 110.0

  private func meter(person: Double?, frame luma: LumaGrid) {
    guard let camera else { return }
    let now = CACurrentMediaTime()
    guard now - lastMeterAt >= 0.5 else { return }
    lastMeterAt = now
    let measured = person ?? (luma.cells.reduce(0, +) / Double(max(luma.cells.count, 1)))
    let delta = log2(Self.meterTarget / max(measured, 1)) // EV
    guard abs(delta) > 0.25 else { return }
    let step = Float(min(max(delta, -1), 1))
    let bias = min(max(camera.exposureTargetBias + step, camera.minExposureTargetBias),
                   camera.maxExposureTargetBias)
    guard bias != camera.exposureTargetBias, (try? camera.lockForConfiguration()) != nil else { return }
    camera.setExposureTargetBias(bias)
    camera.unlockForConfiguration()
  }

  /// The same box as the server's pose.py: the landmarks' extent, padded 10 % across, 5 % down.
  private func personBox(_ pose: [[Double]]) -> (Double, Double, Double, Double) {
    let xs = pose.map { $0[0] }, ys = pose.map { $0[1] }
    let (x0, x1, y0, y1) = (xs.min()!, xs.max()!, ys.min()!, ys.max()!)
    let padX = (x1 - x0) * 0.1, padY = (y1 - y0) * 0.05
    return (max(x0 - padX, 0), max(y0 - padY, 0), min(x1 + padX, 1), min(y1 + padY, 1))
  }

  // MARK: the photo

  func capture(_ done: @escaping (Result<[String: Any], Error>) -> Void) {
    guard session.isRunning else { done(.failure(NoCameraException())); return }
    let settings = AVCapturePhotoSettings(format: [AVVideoCodecKey: AVVideoCodecType.jpeg])
    var delegate: PhotoDelegate!
    delegate = PhotoDelegate { [weak self] result in
      self?.queue.async { self?.photoDelegates.removeAll { $0 === delegate } }
      done(result)
    }
    queue.async { [self] in
      photoDelegates.append(delegate)
      photoOutput.capturePhoto(with: settings, delegate: delegate)
    }
  }

  // MARK: image injection (E2E-7, preview builds)

  func inject(_ uris: [String]) throws {
    if imageLandmarker == nil { imageLandmarker = try landmarker(.image) }
    guard let landmarker = imageLandmarker else { return }
    queue.sync { injecting = true }
    defer { queue.sync { injecting = false } }
    for uri in uris {
      let path = URL(string: uri)?.path ?? uri
      guard let picture = UIImage(contentsOfFile: path), let cgImage = picture.cgImage else { continue }
      let result = try landmarker.detect(image: try MPImage(uiImage: picture))
      emit(result, width: cgImage.width, height: cgImage.height, luma: LumaGrid(cgImage: cgImage),
           mirrored: false)
    }
  }
}

final class PhotoDelegate: NSObject, AVCapturePhotoCaptureDelegate {
  private let done: (Result<[String: Any], Error>) -> Void

  init(done: @escaping (Result<[String: Any], Error>) -> Void) { self.done = done }

  func photoOutput(_ output: AVCapturePhotoOutput, didFinishProcessingPhoto photo: AVCapturePhoto, error: Error?) {
    if let error { done(.failure(error)); return }
    guard let data = photo.fileDataRepresentation() else {
      done(.failure(NoCameraException())); return
    }
    let url = FileManager.default.temporaryDirectory
      .appendingPathComponent("checkin-\(UUID().uuidString).jpg")
    do {
      try data.write(to: url)
      let size = UIImage(data: data)?.size ?? .zero
      done(.success(["uri": url.absoluteString, "width": Int(size.width), "height": Int(size.height)]))
    } catch {
      done(.failure(error))
    }
  }
}
