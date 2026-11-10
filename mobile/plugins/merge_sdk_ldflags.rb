# Called from the Podfile's post_integrate hook (added by plugins/withMergedPodLdflags.js).
#
# MediaPipeTasksCommon (body-capture) and RNSentry both set OTHER_LDFLAGS[sdk=iphoneos*] and
# OTHER_LDFLAGS[sdk=iphonesimulator*] in user_target_xcconfig. CocoaPods can't merge two values of
# one "singular" setting, warns, and drops BOTH, so MediaPipe's graph library (-force_load
# libMediaPipeTasksCommon_*_graph.a) and Sentry's iOS -force_load never reach the app's link line.
#
# This collects every pod's per-SDK flags into one variable per SDK and appends it to the
# unconditional OTHER_LDFLAGS line (a conditional OTHER_LDFLAGS[sdk=...] line in the same file
# would replace that line's -ObjC and -l flags, not add to them).
def carefity_merge_sdk_ldflags(installer)
  sdks = { 'iphoneos' => 'OTHER_LDFLAGS[sdk=iphoneos*]', 'iphonesimulator' => 'OTHER_LDFLAGS[sdk=iphonesimulator*]' }
  var = 'CAREFITY_POD_SDK_LDFLAGS'

  installer.aggregate_targets.each do |agg|
    merged = Hash.new { |h, k| h[k] = [] }
    agg.pod_targets.each do |pt|
      pt.specs.each do |spec|
        xc = spec.attributes_hash['user_target_xcconfig'] || {}
        sdks.each do |sdk, key|
          value = xc[key]
          merged[sdk] << value.gsub('$(inherited)', '').strip if value
        end
      end
    end
    next if merged.empty?

    agg.user_build_configurations.each_key do |cfg|
      path = agg.xcconfig_path(cfg)
      lines = File.read(path).lines.reject do |l|
        sdks.values.any? { |k| l.start_with?("#{k} =") } || l.start_with?("#{var}[")
      end
      lines = lines.map do |l|
        l.start_with?('OTHER_LDFLAGS =') && !l.include?("$(#{var})") ? "#{l.chomp} $(#{var})\n" : l
      end
      merged.each { |sdk, flags| lines << "#{var}[sdk=#{sdk}*] = #{flags.uniq.join(' ')}\n" }
      File.write(path, lines.join)
    end
    Pod::UI.puts "[carefity] merged per-SDK OTHER_LDFLAGS for #{agg.label}: #{merged.keys.join(', ')}"
  end
end
