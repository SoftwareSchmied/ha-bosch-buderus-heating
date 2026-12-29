// The documentation site: Astro Starlight, pages built from docs/ by
// scripts/sync-docs.mjs according to pages.json.
import fs from 'node:fs';
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import starlightLinksValidator from 'starlight-links-validator';

const config = JSON.parse(fs.readFileSync(new URL('./pages.json', import.meta.url), 'utf8'));

const sidebar = config.groups.map((group) => ({
  label: group.label.en,
  translations: { de: group.label.de },
  items: [
    // A page left out by a draft sync (scripts/sync-docs.mjs --draft) has no
    // entry; a full sync writes every page or stops. A page with a component
    // is index.mdx, every other one index.md.
    ...group.pages
      .map((page) => page.slug)
      .filter((slug) =>
        ['index.md', 'index.mdx'].some((name) => fs.existsSync(new URL('./src/content/docs/' + slug + '/' + name, import.meta.url))),
      ),
    ...(config.links ?? [])
      .filter((link) => link.group === group.id)
      .map((link) => ({ label: link.label.en, translations: { de: link.label.de }, link: link.href, attrs: { rel: 'noopener' } })),
  ],
}));

export default defineConfig({
  site: config.site,
  base: config.base,
  trailingSlash: 'always',
  integrations: [
    starlight({
      title: 'Bosch/Buderus Home Comfort',
      description:
        'Home Assistant integration for Bosch, Buderus, IVT, Junkers, Nefit, Worcester, e.l.m. leblanc and Vulcano heat pumps, boilers and hot water – through the cloud and locally.',
      logo: { src: './src/assets/icon.svg', alt: '' },
      favicon: '/favicon.svg',
      defaultLocale: 'root',
      locales: {
        root: { label: 'English', lang: 'en' },
        de: { label: 'Deutsch', lang: 'de' },
      },
      social: [{ icon: 'github', label: 'GitHub', href: config.repository }],
      editLink: { baseUrl: config.repository + '/edit/' + config.branch + '/' },
      lastUpdated: false,
      titleDelimiter: '–',
      sidebar,
      customCss: ['./src/styles/site.css'],
      components: { Footer: './src/components/Footer.astro' },
      head: [
        { tag: 'meta', attrs: { name: 'theme-color', content: '#3f3d9b' } },
        // Google Search Console: confirms that this site belongs to the repository owner.
        { tag: 'meta', attrs: { name: 'google-site-verification', content: 'Qw0lRgYQwt_FLyfypJXwHuEL2_Nbmh1I-EUvFAr7Lyw' } },
      ],
      plugins: [starlightLinksValidator({ errorOnRelativeLinks: true, errorOnInvalidHashes: true })],
    }),
  ],
});
