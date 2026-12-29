// Check the built site (dist/) after `astro build`: every page of pages.json
// exists in English and German, its sidebar lists it as the current page, and
// a page with "component" shows that component. Run by `npm run build`.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DIST = path.join(SITE_DIR, 'dist');
const CONFIG = JSON.parse(fs.readFileSync(path.join(SITE_DIR, 'pages.json'), 'utf8'));
const BASE = CONFIG.base.replace(/\/$/, '');
const LANGS = ['en', 'de'];

const problems = [];
let checked = 0;
for (const group of CONFIG.groups) {
  for (const page of group.pages) {
    for (const lang of LANGS) {
      const prefix = lang === 'en' ? '' : lang + '/';
      const file = path.join(DIST, prefix, page.slug, 'index.html');
      const key = lang + ':' + page.slug;
      if (!fs.existsSync(file)) {
        problems.push(key + ': not built');
        continue;
      }
      checked++;
      const html = fs.readFileSync(file, 'utf8');
      const href = BASE + '/' + prefix + page.slug + '/';
      // The sidebar link of the page itself, marked as the current page.
      const links = [...html.matchAll(/<a\b[^>]*>/g)].map((match) => match[0]);
      const current = links.some((tag) => tag.includes('href="' + href + '"') && tag.includes('aria-current="page"'));
      if (!current) problems.push(key + ': the sidebar does not list it as the current page');
      if (page.component && !html.includes('data-component="' + page.component + '"')) {
        problems.push(key + ': the component ' + page.component + ' is missing');
      }
    }
  }
}

if (problems.length) {
  console.error(problems.map((p) => '  - ' + p).join('\n'));
  console.error(problems.length + ' problem(s) in the built site.');
  process.exit(1);
}
console.log('Checked ' + checked + ' built pages and their sidebar.');
