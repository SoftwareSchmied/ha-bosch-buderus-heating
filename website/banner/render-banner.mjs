// Render the README banner (docs/images/banner-light.png and
// banner-dark.png) from banner.html and the highlight icons in
// docs/assets/icons. Uses Playwright from the repository root
// (npm ci in the root, then: node website/banner/render-banner.mjs).
// The README names the six highlights in the alternative text of the banner.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const ICONS = path.join(ROOT, 'docs', 'assets', 'icons');
const OUT = process.argv[2] ? path.resolve(process.argv[2]) : path.join(ROOT, 'docs', 'images');

export const HIGHLIGHTS = JSON.parse(fs.readFileSync(path.join(HERE, 'highlights.json'), 'utf8'));

function card({ icon, title, text }) {
  // The icon's own colour is replaced by the theme's accent (CSS).
  const svg = fs
    .readFileSync(path.join(ICONS, icon + '.svg'), 'utf8')
    .trim()
    .replace(/^<svg[^>]*>/, (tag) => tag.replace(/\s(width|height|stroke)="[^"]*"/g, ''));
  const escape = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');
  return '  <div class="card">' + svg + '<b>' + escape(title) + '</b><span>' + escape(text) + '</span></div>';
}

const template = fs.readFileSync(path.join(HERE, 'banner.html'), 'utf8');
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 600 }, deviceScaleFactor: 1.25 });
  for (const theme of ['light', 'dark']) {
    const icon = pathToFileURL(path.join(ROOT, 'docs', 'assets', theme === 'dark' ? 'icon-dark.svg' : 'icon.svg')).href;
    const html = template
      .replace('{{THEME}}', theme)
      .replace('{{ICON}}', icon)
      .replace('{{CARDS}}', HIGHLIGHTS.map(card).join('\n'));
    const file = path.join(HERE, '.banner-' + theme + '.html');
    fs.writeFileSync(file, html);
    await page.goto(pathToFileURL(file).href);
    await page.screenshot({ path: path.join(OUT, 'banner-' + theme + '.png'), clip: { x: 0, y: 0, width: 1280, height: 600 } });
    fs.rmSync(file);
  }
} finally {
  await browser.close();
}
console.log('Wrote banner-light.png and banner-dark.png to ' + OUT);
