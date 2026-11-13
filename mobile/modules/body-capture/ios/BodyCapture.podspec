# The body-capture native module (prd/07 B5 and §4.2): the camera, the motion sensor, and MediaPipe
# Pose Landmarker lite run once on each taken photo. A local Expo module, autolinked from mobile/modules.
Pod::Spec.new do |s|
  s.name           = 'BodyCapture'
  s.version        = '1.0.0'
  s.summary        = 'Body check-in capture and instant photo check for Carefity'
  s.description    = 'Device tilt while framing; pose landmarks and light for each taken check-in photo.'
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
