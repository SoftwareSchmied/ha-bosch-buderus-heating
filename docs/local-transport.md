# Local setup transport

> Development record: the status sentences on this page describe the state
> before 0.9.0-alpha.1. Since then local setup and regular local polling are
> active; see [local setup completion](local-completion.md) and
> [managed local access](local-runtime.md).

The local transport is a callable foundation for K40/MX400 setup. It is not yet
connected to the setup dialog, credential storage or polling. It reads only
`/gateway/brand`, `/gateway/versionFirmware` and `/system/basicInfo`, then passes
the responses to the [local setup probe](local-setup-probe.md). A successful probe
still needs the [gateway identity comparison](gateway-identity.md).

## Certificate binding

Authentication uses HTTPS port 9442; resources use HTTPS port 9443. Certificate
observations and confirmed bindings belong to one endpoint, setup context and
port role. Different ports can have different certificates. An existing token
can be checked on the resource port without reaching the authentication port.

Certificate inspection performs a TLS handshake without sending HTTP or
credentials. It returns an unapproved observation. The future setup owner must
obtain explicit confirmation before constructing a binding. Neither inspection
nor construction alone establishes that the user has trusted the gateway.

The binding records SHA-256 of the complete DER leaf certificate. Every change,
including renewal with the same public key, stops the probe until explicitly
confirmed. Each authenticated connection checks the fingerprint before sending
HTTP headers. The selected numeric peer is fixed for the probe, preventing DNS
address changes between certificate observation and the authenticated request.
A certificate mismatch stops immediately, even if another resolved peer exists.
Only connection failures and timeouts during inspection can try another peer.

This is explicit certificate pinning, not public PKI validation. It does not
validate a CA chain, hostname or certificate expiration. First trust therefore
depends on the user's selected endpoint and confirmation; the later identity
comparison serves a separate purpose. The transport requires TLS 1.2 or newer.
It does not change Home Assistant's shared TLS configuration or cloud sessions.

## Request limits and failure handling

- The setup uses the times of the [read client](local-read-client.md) of the
  regular reads, which are those of the vendor apps, from one source
  (`local_transport.CONNECT_TIMEOUT` and `REQUEST_TIMEOUT`, also the defaults
  of `LocalReadLimits`): a new connection (TCP connection and TLS handshake)
  has 6 seconds, a request 10 seconds in all, of which a new connection has
  6. A certificate inspection has the time of a new connection plus half a
  second (6.5 seconds); the candidate peers share the 6 seconds, each an
  equal part of the time left, so a single address gets all of them and an
  address that refuses at once leaves its part to the next ones. A request on
  the sign-in port after its inspection has 16.5 seconds at most. The check
  of an address announced by discovery has the same 6.5 seconds.
- The setup probe has one inspection and one request per setup resource,
  36.5 seconds at most (`PROBE_TIMEOUT`), so a slow but reachable gateway
  that answers each step within its time is never cut off by the whole. A
  managed setup probe also waits for the
  [shared gateway budget](local-budget.md), within 120 seconds including that
  wait. Each of its paths is admitted on its own; the first inspects the
  certificate (6.5 seconds) and its request then has 10 seconds, the later
  paths use the inspected address while the endpoint still resolves to it
  (the pin of each new connection refuses another certificate before the
  token is sent), with 10 seconds each. Only if the endpoint resolves to
  another address in between, that path inspects it anew, which adds up to
  6.5 seconds to the 36.5.
- A gateway that does not answer the connection at all fails the check after
  about 6 seconds. The longest wait until an error is that of a gateway that
  answers each step slowly and then stops: 36.5 seconds for the probe, and
  16.5 seconds for a request on the sign-in port.
- TLS stream cleanup has a separate quarter-second bound and can briefly extend
  cancellation cleanup. Cancelled requests propagate cancellation.
- At most the first 16 resolver results are considered. Unsafe addresses are
  rejected; scoped IPv6 uses an interface that exists on the executing host.
- At most three HTTP GET requests are sent, one per required path. There are no
  automatic HTTP retries or followed redirects. A per-request middleware also
  blocks the HTTP library's otherwise automatic retry after a disconnect.
- The transport accepts only uncompressed UTF-8 JSON responses. Its body reader
  retains at most 256 KiB plus one detection byte per response. Socket buffers
  can already contain additional received bytes; this is not a wire-byte quota.
  The pure probe separately validates JSON structure and resource contents.
- A non-200 response ends the probe without collecting its error body. A usable
  `Retry-After` from 429 or 503 is returned as evidence and, for managed probes,
  saved in the shared budget before rejecting a stale configuration. Other 5xx
  responses use a 60-second pause. There is no automatic retry. API and transport
  failures remain distinct.
- Context and generation guards prevent stale results from being accepted. The
  caller must invalidate the guard on cancellation, endpoint, certificate or
  credential changes and before committing the result.

Each probe owns its session. Proxy environment variables, ambient authentication
and cookies are disabled. Tokens are supplied only to pinned resource requests;
they are not persisted, logged or included in result representations. Fixed
failure codes replace private endpoint and TLS error text.

## Remaining setup work

*Development record:* this section describes the transport before the local
setup was completed. Since then the setup creates a token on the gateway and
revokes one on request (see [local enrollment](local-enrollment.md)); the
paragraphs below are kept as the record of that step.

The planned UI offers device-label login and an existing token. Creating a token,
confirming trust, storing credentials and recovering from a changed certificate
are subsequent work. The transport does not send token-creation or revocation
requests and has no appliance-write API.

A successful GET with an imported token proves read access, not issuer-reported
scope metadata. The prepared [credential storage and handover](local-credentials.md)
preserves that distinction; its activation and setup UI are still pending. The official creation
example does not include a token ID, so it does not justify revoking an allegedly
new token based only on its name or creation time. An ambiguous token-creation
timeout must not cause an automatic repeat or deletion of another token.

I tested the transport with temporary TLS servers, generated certificates and
synthetic credentials, including renewal with the same key, a certificate swap
between inspection and HTTP, disconnects, redirects, bounded responses,
timeouts, cancellation and stale contexts. These tests are separate from earlier
gateway experiments and do not confirm this transport on a real appliance.

Protocol reference: [Open Local API in the Developer Portal](https://developer.bosch-homecomfortgroup.com/developer/k40/open-local-api/) and the [official K40/MX400 specification](https://github.com/bosch-home-comfort/api-docs/blob/9b278213c8bdde530615a903338874babcdb5d71/openapi/k40-local.yaml).
