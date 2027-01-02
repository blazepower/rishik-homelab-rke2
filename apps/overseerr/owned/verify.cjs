const assert = require('node:assert/strict');
const { createRequire } = require('node:module');
const { join } = require('node:path');

const root = process.argv[2] || '/';
const npm = join(root, 'usr/local/lib/node_modules/npm/node_modules');
const pnpm = join(root, 'app/node_modules/.pnpm');
const appPackage = join(pnpm, 'cross-spawn@7.0.6/node_modules/cross-spawn');

for (const [consumer, expected] of [
  [join(npm, 'foreground-child'), join(npm, 'cross-spawn')],
  [join(pnpm, 'execa@5.1.1/node_modules/execa'), appPackage],
  [join(pnpm, 'foreground-child@3.2.1/node_modules/foreground-child'), appPackage],
]) {
  const load = createRequire(join(consumer, 'package.json'));
  assert.equal(load.resolve('cross-spawn'), join(expected, 'index.js'));
  assert.equal(load('cross-spawn/package.json').version, '7.1.2');
  const dependency = createRequire(load.resolve('cross-spawn'));
  assert.equal(dependency('which/package.json').version, '2.0.2');
  const child = load('cross-spawn').sync(process.execPath, ['-p', 'process.version'], {
    encoding: 'utf8',
    timeout: 5000,
  });
  assert.equal(child.status, 0, child.stderr);
  assert.equal(child.stdout.trim(), 'v22.23.5');
  console.log(`${consumer}: cross-spawn 7.1.2 OK`);
}
