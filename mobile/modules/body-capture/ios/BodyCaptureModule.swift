// The `BodyCapture` Expo module (prd/07 B5 and §4.2): JavaScript's handle on CaptureController,
// plus the camera preview view. The contract it fills is src/features/progress/capture/native.ts.

import AVFoundation
import ExpoModulesCore

public class BodyCaptureModule: Module {
  public func definition() -> ModuleDefinition {
    Name("BodyCapture")

    Events("onLevel")

    OnCreate { [weak self] in
      CaptureController.shared.onLevel = { level in
        self?.sendEvent("onLevel", level)
      }
    }

    AsyncFunction("start") { (fps: Double) in
      try CaptureController.shared.start(fps: fps)
    }

    AsyncFunction("stop") {
      CaptureController.shared.stop()
    }

    AsyncFunction("capture") { (promise: Promise) in
      CaptureController.shared.capture { result in
        switch result {
        case .success(let photo): promise.resolve(photo)
        case .failure(let error): promise.reject("ERR_BODY_CAPTURE", error.localizedDescription)
        }
      }
    }

    AsyncFunction("analyzePhoto") { (uri: String, promise: Promise) in
      CaptureController.shared.analyze(uri) { result in promise.resolve(result) }
    }

    AsyncFunction("injectImages") { (uris: [String]) in
      CaptureController.shared.inject(uris)
    }

    View(BodyCapturePreview.self) {}
  }
}

/// The live camera preview, letterboxed (not cropped), so what the user sees is what the photo
/// frames.
public class BodyCapturePreview: ExpoView {
  private let preview = AVCaptureVideoPreviewLayer(session: CaptureController.shared.session)

  public required init(appContext: AppContext? = nil) {
    super.init(appContext: appContext)
    preview.videoGravity = .resizeAspect
    layer.addSublayer(preview)
  }

  public override func layoutSubviews() {
    super.layoutSubviews()
    preview.frame = bounds
  }
}
