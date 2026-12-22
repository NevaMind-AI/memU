# Roadmap

Imagine trying three ways to install dependencies while troubleshooting a build. You settle on pnpm for this project. In a new session, your assistant should remember that decision and which project it applies to. The commands you tried along the way shouldn't become lasting preferences.

## Performance · What's worth remembering from a long conversation? {#performance}

[Memorize](./hosts/memorize.md#tracks) separates personal preferences and project conventions from reusable procedures, compressing the transcript differently for each track. It [splits long sessions into windows](./hosts/memorize.md#long-sessions). Automatic runs group work into batches by text size and commit each batch as it finishes. That lets memU process a long troubleshooting session in stages. But if the first suggestion and the final correction land in different windows, which one ends up in memory?

[Memory Bench](https://xnnehanglab.github.io/memory-bench/), an independent project, evaluated memU on interleaved conversations about books, programming and music. Its [Epoch 2 comparison of v0.7 and v0.7.1](https://github.com/XnneHangLab/memory-bench/blob/29bde703ca3eaa4c1809beac130cdf6689c133b8/ROADMAP.md?plain=1#L41-L42) changed two things at once: how memU [split memories by topic](https://github.com/NevaMind-AI/memU/pull/862) and how retrieval selected five distinct files. In that configuration, memU retained more key details, but the penalty for interference from unrelated material also rose. The final answers alone can't tell us how much each change contributed.

**Next: evaluate writes in isolation.** We'll replay the same long conversations with the model and retrieval settings fixed, changing only one strategy at a time: compression or windowing. We'll first inspect the saved memories. Do they capture the final decision, the reason for it and where it applies? Did a one-off experiment turn into a lasting preference? Then we'll compare elapsed time and token usage. We're especially interested in conversations where people change their minds several times amid logs and tool output.

## Product · See how memory works {#product}

**Planned: check host integrations in one place.** If you use both Codex and Claude Code, you should be able to see which hosts are connected and which hooks are missing or need updating after a memU upgrade. We plan to start with a read-only check that distinguishes a registered hook from one that fired in the current session ([#790](https://github.com/NevaMind-AI/memU/issues/790), [Task 007](https://github.com/NevaMind-AI/memU/blob/main/docs/community/tasks.en.md#task-007)). When the check can't confirm that a hook ran, it should point you to the verification steps for [Codex](./hosts/codex.md#verify) or [Claude Code](./hosts/claude-code.md#verify).

**Exploring: Memory Explorer.** Search locally by project name and read the original Memory and Skill files. You could check whether memU saved the pnpm decision as a project rule or a global preference.

**Exploring: Memory Activity.** If your assistant still suggests npm, you could review which files the last extraction updated and what the current retrieval found. Was the decision never saved, or was it saved but missed during retrieval?

## Maintenance · Which reports take priority? {#maintenance}

We prioritize problems you've encountered in everyday use. For example: “I asked my assistant to use pnpm in one project, and it started using it in another.” In [GitHub Issues](https://github.com/NevaMind-AI/memU/issues), tell us what you were doing, what you expected the assistant to remember, what happened and how it affected you. Redacted snippets are welcome. You don't need to track down the code or submit a fix first.

AI-assisted investigations and [pull requests](https://github.com/NevaMind-AI/memU/pulls) are welcome. If automated exploration turns up an edge case, explain how someone could trigger it in normal use and what the impact would be. We prioritize confirmed risks of data loss, privacy breaches or disruption to core workflows, however they were discovered.

To claim a community task or follow progress, see [#790](https://github.com/NevaMind-AI/memU/issues/790).
