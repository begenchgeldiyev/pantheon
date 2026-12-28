# Use DuckDuckGo Lite for one-time public questions

For the first release, supersede the retrieval choice in [ADR 0014](0014-hestia-provider-boundary.md).
Use the same keyless search and page-reading method as Zeus without invoking his
personal session. A fixed DuckDuckGo Lite query discovers links. The gateway
checks each destination and reads pages with OpenClaw's guarded `web_fetch`
transport and basic HTML extractor. Calling those primitives directly avoids
shared caches, provider fallback and ambient tools. Revalidate permission after
DNS and before each send, and again before using results. Only opened pages may
be cited. The pinned Zeus profile still produces the answer.

This removes the search API key but depends on public HTML and can fail on a
challenge, redirect or layout change. Report missing evidence rather than
retrying through another provider. This route does not authorize scheduled
price observations under [ADR 0015](0015-scheduled-public-research.md).
Keep TVmaze series watches, Groq speech recognition and Yandex synthesis.
