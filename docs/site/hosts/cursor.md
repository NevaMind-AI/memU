# Cursor: retrieval and injection

## Trigger and query {#trigger}

Cursor uses an instruction in each project's root `AGENTS.md`. After configuring the backend, follow `memu-cursor docs install`; run `memu-cursor install-instruction` from the project root to install the managed block. Repeat for each project that should use memory. A different checkout without the block does not inherit it automatically.

The loaded instruction asks the agent to retrieve before answering. The agent forms a focused query from the user's request and runs `memu-cursor retrieve "<query>"` through its normal command tool. memU does not register an automatic per-prompt retrieval hook for Cursor, and this path does not use the optional hook query extractor.

## Injection timing {#injection}

The retrieve command's tool output becomes context when the command completes. The agent uses relevant results before composing or continuing its answer, opening a returned path only when the excerpt is insufficient. The [shared result format](retrieval.md#results) applies. An empty result lets the agent continue normally.

This depends on Cursor loading the project's `AGENTS.md` and the agent following it. Installing a background schedule alone does not provide the retrieval instruction.

## Recording is separate {#recording}

The installation guide configures a bridging task to process session history using the standalone `cursor-agent` CLI. That task writes memory on its configured schedule; it does not inject context into the active conversation. New conversation content is searchable only after processing and commit complete.

For supported local Cursor sessions, memU follows the saved conversation's submission order across the IDE and Agents Window. The two windows can show the same conversation, which is processed once.

For native sessions, memU checks that the complete reply has been saved before processing it. If the response hook is missing, memU uses a successful stop and the saved conversation. If the stop notification is missing, memU checks the response hook against the saved reply. Cancelled or failed turns are skipped. A turn without enough completion evidence stays pending while later confirmed turns can be processed. Rerun the Cursor install command after upgrading to register the response hook.

When you edit and resend an earlier message, the JSONL file can stay the same length or shrink. For exports without timestamps or turn numbers, memU can recognize a new prompt from a successful end marker even if the hooks were missed. To distinguish a deliberate return to a previous answer from a replay, memU checks what was visible before you resubmitted the prompt.

If the export has no end markers, a stop notification alone cannot confirm that the reply is complete. memU checks the saved text against the response hook or a matching completed reply in the local Cursor store. When switching to the native store after an edit, memU uses the last confirmed exchange or evidence of a new submission to resume.

If both completion hooks are missing for a native turn, memU accepts a successful JSONL end marker only when the prompt and final reply match uniquely in both sources.

## Activate and verify {#verify}

```sh
memu-cursor doctor
memu-cursor retrieve "a known saved topic"
memu-cursor install-instruction --dry-run
```

Run these from the intended project. Inspect its `AGENTS.md` for one memU managed block and preserved user content. Start a fresh project session, ask about known memory, and verify the actual retrieve tool call and result use. Manual retrieval proves backend access, not that Cursor loaded the instruction.

See [Configuration](../reference/configuration.md) and `memu-cursor docs install` for the full setup, including scheduling prerequisites.
