# Developer documentation

The user documentation is on the documentation site:
<https://softwareschmied.github.io/ha-bosch-buderus-heating/> (English and German).
Its texts are the Markdown files in this folder; `website/pages.json` maps each
page of the site to its file or to the parts of a file marked with
`<!-- site:NAME -->`. A change to a user page needs both languages: the
English text and its German counterpart (a `.de.md` file or the "Deutsch"
part of the same file). The tests check that every page has both.

The pages about the accesses are
[Which access suits me?](access-guide.md) ([German](access-guide.de.md)) and
[Open Web API](open-web-api.md) ([German](open-web-api.de.md)): choosing
between the app account, the Open Web API and the local access, getting and
renewing the key, limits and common problems.

The files below are for development and stay in the repository only.

## Architecture and decisions

- [Architecture](architecture.md)
- [ADR 0001: Project identity and license](adr/0001-project-identity-and-license.md)
- [ADR 0002: Client boundary and config entry](adr/0002-client-boundary-and-config-entry.md)
- [ADR 0003: Capabilities, polling, and state](adr/0003-capabilities-polling-and-state.md)
- [ADR 0004: Writes, enums, and data safety](adr/0004-writes-enums-and-data-safety.md)
- [ADR 0005: Internal PointT client](adr/0005-internal-pointt-client.md)
- [ADR 0006: Plant model](adr/0006-plant-model.md)
- [Configuration storage foundation](configuration-storage.md)
- [Gateway identity evidence](gateway-identity.md)

## Cloud (PointT and further devices)

- [Additional cloud devices: connection foundation](bacon-connection.md)
- [Request behavior and recovery](request-behavior.md)
- [Conversion audit, P16](conversion-audit.md)
- [Cloud and local observation pairs](observation-pairs.md)
- [P01: WDDW2-Typen](wddw2-types.md)
- [RRC feature packages: hooks for contributors](dev/rrc-packages.md)

## Local access

- [Local resource catalog and response contracts](local-api-resources.md)
- [Shared local budgets and source health](local-budget.md)
- [Local setup completion](local-completion.md)
- [Local credentials and verified handover](local-credentials.md)
- [Local token enrollment and recovery](local-enrollment.md)
- [Local scheduling and resource discovery](local-polling.md)
- [Local HTTPS read client](local-read-client.md)
- [Managed local access](local-runtime.md)
- [Native local setup dialogs](local-setup-dialogs.md)
- [Local setup evidence](local-setup-probe.md)
- [Local setup transport](local-transport.md)

## Resources and inventories

- [PointT resource catalog](resource-catalog.md)
- [P03: Discovery and read contracts](resource-contracts.md)
- [Resource contracts and implementation inventory](resource-inventory.md)
- [Anonymized installation inventory](anonymized-inventory.md)
- [Resource names and languages / Ressourcennamen und Sprachen](resource-names-and-languages.md)

## Privacy, tests and reviews

- [Privacy and fixture policy](privacy-and-fixtures.md)
- [Start counters](start-counters.md)
- [Diagnostics and request metrics](diagnostics.md)

## Release and repository

- [Creating a release](release.md)
- [Repository settings](repository-settings.md)

## Contributing

- [Translations](translations.md)
- [WE800i: Prüfanleitung / Validation guide](water-softener-validation.md)

Machine-readable formats: [schemas](schemas/). Glossaries of the translations: [glossary](glossary/).
How to contribute in general: [CONTRIBUTING.md](../CONTRIBUTING.md).
