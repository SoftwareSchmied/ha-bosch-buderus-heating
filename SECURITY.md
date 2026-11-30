# Security policy

## Reporting a vulnerability

Do not open a public issue for vulnerabilities, credentials, tokens, OAuth
redirect URLs, or unredacted PointT responses. Use GitHub's private
**Security > Report a vulnerability** flow for this repository.

Include the smallest reproducible description possible and remove account,
gateway, serial, network, location, and user-defined naming data. You should
receive an acknowledgement within seven days.

## Stored sign-in data

The integration keeps the SingleKey ID refresh token in the configuration entry
of Home Assistant (the `.storage` folder), so it is part of every Home Assistant
backup. The sign-in asks for the complete set of permissions of the client ID it
uses. Besides what the integration needs (the gateway list, reading and
changing the systems, the additional cloud), this set also allows claiming and
removing gateways of the account, managing the users of a gateway, a token
exchange and reading tariff data. The integration never sends a request that
uses these extra permissions. I keep the set complete because SingleKey ID
refused a smaller one for this client
([#127](https://github.com/SoftwareSchmied/ha-bosch-buderus-heating/issues/127)).

Whoever gets hold of a backup or of the `.storage` folder could use the token
with all of these permissions. Keep both as private as a password.

## Supported versions

Security fixes go into the latest stable release and the current pre-release
line. Older releases are not updated; please update to the latest release
through the Marketplace (Home Assistant 2026.11 or newer) or HACS before
reporting a problem that may already be fixed.
