const { execFileSync } = require('node:child_process');
const path = require('node:path');

/**
 * electron-builder afterSign hook.
 *
 * Developer ID signing is handled by electron-builder when CSC_LINK (or a
 * matching keychain identity) is present. Notarization then uses Apple's
 * standard environment variables. Local development deliberately remains
 * ad-hoc signed when those credentials are absent.
 */
exports.default = async function notarize(context) {
  if (context.electronPlatformName !== 'darwin') return;

  const { APPLE_ID, APPLE_APP_SPECIFIC_PASSWORD, APPLE_TEAM_ID } = process.env;
  if (!APPLE_ID || !APPLE_APP_SPECIFIC_PASSWORD || !APPLE_TEAM_ID) {
    console.log('[notarize] Apple credentials absent; producing local signed build');
    return;
  }

  const appPath = path.join(context.appOutDir, `${context.packager.appInfo.productFilename}.app`);
  console.log(`[notarize] submitting ${appPath}`);
  execFileSync(
    'xcrun',
    [
      'notarytool',
      'submit',
      appPath,
      '--apple-id',
      APPLE_ID,
      '--password',
      APPLE_APP_SPECIFIC_PASSWORD,
      '--team-id',
      APPLE_TEAM_ID,
      '--wait',
    ],
    { stdio: 'inherit' },
  );
  execFileSync('xcrun', ['stapler', 'staple', appPath], { stdio: 'inherit' });
};
