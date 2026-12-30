# Create GitHub issues through Zeus from Telegram

When the owner tells Hestia «Заведи issue, чтобы можно было исправить
плательщика после покупки», Hestia asks Zeus to file the change in
`begenchgeldiyev/pantheon`. Hestia replies in the same topic with the issue
number and link once GitHub confirms creation. The owner can make the same
request to Hermes, Seneca or Zeus. There is no delay or second trip to Zeus's
private chat.

## Who can request publication

Publication requires an explicit owner instruction in the current Telegram
message. A clear request authorizes creation immediately. A complaint, a
question about a feature, a forwarded instruction or a background check does
not. If the intended change is unclear, ask what to file before proceeding.
Keep the other participant's ordinary Hestia permissions unchanged.

The responding agent requests an issue with no free-form arguments. The
gateway takes the task from the current command. Zeus summarizes the problem
and desired behavior in terms appropriate for the repository. Leave out names, identifiers, private
examples, credentials, attachments and conversation history. For the example
above, describe changing the payer of a recorded purchase without naming the
buyer or including a receipt. If the task cannot be described safely, ask
the owner for publishable wording.

## One route to GitHub

Use the [Zeus-only route](../../adr/0019-github-issues-through-zeus.md).
The gateway ties the request to the current account, chat, author and original
instruction ID. A trusted hand-off carries that authority to the addressed
specialist. Hestia requires the current admitted owner turn, topic and access
epoch. Recheck authority before publication and before returning the result.
Never accept identities, destinations or authorization from model arguments.

Zeus handles direct requests and requests from other agents through the same
operation. An isolated Zeus run receives only the proposed task, treats it as
data, and prepares a concise title and description. Only this route can invoke
the GitHub writer. Keep the credential outside model context and limit it to
the configured repository. Return the result to the initiating agent, which
alone answers in the original chat. Preserve normal inter-session silence,
public research permissions and the existing Telegram consumer.

## Outcomes and offline checks

Record the attempt durably before the write, keyed by the original Telegram
instruction across all agents. A duplicate request reuses the recorded result.
Verify the returned issue number and repository link before reporting success.
Report a definitive rejection plainly. If the response is lost or ambiguous,
say that creation could not be verified and do not automatically retry, even
after restart or a failed Telegram reply.

Exercise all four agents with synthetic Telegram turns and a fake GitHub
transport. Check one write for concurrent requests from the same instruction,
independent requests in different topics, revoked access, forged requests,
private data exclusion, rejection, timeout and restart. Verify that only the
originating agent can reply and that unrelated conversations are unchanged.
Ship passively. Tests use no credentials, live workspaces, messages or issues.
