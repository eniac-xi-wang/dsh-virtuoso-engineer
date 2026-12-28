#!/usr/bin/env node
/**
 * Build dsh-plugin/client.js wrapped for DeepSeek Harness's window.__ModuleLoader__.
 *
 * Bundles @novnc/novnc into the single client.js output while keeping DSH's shared
 * React modules external so there are zero runtime node_modules dependencies.
 */

import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const pluginDir = join(root, 'dsh-plugin');
const buildToolsDir = process.env.VH_BUILD_TOOLS || '/tmp/vh-build-tools';

const esbuild = await import(join(buildToolsDir, 'node_modules/esbuild/lib/main.js'));

const cssText = readFileSync(join(pluginDir, 'client-src/styles.css'), 'utf8');

const noTopLevelAwaitPlugin = {
  name: 'novnc-sync-init',
  setup(build) {
    build.onLoad({ filter: /@novnc[/\\]novnc[/\\]core[/\\]util[/\\]browser\.js$/ }, (args) => {
      const contents = readFileSync(args.path, 'utf8').replace(
        'supportsWebCodecsH264Decode = await _checkWebCodecsH264DecodeSupport();',
        'supportsWebCodecsH264Decode = false; _checkWebCodecsH264DecodeSupport().then((v) => { supportsWebCodecsH264Decode = v; }).catch(() => {});',
      );
      return { contents, loader: 'js' };
    });
  },
};

const result = await esbuild.build({
  entryPoints: [join(pluginDir, 'client-src/index.jsx')],
  bundle: true,
  write: false,
  format: 'cjs',
  platform: 'browser',
  target: ['es2022'],
  jsx: 'automatic',
  minify: true,
  nodePaths: [join(buildToolsDir, 'node_modules')],
  external: ['react', 'react/jsx-runtime', 'react-dom'],
  plugins: [noTopLevelAwaitPlugin],
});

const body = result.outputFiles[0].text;
const wrapped =
  `window.__ModuleLoader__.load({` +
  `id:${JSON.stringify('@local/virtuoso-harness')},` +
  `factory:function(require){` +
  `var module={exports:{}};var exports=module.exports;` +
  `Object.defineProperty(exports,Symbol.toStringTag,{value:"Module"});\n` +
  body +
  `\nreturn module.exports;},` +
  `meta:function(){return {stylesheets:{"client-src/styles.css":{text:function(){return ${JSON.stringify(cssText)};}}}};}` +
  `});\n`;

const outPath = join(pluginDir, 'client.js');
writeFileSync(outPath, wrapped, 'utf8');
console.log(`Built ${outPath} (${wrapped.length} bytes)`);
