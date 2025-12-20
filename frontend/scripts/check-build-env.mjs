import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

function linuxLibc() {
  const report = typeof process.report?.getReport === 'function'
    ? process.report.getReport()
    : undefined;
  return report?.header?.glibcVersionRuntime ? 'gnu' : 'musl';
}

function nativePackagesForCurrentPlatform() {
  const { platform, arch } = process;

  if (platform === 'linux' && arch === 'x64') {
    return {
      rollup: `@rollup/rollup-linux-x64-${linuxLibc()}`,
      esbuild: '@esbuild/linux-x64',
    };
  }
  if (platform === 'linux' && arch === 'arm64') {
    return {
      rollup: `@rollup/rollup-linux-arm64-${linuxLibc()}`,
      esbuild: '@esbuild/linux-arm64',
    };
  }
  if (platform === 'darwin' && (arch === 'x64' || arch === 'arm64')) {
    return {
      rollup: `@rollup/rollup-darwin-${arch}`,
      esbuild: `@esbuild/darwin-${arch}`,
    };
  }
  if (platform === 'win32' && (arch === 'x64' || arch === 'arm64' || arch === 'ia32')) {
    const rollupArch = arch === 'ia32' ? 'ia32' : arch;
    return {
      rollup: `@rollup/rollup-win32-${rollupArch}-msvc`,
      esbuild: `@esbuild/win32-${arch}`,
    };
  }

  return null;
}

const nativePackages = nativePackagesForCurrentPlatform();
if (!nativePackages) {
  console.log(`native dependency preflight skipped for ${process.platform}/${process.arch}`);
  process.exit(0);
}

const missing = [];
for (const [tool, packageName] of Object.entries(nativePackages)) {
  try {
    require.resolve(`${packageName}/package.json`);
  } catch {
    missing.push(`${tool}: ${packageName}`);
  }
}

if (missing.length > 0) {
  throw new Error(
    [
      `Missing platform-native build dependencies for ${process.platform}/${process.arch}:`,
      ...missing.map((item) => `- ${item}`),
      '',
      'Delete node_modules and reinstall from this operating system:',
      '  npm ci --include=optional --no-audit --no-fund',
      'Do not copy node_modules between Windows, Linux, macOS, or Docker images.',
    ].join('\n')
  );
}

console.log(
  `native dependency preflight passed: ${nativePackages.rollup}, ${nativePackages.esbuild}`
);
