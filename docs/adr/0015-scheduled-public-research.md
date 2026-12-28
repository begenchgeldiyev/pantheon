# Reuse isolated Zeus research for scheduled price checks

Amend the watch decision in [ADR 0013](0013-hestia-public-research.md) and
the catalogue boundary in [ADR 0014](0014-hestia-provider-boundary.md).
To avoid extra accounts, Hestia asks Zeus to find public flight, hotel and
concert offers. She compares only fresh, available party totals independently
verified against an opened seller page. This makes price checks dependent on
search availability and may miss changes on dynamic sites. Series releases
still use TVmaze directly. Neither path falls back to the other.
