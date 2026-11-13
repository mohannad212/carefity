// Adds a post_integrate hook to the generated Podfile that runs plugins/merge_sdk_ldflags.rb, so
// the per-SDK linker flags MediaPipe and Sentry both set survive `pod install` (see that file).
// post_integrate, not post_install: CocoaPods writes the aggregate xcconfigs after post_install.
const { withPodfile } = require('expo/config-plugins');

const MARKER = '# carefity: merge per-SDK OTHER_LDFLAGS';
const HOOK = [
  `  ${MARKER}`,
  '  post_integrate do |installer|',
  "    require File.join(__dir__, '..', 'plugins', 'merge_sdk_ldflags.rb')",
  '    carefity_merge_sdk_ldflags(installer)',
  '  end',
  '',
].join('\n');

module.exports = function withMergedPodLdflags(config) {
  return withPodfile(config, (cfg) => {
    const podfile = cfg.modResults.contents;
    if (podfile.includes(MARKER)) return cfg;
    const anchor = /^ {2}post_install do \|installer\|\n/m;
    if (!anchor.test(podfile)) throw new Error('withMergedPodLdflags: no post_install block in the Podfile');
    cfg.modResults.contents = podfile.replace(anchor, (m) => `${HOOK}${m}`);
    return cfg;
  });
};
