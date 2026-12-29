// Build the pages of the documentation site from the files in docs/.
//
// The texts stay in docs/ (one source; GitHub shows them as they are). This
// script reads website/pages.json, takes each page from its source files or
// from the parts of a file marked with <!-- site:NAME -->, and writes it with
// the front matter Starlight needs into src/content/docs/. Links between the
// files become links between the pages; links to files that are not on the
// site lead to GitHub. Run with --check to only report problems.
//
// A page with "component" (pages.json) is written as index.mdx: the line
// <!-- component --> of its source becomes the Astro component of that name
// from src/components/ (the text around it stays the version without
// JavaScript, which GitHub shows as it is).

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import GithubSlugger from 'github-slugger';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE_DIR = path.resolve(HERE, '..');
const ROOT = path.resolve(SITE_DIR, '..');
const DOCS = path.join(ROOT, 'docs');
const CONTENT = path.join(SITE_DIR, 'src', 'content', 'docs');
const LANDING = path.join(SITE_DIR, 'src', 'landing');
const PUBLIC_IMAGES = path.join(SITE_DIR, 'public', 'docs-images');
const CONFIG = JSON.parse(fs.readFileSync(path.join(SITE_DIR, 'pages.json'), 'utf8'));
const BASE = CONFIG.base.replace(/\/$/, '');
const REPO = CONFIG.repository;
const BRANCH = CONFIG.branch;
const LANGS = ['en', 'de'];
const CHECK_ONLY = process.argv.includes('--check');
// --draft: leave out pages whose sources are missing (Starlight then shows
// the English page); only for work in progress, never in CI.
const DRAFT = process.argv.includes('--draft');

const MARKER = /^<!--\s*site:([\w-]+)\s*-->\s*$/;
// Where a page with "component" shows its component.
const COMPONENT_MARK = /^<!--\s*component\s*-->\s*$/;
const COMPONENTS = path.join(SITE_DIR, 'src', 'components');
const FENCE = /^\s*(\x60{3,}|~{3,})/;
const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const ALERTS = { NOTE: 'note', TIP: 'tip', IMPORTANT: 'note', WARNING: 'caution', CAUTION: 'danger' };
const ALERT_TITLES = {
  en: { IMPORTANT: 'Important' },
  de: { IMPORTANT: 'Wichtig' },
};

const problems = [];
const problem = (message) => problems.push(message);

// ---------------------------------------------------------------------------
// Source files and their parts

const fileCache = new Map();

function readDoc(file) {
  if (!fileCache.has(file)) {
    const full = path.join(DOCS, file);
    if (!fs.existsSync(full)) {
      problem('missing source docs/' + file);
      fileCache.set(file, null);
    } else {
      fileCache.set(file, parseDoc(file, fs.readFileSync(full, 'utf8').replace(/\r\n/g, '\n')));
    }
  }
  return fileCache.get(file);
}

/** Lines outside code blocks, with a flag per line. */
function codeFlags(lines) {
  const flags = [];
  let fence = null;
  for (const line of lines) {
    const match = line.match(FENCE);
    if (fence) {
      flags.push(true);
      if (match && match[1][0] === fence[0] && match[1].length >= fence.length && line.trim() === match[1]) fence = null;
    } else if (match) {
      fence = match[1];
      flags.push(true);
    } else {
      flags.push(false);
    }
  }
  return flags;
}

/** The text of a heading as GitHub slugs it: code spans keep their
 * underscores (`hvac_action`), emphasis markers outside them go. */
function plainHeading(text) {
  return text
    .replace(/<[^>]+>/g, '')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .split(/(\x60[^\x60]*\x60)/)
    .map((piece) =>
      piece.length > 1 && piece.startsWith('\x60') && piece.endsWith('\x60')
        ? piece.slice(1, -1)
        : piece.replace(/\*+/g, '').replace(/(^|[^\p{L}\p{N}])_+|_+(?=[^\p{L}\p{N}]|$)/gu, '$1'),
    )
    .join('');
}

/** Anchors GitHub gives the headings and <a id> of these lines. */
function anchorsOf(lines, flags) {
  const slugger = new GithubSlugger();
  const anchors = new Set();
  lines.forEach((line, index) => {
    if (flags[index]) return;
    const heading = line.match(HEADING);
    if (heading) anchors.add(slugger.slug(plainHeading(heading[2])));
    for (const id of line.matchAll(/<a\s+(?:id|name)="([^"]+)"/g)) anchors.add(id[1]);
  });
  return anchors;
}

function parseDoc(file, text) {
  const lines = text.split('\n');
  const flags = codeFlags(lines);
  const parts = new Map();
  let current = null;
  lines.forEach((line, index) => {
    const marker = !flags[index] && line.match(MARKER);
    if (marker) {
      current = marker[1] === 'end' ? null : marker[1];
      if (current) {
        if (parts.has(current)) problem('docs/' + file + ': part "' + current + '" marked twice');
        parts.set(current, { start: index + 1, end: lines.length });
      }
      for (const [name, part] of parts) if (name !== current && part.end === lines.length && part.start <= index) part.end = index;
    }
  });
  const fileAnchors = anchorsOf(lines, flags);
  const partAnchors = new Map();
  for (const [name, part] of parts) {
    partAnchors.set(name, anchorsOf(lines.slice(part.start, part.end), flags.slice(part.start, part.end)));
  }
  return { file, lines, flags, parts, fileAnchors, partAnchors };
}

// ---------------------------------------------------------------------------
// Pages

const pages = [];
for (const group of CONFIG.groups) {
  for (const page of group.pages) {
    for (const lang of LANGS) {
      if (!page[lang]) {
        problem(page.slug + ': no ' + lang + ' version');
        continue;
      }
      if (DRAFT && page[lang].sources.some((s) => !fs.existsSync(path.join(DOCS, s.file)) || (s.parts && s.parts.some((n) => !fs.readFileSync(path.join(DOCS, s.file), 'utf8').includes('<!-- site:' + n + ' -->'))))) {
        console.warn('draft: leaving out ' + lang + ':' + page.slug);
        continue;
      }
      pages.push({ slug: page.slug, lang, group, entry: page[lang], page });
    }
  }
}

const ON_GITHUB = Symbol('on GitHub');

/** Which page shows a file (and anchor): per language. */
function locate(file, anchor, lang) {
  const candidates = [];
  for (const page of pages) {
    for (const source of page.entry.sources) {
      if (source.file !== file) continue;
      const doc = readDoc(file);
      if (!doc) continue;
      const parts = source.parts ?? null;
      let has;
      if (anchor) {
        has = parts ? parts.some((name) => doc.partAnchors.get(name)?.has(anchor)) : doc.fileAnchors.has(anchor);
      }
      candidates.push({ page, whole: !parts, has });
    }
  }
  if (!candidates.length) return null;
  // A section of the file that no page shows: the link leads to GitHub.
  if (anchor && !candidates.some((c) => c.has) && readDoc(file)?.fileAnchors.has(anchor)) return ON_GITHUB;
  const pick =
    (anchor && candidates.find((c) => c.has && c.page.lang === lang)) ||
    (anchor && candidates.find((c) => c.has)) ||
    candidates.find((c) => c.whole && c.page.lang === lang) ||
    candidates.find((c) => c.page.lang === lang) ||
    candidates[0];
  return pick.page.slug;
}

function pageUrl(slug, lang) {
  const prefix = lang === 'en' ? '' : '/' + lang;
  return BASE + prefix + '/' + (slug ? slug + '/' : '');
}

const githubBlob = (repoPath) => REPO + '/blob/' + BRANCH + '/' + repoPath;

const imageCopies = new Map();

function rewriteTarget(target, fromFile, lang, renderedAnchors) {
  if (!target || /^[a-z][a-z0-9+.-]*:/i.test(target) || target.startsWith('//')) return target;
  const [rawPath, rawAnchor] = target.split('#');
  const anchor = rawAnchor ? decodeURIComponent(rawAnchor) : '';
  if (!rawPath) {
    // An anchor of the same file: maybe on another page now.
    if (anchor && !readDoc(fromFile)?.fileAnchors.has(anchor)) problem('docs/' + fromFile + ': anchor not in the file (GitHub): ' + target);
    const slug = locate(fromFile, anchor, lang);
    if (!slug) return target;
    if (slug === ON_GITHUB) return githubBlob('docs/' + fromFile) + '#' + anchor;
    return withAnchor(slug, anchor, lang, renderedAnchors, fromFile, target);
  }
  const resolved = path.posix.normalize(path.posix.join(path.posix.dirname('docs/' + fromFile), decodeURI(rawPath)));
  if (resolved.startsWith('docs/')) {
    const docFile = resolved.slice(5);
    if (/\.(png|jpe?g|gif|svg|webp)$/i.test(docFile)) {
      const full = path.join(DOCS, docFile);
      if (!fs.existsSync(full)) {
        problem('docs/' + fromFile + ': missing image ' + resolved);
        return target;
      }
      imageCopies.set(docFile, full);
      return BASE + '/docs-images/' + docFile;
    }
    if (docFile.endsWith('.md')) {
      const target_doc = anchor && fs.existsSync(path.join(DOCS, docFile)) ? readDoc(docFile) : null;
      if (target_doc && !target_doc.fileAnchors.has(anchor)) problem('docs/' + fromFile + ': anchor not in docs/' + docFile + ' (GitHub): ' + target);
      const slug = locate(docFile, anchor, lang);
      if (slug === ON_GITHUB) return githubBlob('docs/' + docFile) + '#' + anchor;
      if (slug !== null) return withAnchor(slug, anchor, lang, renderedAnchors, fromFile, target);
      if (!fs.existsSync(path.join(DOCS, docFile))) problem('docs/' + fromFile + ': link to missing ' + resolved);
    }
  }
  if (resolved.startsWith('..')) return target;
  const exists = fs.existsSync(path.join(ROOT, resolved));
  if (!exists) problem('docs/' + fromFile + ': link to missing ' + resolved);
  const isDir = exists && fs.statSync(path.join(ROOT, resolved)).isDirectory();
  return REPO + (isDir ? '/tree/' : '/blob/') + BRANCH + '/' + resolved + (anchor ? '#' + anchor : '');
}

function withAnchor(slug, anchor, lang, renderedAnchors, fromFile, target) {
  const url = pageUrl(slug, lang);
  if (!anchor) return url;
  const known = renderedAnchors(slug, lang);
  if (known && known.has(anchor)) return url + '#' + anchor;
  if (titleAnchors.get(lang + ':' + slug)?.has(anchor)) return url;
  // A link to a section the page of this language does not show (for example
  // a German text pointing at an English heading) would only reach the page.
  problem('docs/' + fromFile + ' (' + lang + '): anchor not on the ' + lang + ' page ' + slug + ': ' + target);
  return url;
}

// ---------------------------------------------------------------------------
// Markdown transformation

function extract(source, lang, dropped = []) {
  const doc = readDoc(source.file);
  if (!doc) return [];
  let lines;
  let flags;
  if (source.parts) {
    lines = [];
    flags = [];
    for (const name of source.parts) {
      const part = doc.parts.get(name);
      if (!part) {
        problem('docs/' + source.file + ': no part "' + name + '"');
        continue;
      }
      lines.push(...doc.lines.slice(part.start, part.end), '');
      flags.push(...doc.flags.slice(part.start, part.end), false);
    }
  } else {
    const start = doc.parts.size ? null : 0;
    if (start === null) problem('docs/' + source.file + ': has parts; name the parts');
    lines = doc.lines.slice();
    flags = doc.flags.slice();
  }
  // Leave out the markers inside a whole file and leading blank lines.
  const keep = lines.map((line, i) => flags[i] || !MARKER.test(line));
  lines = lines.filter((_, i) => keep[i]);
  flags = flags.filter((_, i) => keep[i]);
  while (lines.length && !lines[0].trim()) {
    lines.shift();
    flags.shift();
  }
  if (source.dropHeading !== false && lines.length && !flags[0] && HEADING.test(lines[0])) {
    // The page title replaces this heading; a link to it reaches the page.
    dropped.push(new GithubSlugger().slug(plainHeading(lines[0].match(HEADING)[2])));
    lines.shift();
    flags.shift();
  }
  // The highest heading becomes a second-level one (the title is the first).
  let top = 7;
  lines.forEach((line, i) => {
    const heading = !flags[i] && line.match(HEADING);
    if (heading) top = Math.min(top, heading[1].length);
  });
  const shift = top < 7 ? top - 2 : 0;
  if (shift !== 0) {
    lines = lines.map((line, i) => {
      const heading = !flags[i] && line.match(/^(#{1,6})(\s.*)$/);
      if (!heading) return line;
      const level = Math.min(6, Math.max(2, heading[1].length - shift));
      return '#'.repeat(level) + heading[2];
    });
  }
  return lines.map((line, i) => ({ line, code: flags[i], file: source.file }));
}

function convertAlerts(items, lang) {
  const out = [];
  for (let i = 0; i < items.length; i++) {
    const { line, code } = items[i];
    const alert = !code && line.match(/^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$/);
    if (!alert) {
      out.push(items[i]);
      continue;
    }
    const kind = ALERTS[alert[1]];
    const title = ALERT_TITLES[lang][alert[1]];
    out.push({ ...items[i], line: ':::' + kind + (title ? '[' + title + ']' : '') });
    i++;
    while (i < items.length && !items[i].code && /^>/.test(items[i].line)) {
      out.push({ ...items[i], line: items[i].line.replace(/^>\s?/, '') });
      i++;
    }
    i--;
    out.push({ ...items[i], line: ':::' });
    out.push({ ...items[i], line: '' });
  }
  return out;
}

function rewriteLinks(items, lang, renderedAnchors) {
  return items.map((item) => {
    if (item.code) return item;
    const map = (target) => rewriteTarget(target, item.file, lang, renderedAnchors);
    let line = item.line
      // [text](target "title") and images
      .replace(/(\]\()(<[^>]*>|[^)\s]+)((?:\s+"[^"]*")?\))/g, (_, open, target, close) => {
        const bare = target.startsWith('<') ? target.slice(1, -1) : target;
        return open + map(bare) + close;
      })
      // reference definitions: [name]: target
      .replace(/^(\s*\[[^\]]+\]:\s+)(\S+)/, (_, open, target) => open + map(target))
      // HTML attributes
      .replace(/\b(href|src)="([^"]+)"/g, (_, attr, target) => attr + '="' + map(target) + '"');
    return { ...item, line };
  });
}

/** A page with a component is .mdx; every other page is .md, where
 * characters MDX would read differently are not an issue. */
function yamlString(value) {
  return JSON.stringify(value);
}

function newestCommit(files) {
  try {
    const out = execFileSync('git', ['log', '-1', '--format=%cI', '--', ...files.map((f) => 'docs/' + f)], {
      cwd: ROOT,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    return out || null;
  } catch {
    return null;
  }
}

// First pass: the anchors each page will have (for links into it).
const rendered = new Map();
const titleAnchors = new Map();
const bodies = new Map();
for (const page of pages) {
  let items = [];
  const dropped = [];
  for (const source of page.entry.sources) items.push(...extract(source, page.lang, dropped), { line: '', code: false, file: source.file });
  items = convertAlerts(items, page.lang);
  bodies.set(page, items);
  const lines = items.map((item) => item.line);
  rendered.set(page.lang + ':' + page.slug, anchorsOf(lines, items.map((item) => item.code)));
  titleAnchors.set(page.lang + ':' + page.slug, new Set(dropped));
}
const renderedAnchors = (slug, lang) => rendered.get(lang + ':' + slug);

// Second pass: links and output.
if (!CHECK_ONLY) {
  fs.rmSync(CONTENT, { recursive: true, force: true });
  fs.rmSync(PUBLIC_IMAGES, { recursive: true, force: true });
  fs.mkdirSync(CONTENT, { recursive: true });
}
const seen = new Set();
for (const page of pages) {
  const key = page.lang + ':' + page.slug;
  if (seen.has(key)) problem('slug used twice: ' + key);
  seen.add(key);
  const items = rewriteLinks(bodies.get(page), page.lang, renderedAnchors);
  const files = page.entry.sources.map((source) => source.file);
  const front = ['---', 'title: ' + yamlString(page.entry.title)];
  if (page.entry.description) front.push('description: ' + yamlString(page.entry.description));
  else problem(key + ': no description');
  front.push('editUrl: ' + yamlString(REPO + '/edit/' + BRANCH + '/docs/' + files[0]));
  const updated = newestCommit(files);
  if (updated) front.push('lastUpdated: ' + updated);
  if (page.entry.label) front.push('sidebar:', '  label: ' + yamlString(page.entry.label));
  front.push('---', '');
  const target = path.join(CONTENT, page.lang === 'en' ? '' : page.lang, page.slug, page.page.component ? 'index.mdx' : 'index.md');
  const lines = withComponent(items, page, key, target);
  const body = lines
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  if (!body) problem(key + ': empty page');
  if (!CHECK_ONLY) {
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, front.join('\n') + body + '\n');
  }
}

/** The lines of a page; for a page with "component" the component in place
 * of its mark, its import first, and only text MDX reads as Markdown. */
function withComponent(items, page, key, target) {
  const name = page.page.component;
  const marks = items.filter((item) => !item.code && COMPONENT_MARK.test(item.line)).length;
  if (!name) {
    if (marks) problem(key + ': <!-- component --> on a page without "component"');
    return items.map((item) => item.line);
  }
  if (!/^[A-Z][A-Za-z]*$/.test(name)) problem(key + ': component name ' + name);
  const file = path.join(COMPONENTS, name + '.astro');
  if (!fs.existsSync(file)) problem(key + ': no component src/components/' + name + '.astro');
  if (marks !== 1) problem(key + ': ' + marks + ' lines <!-- component --> (one expected)');
  const lines = [];
  for (const item of items) {
    if (!item.code && COMPONENT_MARK.test(item.line)) {
      lines.push('<' + name + ' lang="' + page.lang + '" />');
      continue;
    }
    // MDX reads braces as expressions and needs every tag closed; a comment
    // would break the page.
    if (!item.code && /[{}<]/.test(item.line.replace(/`[^`]*`/g, ''))) {
      problem('docs/' + item.file + ' (' + key + '): MDX reads {, } and < differently: ' + item.line.trim());
    }
    lines.push(item.line);
  }
  const from = path.relative(path.dirname(target), file).split(path.sep).join('/');
  return ['import ' + name + " from '" + from + "';", '', ...lines];
}

// Every marked part is used by a page.
const used = new Set();
for (const page of pages) for (const source of page.entry.sources) for (const name of source.parts ?? []) used.add(source.file + '#' + name);
for (const [file, doc] of fileCache) {
  if (!doc) continue;
  for (const name of doc.parts.keys()) if (!used.has(file + '#' + name)) problem('docs/' + file + ': part "' + name + '" is on no page');
}

if (!CHECK_ONLY) {
  for (const [rel, full] of imageCopies) {
    const target = path.join(PUBLIC_IMAGES, rel);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.copyFileSync(full, target);
  }
  // The icons of the site come from docs/assets.
  fs.mkdirSync(path.join(SITE_DIR, 'src', 'assets'), { recursive: true });
  fs.copyFileSync(path.join(DOCS, 'assets', 'icon.svg'), path.join(SITE_DIR, 'src', 'assets', 'icon.svg'));
  fs.copyFileSync(path.join(DOCS, 'assets', 'icon.svg'), path.join(SITE_DIR, 'public', 'favicon.svg'));
  // Every image of docs/images (the landing pages use some directly).
  fs.cpSync(path.join(DOCS, 'images'), path.join(PUBLIC_IMAGES, 'images'), { recursive: true });
  if (fs.existsSync(path.join(DOCS, 'assets', 'icons'))) {
    fs.cpSync(path.join(DOCS, 'assets', 'icons'), path.join(SITE_DIR, 'public', 'icons'), { recursive: true });
  }
  // The landing pages.
  for (const lang of LANGS) {
    const source = path.join(LANDING, lang + '.mdx');
    const target = path.join(CONTENT, lang === 'en' ? '' : lang, 'index.mdx');
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.copyFileSync(source, target);
  }
}

if (problems.length) {
  console.error(problems.map((p) => '  - ' + p).join('\n'));
  console.error(problems.length + ' problem(s) in the documentation pages.');
  process.exit(1);
}
console.log((CHECK_ONLY ? 'Checked ' : 'Wrote ') + pages.length + ' pages from docs/.');
