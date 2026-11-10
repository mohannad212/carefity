// Local device builds signed with a free Apple "Personal Team" (CAREFITY_IOS_TEAM=<team id>).
// A Personal Team can't hold the Push Notifications capability that expo-notifications adds, so
// the provisioning profile fails; we send no push yet (local notifications need no entitlement),
// so this drops aps-environment and sets the team. Without the variable it does nothing, so CI
// and store builds keep the entitlement.
const { withEntitlementsPlist, withXcodeProject } = require('expo/config-plugins');

module.exports = function withPersonalTeam(config) {
  const team = process.env.CAREFITY_IOS_TEAM;
  if (!team) return config;
  config = withEntitlementsPlist(config, (cfg) => {
    delete cfg.modResults['aps-environment'];
    return cfg;
  });
  return withXcodeProject(config, (cfg) => {
    const configs = cfg.modResults.pbxXCBuildConfigurationSection();
    for (const key of Object.keys(configs)) {
      const settings = configs[key].buildSettings;
      if (settings && settings.PRODUCT_BUNDLE_IDENTIFIER) settings.DEVELOPMENT_TEAM = team;
    }
    return cfg;
  });
};
