# The body-capture native module (prd/07 §4.2, B5): MediaPipe Pose Landmarker lite on the camera
# preview, plus the motion sensor. A local Expo module, autolinked from mobile/modules.
Pod::Spec.new do |s|
  s.name           = 'BodyCapture'
  s.version        = '1.0.0'
  s.summary        = 'Guided body check-in capture for Carefity'
  s.description    = 'Live pose landmarks, device tilt and light for the guided check-in camera.'
  s.license        = { type: 'Proprietary' }
  s.author         = 'Carefity'
  s.homepage       = 'https://github.com/mohannad212/carefity'
  s.platforms      = { ios: '15.1' }
  s.source         = { git: '' }
  s.static_framework = true

  s.dependency 'ExpoModulesCore'
  # Apache-2.0. 1.0.0 (2026-07-28); its MediaPipeTasksCommon dependency is a 368 MB archive.
  s.dependency 'MediaPipeTasksVision', '1.0.0'

  s.source_files = '*.{h,m,swift}'
  # The model isn't in git: scripts/fetch-model.sh downloads it and checks its sha256.
  s.resource_bundles = { 'BodyCaptureModels' => ['models/*.task'] }
  s.pod_target_xcconfig = { 'DEFINES_MODULE' => 'YES' }
end
