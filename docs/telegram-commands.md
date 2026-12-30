# Telegram command menus

Use ordinary messages and the existing confirmation buttons. [Stage the pinned
gateway](openclaw-recovery.md#1-stage-a-fresh-host) to ignore Telegram slash
commands and skip native command registration. In the private configuration
set `channels.telegram.commands.native` and
`channels.telegram.commands.nativeSkills` to `false`. Apply both settings to
each account under `channels.telegram.accounts.<id>.commands` and leave
`customCommands` absent or empty on the channel and every account. Preserve
`commands.ownerAllowFrom`, chat permissions and global CLI settings.

## Commands and paths

The gateway and portfolio webhook check both the original text and the text
with mentions masked. They ignore Unicode format controls for this check only,
except that JavaScript whitespace, including U+FEFF, remains a delimiter.
In groups the check also removes the routed agent's configured mentions,
including patterns derived from its identity. Punctuation or emoji can
separate an address from a command. For example, `Зевс. /new`,
`Зевс... /reset` and `@fixture_bot: /reset` are ignored, while
`Зевс, поясни /status`, `Зевс, ./file` and `Зевс, /tmp/example.txt`
remain ordinary messages. Relative paths also pass inside quotes, backticks
or brackets, as in `Зевс, «./src» — это каталог?` and `@fixture_bot: "../README" существует?`.

An unbroken path such as `/new/file` passes. Spaces or escaped spaces can
continue a directory or file name, as in `/C++ Files/Docs/report.pdf`,
`/Music 🎵/song.mp3` and `/Reports (2026).pdf`. In ambiguous cases, a pinned
OpenClaw alias, a retired Pantheon alias, an installed user-invocable skill,
a bot address or a Telegram command entity takes priority. Thus `/new file.txt`
and `/fileprobe report.pdf` (when `fileprobe` is installed) are ignored. Both
filters use the configured agents’ local skill command names, even with native
menus disabled. A skill catalog refresh invalidates the cached names.

For an ambiguous name, a separate absolute or explicitly relative path,
a URI with a scheme, a quoted argument or a named option signals a command
even after another filename. Windows paths include `..\b.txt`, `\b.txt`,
drive paths and UNC shares. URI schemes need no double slash, as in
`file:/tmp/b.txt` and `mailto:admin@example.org`. Examples include
`/копировать a.txt /tmp/b.txt`,
`/unknown-name copy a.txt ./b.txt`, `/unknown-name get «report.pdf»` and
`/unknown-name get “report.pdf”`. Straight quotes also count.

Without a clear argument, `/unknown-name get report.pdf` could be one
filename and passes. A known alias after a path can be an inline example,
so `/My Report.pdf поясни /status` passes. A separate `/status/file` there
counts as a path argument. An unbroken first path stays ordinary even in
`/tmp/a.txt сравни с /tmp/b.txt`.

## Record historical menus

Telegram cannot enumerate every scope and language previously registered.
For each bot, maintain a gateway-owned mode-`0600` regular file at
`~/.local/state/pantheon/telegram-command-scopes-<botId>.json` in the gateway
home. Use the numeric bot ID, never a token. Keep these private files outside
Git and include them in the private recovery capture. This example uses synthetic IDs.

```json
{
  "languages": ["ru", "en"],
  "scopes": [
    {"type": "chat", "chat_id": 123},
    {"type": "chat", "chat_id": -456},
    {"type": "chat_administrators", "chat_id": -456},
    {"type": "chat_member", "chat_id": -456, "user_id": 123}
  ]
}
```

List every historical two-letter language and chat override, including former
chats. Use numeric IDs and empty arrays for reviewed empty lists. Keep the
file under 64 KiB. This inventory grants no chat access.

## Check cleanup

Passive staging makes no Telegram calls. At every Telegram startup the gateway
requests deletion for the default, all private chats, all groups, all chat
administrators and each listed override. It repeats those requests for the
language-neutral fallback and every language in the inventory or OpenClaw
locale ledger. Both sources of history stay intact.

A `Telegram command menu cleanup incomplete` error flags unavailable or invalid
history or failed deletions. Check the private inventory, ledger and bot access.
A bot with no saved ledger also produces this warning. Every restart retries
all known pairs. Reconcile old registrations privately and verify each known
scope and language with `getMyCommands` during authorized rollout. An omitted
override can survive even when every attempted deletion succeeds.
