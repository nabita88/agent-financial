import { access, readdir, readFile } from 'node:fs/promises';
import { constants } from 'node:fs';
import { resolve } from 'node:path';

const dist = resolve('dist');
const indexPath = resolve(dist, 'index.html');
await access(indexPath, constants.R_OK);
const html = await readFile(indexPath, 'utf8');
const assetMatches = [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((match) => match[1]);
if (assetMatches.length === 0) throw new Error('dist/index.html does not reference built assets');
for (const asset of assetMatches) await access(resolve(dist, `.${asset}`), constants.R_OK);
const files = await readdir(resolve(dist, 'assets'));
if (!files.some((name) => name.endsWith('.js'))) throw new Error('No JavaScript bundle was generated');
if (!files.some((name) => name.endsWith('.css'))) throw new Error('No CSS bundle was generated');
console.log(`dist verification passed: ${assetMatches.length} referenced assets, ${files.length} asset files`);
