# GitHub to Notion Skills mirror

GitHub is the source of truth. The workflow refreshes the third-party skills listed in [`../others.md`](../others.md), then mirrors personal and selected third-party skills into the native Notion Skills database.

## Behaviour

- Personal skills are discovered in root-level skill folders and in skill folders nested one category level below the repository root.
- Third-party repositories and optional skill selections are configured in `others.md`; snapshots are copied below `third_party/`.
- Skill body, Name, Description, source, category, repository path, GitHub URL, and supporting files are mirrored.
- Supporting files are attached as one ZIP in Notion's Files property, preserving relative paths. Archives over the current workspace's 5 MiB free-plan limit are linked to their repository folder instead.
- Folder moves preserve page identity when the skill folder name stays the same.
- Removed repository skills are moved to Notion Trash. Only pages with this syncer's `Sync ID` are managed.
- Direct Notion edits are overwritten on the next sync.

## Configuration

Edit `others.md` to control which third-party skills the repository and Notion contain. Each non-empty line uses `owner/repo[/subpath]`, optionally followed by `--skill <name>`. Without `--skill`, every `SKILL.md` under the repository or selected subpath is mirrored.

- Example: `vercel-labs/skills/skills --skill find-skills`.
- A subpath is relative to the upstream repository and may select a skill directory or a directory containing skills.
- `--skill <name>` matches a skill folder name; without it, all discovered skills in the selected path are mirrored.
- Repository test and fixture directories are excluded when discovering skills.
- Removing a line removes its generated `third_party/` mirror on the next successful refresh and moves its managed Notion pages to Trash.
- Personal skills are discovered automatically in root-level folders and one-level category folders (for example `Wiki/<skill>/SKILL.md`, `Packages/<skill>/SKILL.md`, or `Education Workflow/<skill>/SKILL.md`).

Each upstream uses a dedicated destination directory. That destination is a generated mirror and is replaced on every upstream refresh. Do not edit it manually.

## Required GitHub secret

Repository secret: `NOTION_API_TOKEN`.

The database IDs are configured in the workflow file. The Notion integration must be shared with the Skills database and have read, insert, and update content capabilities.

## Schedule

The workflow runs hourly, after relevant pushes to `main`, and manually from the Actions tab. If an upstream refresh fails, Notion is synced from the last committed snapshots, but the workflow ends as failed so the incomplete refresh is visible.
