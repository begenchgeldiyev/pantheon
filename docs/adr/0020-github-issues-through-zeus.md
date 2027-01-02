# Route GitHub issue creation through Zeus

Extend the [shared agent boundary](0012-shared-agent-boundary.md) with one
operation for requesting a Pantheon issue. Hermes, Seneca and Hestia can
submit a task to Zeus. Only Zeus can initiate the GitHub write. This makes
creation depend on Zeus's availability and keeps repository access in one
place. Giving every agent a GitHub writer would spread that authority.

Use an isolated Zeus run, as with [public research](0013-hestia-public-research.md),
with separate permissions for the two operations. A general message to
Zeus's private session would expose a path from the shared forum into the
owner's conversation and conflict with Zeus's rule to ignore ordinary
incoming inter-session messages. Keep the reply in the initiating conversation.
