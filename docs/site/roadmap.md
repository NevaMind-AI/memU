# Roadmap

## Performance: Memorize {#performance}

**Shipped.** [Memorize](./hosts/memorize.md#tracks) compresses transcripts differently for Memory and Skill. It splits long sessions into windows and [sizes batches](./hosts/memorize.md#long-sessions) based on how much text each contains.

**Next.** We plan to use [Memory Bench](https://xnnehanglab.github.io/memory-bench/), an independent project, to establish a reproducible baseline. When a conversation changes topics, does Memorize retain important details? Can unrelated messages throw it off? We'll track elapsed time and token cost alongside those results.

## Product {#product}

**Next.** Check the status of all installed hosts in one place and see which hooks need attention ([#790, Task 007](https://github.com/NevaMind-AI/memU/blob/main/docs/community/tasks.en.md#task-007)).

**Exploring.** Browse Memory and Skill files locally and see when memU saved or updated a memory.

## Maintenance: feedback and fixes {#maintenance}

We prioritize problems you've encountered firsthand. In [GitHub Issues](https://github.com/NevaMind-AI/memU/issues), tell us what you were trying to do, what you expected, what happened and how it affected your work.

AI-assisted contributions are welcome. We assess reports by the evidence they provide. If automated exploration surfaced a problem, show how someone could trigger it in a real task and what the impact would be.

Follow fixes in [pull requests](https://github.com/NevaMind-AI/memU/pulls) and community tasks in [#790](https://github.com/NevaMind-AI/memU/issues/790).
