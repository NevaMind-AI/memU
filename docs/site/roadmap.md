# Roadmap

Imagine trying three ways to install dependencies while troubleshooting a build. You settle on pnpm for this project. In a new session, your assistant should remember that decision and which project it applies to. The commands you tried along the way shouldn't become lasting preferences.

## Performance · What's worth remembering from a long conversation? {#performance}

[Memorize](./hosts/memorize.md#tracks) separates personal preferences and project conventions from reusable procedures, compressing the transcript differently for each track. It [splits long sessions into windows](./hosts/memorize.md#long-sessions). What if processing stops halfway through? Automatic runs group work by text size and [save results and progress after each batch](https://github.com/NevaMind-AI/memU/pull/888), so later batches can see the memories just written.

But if the first suggestion and the final correction land in different windows, which one ends up in memory?

[Memory Bench](https://xnnehanglab.github.io/memory-bench/), an independent project, evaluated memU on interleaved conversations about books, programming and music. Its [Epoch 2 comparison of v0.7 and v0.7.1](https://github.com/XnneHangLab/memory-bench/blob/29bde703ca3eaa4c1809beac130cdf6689c133b8/ROADMAP.md?plain=1#L41-L42) changed two things at once: how memU [split memories by topic](https://github.com/NevaMind-AI/memU/pull/862) and how retrieval selected five distinct files. In that configuration, memU retained more key details, but the penalty for interference from unrelated material also rose. The final answers alone can't tell us how much each change contributed.

**Next: evaluate writes in isolation.** We'll replay the same long conversations with the model and retrieval settings fixed, changing only one strategy at a time: compression or windowing. We'll first inspect the saved memories. Do they capture the final decision, the reason for it and where it applies? Did a one-off experiment turn into a lasting preference? Then we'll compare elapsed time and token usage. We're especially interested in conversations where people change their minds several times amid logs and tool output.

## Product · See how memory works {#product}

Why is your assistant still suggesting npm? Codex now [writes a separate JSON trace for each retrieval](https://github.com/NevaMind-AI/memU/pull/806) so you can check the query, the matches and the context sent to the assistant. This was Task 001 in the #790 community plan. The contributor and maintainers [agreed on the scope](https://github.com/NevaMind-AI/memU/issues/790#issuecomment-6786336477) before implementation.

**Planned: check host integrations in one place.** If you use both Codex and Claude Code, you should be able to see which hosts are connected and which hooks are missing or need updating after a memU upgrade. We plan to start with a read-only check that distinguishes a registered hook from one that fired in the current session ([#790](https://github.com/NevaMind-AI/memU/issues/790), [Task 007](https://github.com/NevaMind-AI/memU/blob/main/docs/community/tasks.en.md#task-007)). When the check can't confirm that a hook ran, it should point you to the verification steps for [Codex](./hosts/codex.md#verify) or [Claude Code](./hosts/claude-code.md#verify).

**Exploring: Memory Explorer.** Search locally by project name and read the original Memory and Skill files. You could check whether memU saved the pnpm decision as a project rule or a global preference.

**Exploring: Memory Activity.** You could compare the files updated by the last extraction with the matches from the current retrieval side by side. Was the decision never saved, or was it saved but missed during retrieval?

## Maintenance · Which reports take priority? {#maintenance}

Why did pi follow a useful answer with an unrelated reply? A late retrieval could start another response. [Changing when pi receives memory context](https://github.com/NevaMind-AI/memU/pull/835) means retrieval no longer starts a turn on its own.

We prioritize problems you've encountered in everyday use. In [GitHub Issues](https://github.com/NevaMind-AI/memU/issues), tell us what you were doing, what you expected, what happened and how it affected you. Redacted snippets are welcome. You don't need to track down the code or submit a patch first.

We prioritize [pull requests](https://github.com/NevaMind-AI/memU/pulls) that solve problems people encounter in practice, address confirmed issues or complete tasks from the [community plan in #790](https://github.com/NevaMind-AI/memU/issues/790). Before investing substantial time, check the need and scope with the maintainers.

AI-assisted investigations and contributions are welcome. For findings from automated exploration, explain how a user could trigger the problem and what the impact would be. Please don't use automated scans or AI to generate edge cases in bulk and open a separate PR for each one without a real-world use case. A failing test alone doesn't establish user impact. With limited review time, we may close these PRs without an individual response.
