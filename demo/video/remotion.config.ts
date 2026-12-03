/**
 * Note: When using the Node.JS APIs, the config file
 * doesn't apply. Instead, pass options directly to the APIs.
 *
 * All configuration options: https://remotion.dev/docs/config
 */

import { Config } from "@remotion/cli/config";

Config.setRspack(true);
Config.setVideoImageFormat("jpeg");
Config.setOverwriteOutput(true);
Config.setDefaultPremountInSeconds(2);

// On this Mac (macOS 26), Remotion's bundled chrome-headless-shell crashes at
// start ("icudtl.dat not found in bundle" in its GPU process). Render with the
// installed Google Chrome when it is there.
import { existsSync } from "node:fs";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
if (existsSync(CHROME)) {
  Config.setBrowserExecutable(CHROME);
  Config.setChromeMode("chrome-for-testing");
}
