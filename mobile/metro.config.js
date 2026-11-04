// Metro's configuration. The web target bundles expo-sqlite's worker, which imports a .wasm file;
// Metro doesn't treat .wasm as an asset by default. (The web page also needs the COOP/COEP headers
// for expo-sqlite: Cross-Origin-Opener-Policy: same-origin, Cross-Origin-Embedder-Policy: require-corp.)
const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);
config.resolver.assetExts.push('wasm');

module.exports = config;
