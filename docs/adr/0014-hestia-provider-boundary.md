# Keep public retrieval separate from personal routing and private media

[ADR 0016](0016-keyless-zeus-search.md) supersedes the first-release retrieval choice.

For [isolated research](0013-hestia-public-research.md), opt into Groq at
the gateway, independently of the owner's web-search configuration. One
guarded request may perform multiple provider-side browser operations. Only
public criteria cross this boundary. Use opened pages as untrusted evidence;
discard the retrieval model's conclusions. Keep the extra, tool-free response
through the verified Zeus profile so that revocation and citation checks still
apply. This costs a second model call and can reject a correct answer when the
provider supplies only snippets. Never retry through the other provider.

Keep the media, exchange-rate and observation endpoints on authenticated
loopback HTTPS with a service-specific trust root. This requires local
certificate rotation, but avoids public ingress and changing gateway-wide
TLS trust. Provider credentials and the comparison catalogue belong to the
service; Telegram credentials, identities, watch schedules and budgets do not.
