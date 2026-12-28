# Writing documentation

## Run the site locally

From the repository root, use Node.js 22.12+ and pnpm 11.15.1 (the version in `docs/package.json`):

```sh
pnpm --dir docs install --frozen-lockfile
pnpm --dir docs dev
```

Open the localhost URL printed by VitePress. To inspect a production build:

```sh
pnpm --dir docs build
pnpm --dir docs preview
```

The generated site is `docs/.vitepress/dist/`. Local development and preview require no GitHub Pages permissions.

## Python development

For source development, run commands from the repository root through uv:

```sh
uv sync --python 3.13
uv run pre-commit install
uv run memu-pi --help
uv run python -m pytest tests/test_agentic.py
```

`uv sync` prepares the project `.venv`; `uv run` uses that environment and the checked-out source. The tool installation in the getting-started guide is for everyday CLI use. The site itself uses pnpm as described above.

## Where a change belongs

| Content | Location |
| --- | --- |
| Project introduction, shortest setup path, documentation links | Root `README.md` |
| Installation and everyday usage | `docs/site/guide/` |
| Host integration and limitations | `docs/site/hosts/` |
| CLI, configuration, API contracts, storage options | `docs/site/reference/` |
| Diagnosis and reusable fixes | `docs/site/troubleshooting/` |
| Development workflow and current architecture | `docs/site/development/` |
| Architectural decisions and their context | Existing `docs/adr/` |
| Stable `memu-cli` release summaries | [Changelog](../guide/changelog.md) · [Historical archive](https://github.com/NevaMind-AI/memU/blob/e6147149f484e48cc65dab7aa0a5ac81452c6ec5/CHANGELOG.md) |
| Community task scope and acceptance | Existing `docs/community/` |

For example, a new environment variable belongs in the configuration reference; a pi retrieval change belongs in the host guide; an architectural decision needs an ADR and an updated description of current behavior.

## Update both languages

The English site starts at `docs/site/`; Chinese pages mirror the paths under `docs/site/zh/`. Update both pages in the same change and keep examples, scope, and acceptance criteria aligned. Use explicit matching heading IDs when a translated section needs a stable shared anchor.

Keep internal links relative and point to Markdown sources. Add new pages to the matching sidebar in `docs/.vitepress/config.ts`. The build checks page links; leave broken-link errors enabled. Local search indexes the site content automatically.

## Reuse existing sources

Host installation, task, and uninstall guides remain under `src/memu/hosts/<host>/` because the CLI loads them as package resources. Update those sources when installation behavior changes; the website should explain the entry point and link to the CLI guide rather than duplicate the complete procedure.

The site source directory is intentionally `docs/site/`. Existing ADRs and community tasks remain at their established paths and are linked through the repository. They are not copied into the site. ADRs describe historical decisions; verify current behavior against implementation. Research notes outside the site directory are not published by the site build.

The existing `docs/sqlite.md` contains legacy examples. Use the [current configuration](../reference/configuration.md) and [MemoryService](../reference/service.md) pages for the supported constructor and storage setup.

## CLI skill archives {#cli-skill-archives}

Before `pnpm --dir docs build`, the Pages workflow runs `uv run .github/scripts/archive_skills.py` from the repository root. To reproduce it, use a checkout with the release tags and authenticated `gh` targeting `NevaMind-AI/memU`. Every build copies the root `SKILL.md` byte for byte from each published `memu-cli-v<version>` tag to `docs/.vitepress/dist/skills/<version>/SKILL.md`. A successful CLI publish triggers a rebuild. `stable` and `beta` select the highest published final and Beta versions respectively, independent of deployment environment.

VitePress uses `docs/site/public/skills/versions.json` to render the [version index](../skills/index.md) in both languages. When adding a stable release to both changelogs, link its PyPI page, GitHub Release and `/skills/<version>/SKILL.md` if archived.

`/skills/main/SKILL.md` previews the build's exact `HEAD:SKILL.md`. Changes to the root skill trigger a build on PRs and publication on `main`. The preview never supplies a release alias, even when no releases exist.

Keep the root skill usable as published: put one install command in a `sh` fence immediately below the install marker. `make test` checks `HEAD:SKILL.md` locally and on pushes and PRs. Before stamping the version, the CLI release workflow runs the same check independently with `uv run --no-project .github/scripts/test_skill.py`. Historical tags are not checked.

Docs serves static files. For `memu.so/SKILL.md`, Dashboard owns package selection, environment settings and access statistics. Before using the two-placeholder renderer, an adapter must replace the command in the fenced block following `<!-- skill_install_command -->` with `{{skill_install_command}}` and the `<!-- skill_configuring_staging -->` comment with `{{skill_configuring_staging}}`, each exactly once. This puts configuration after package installation and before initialization or the host guide. Files without these markers (including 0.10.0 and 0.11.0b4) are archives only: their install commands do not pin the tagged package.

## Before submitting

1. Update the page that owns the behavior and its translation.
2. Run `pnpm --dir docs build` and inspect the changed pages with preview.
3. Verify commands against the installed CLI and check code examples against implementation. A successful site build does not execute examples.
4. In the PR, list the updated documentation, or explain why documentation is unaffected. Use the existing release process for version summaries. Date each stable release by its first PyPI upload (UTC).
