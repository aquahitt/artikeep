# Changelog

## 0.10.0 — 2026-12-26

### Added

- Undo deletion or restore an item later from local Trash, including versions,
  marks and collections. Permanent removal requires separate confirmation (#65).
- Inspect local sync status in the gallery or with `artikeep doctor`. Choose
  **Check remote branch** or `--check-remote` for a read-only remote check (#67).
- Select a project in the live gallery to see its latest Codex capture summary
  and guidance for skipped or failed files (#68).

### Fixed

- Replaying a deleted Codex capture no longer recreates the same revision.
  New edits and sessions remain eligible. Use `artikeep codex-resume PATH
  --project DIR` to allow replay for that source (#66).

## 0.9.0 — 2026-12-26

### Added

- Check a saved revision with `artikeep verify ID --version N`, the MCP tool
  `verify_artifact` or **Check files** in the live gallery. New snapshots record
  sizes and SHA-256 digests. Older ones show when evidence is insufficient.
  Working edits appear separately (#59, #61, #62).
- Choose **For sharing** or **With context** before downloading a ZIP. Use
  `--format zip --sharing` on the CLI to leave provenance and generated viewers
  out. Original files may still contain private information (#63).

### Fixed

- Explicit version numbers now select the saved snapshot even for the newest
  version. Known damage blocks the operation. To copy remaining files when some
  are missing, use `artikeep restore ID --version N --partial --to NEW_DIR` (#60).

## 0.8.1 — 2026-12-26

### Fixed

- Gallery restore checks snapshots for missing files and rolls back failed
  replacements, including failures while saving the catalog (#56).
- Archive writes and Git sync stop if the catalog is damaged, unreadable or
  missing from a populated archive. Hooks report how to retry a missed capture (#57).
- The delete dialog explains which files and collection memberships disappear
  and when Git history may be incomplete (#58).

## 0.8.0 — 2026-12-26

### Added

- Run `artikeep codex-summary` in a project to check the last observed Codex session.
  See how many paths were saved, unchanged, skipped or failed, why a file was missed
  and how to keep it manually. The summary stays in the local cache (#50).
- Paste a complete HTTP or HTTPS link into the static or live gallery. Search checks
  current, original and previous links locally, keeps the active filters and shows
  every matching item. Merging items preserves their web links (#51).

## 0.7.0 — 2026-12-26

### Added

- Find removed text with `artikeep search --history` or `history: true` in MCP
  `search_artifacts`. Each result groups matching revisions by item and identifies the file,
  request or title behind the match. Pass the version number to read or restore the draft
  you found (#46, #47).
- In `artikeep serve`, select **All versions** to open a match, compare it with the latest
  version or download a ZIP without changing the current copy (#48).

### Changed

- To keep project-scoped archives separate in MCP, `merge --find` and `merge` now work
  within a project. Assign items to the same project before combining their histories.

## 0.6.2 — 2026-12-26

### Fixed

- Each default `artikeep restore` or MCP `restore_artifact` now creates a separate temporary
  folder. Restoring the same version again preserves local edits, and publishing either copy
  continues the original item even after its link changes. Use `--to` for a lasting copy (#44).
- Filtered search now counts only matching items towards the result limit. A project, agent,
  type or collection can return results even when more than 500 higher-ranked matches fall
  outside the filter (#45).

## 0.6.1 — 2026-11-20

### Fixed

- Archived Design canvases now draw their boards the way the host does. The archive used to keep
  a stub where the Design runtime belongs, so `{{holes}}` stayed empty and repeated or conditional
  blocks were missing: boards showed no theme colours, computed text or tabs. artikeep now ships
  its own small runtime, written from the documented `.dc.html` format (`{{holes}}`, `<sc-if>`,
  `<sc-for>`, events, state, `data-props`), and puts it where the stub was, in every canvas and in
  all of their versions, on the next background pass. A `support.js` that was published for real is
  left alone. `artikeep export` carries it too, so an exported canvas looks the same offline. It is
  not the original runtime: imported components (`<dc-import>`) show as empty boxes of their
  declared size, and the viewer says so. Closes #6 and #14.

## 0.6.0 — 2026-11-20

### Added

- `artikeep merge --find` lists items that look like copies of one work (the same session and
  source file, or the same canvas type and title), and `artikeep merge ITEM ITEM... [--dry-run]`
  folds them into the first one: all the versions in time order and renumbered, the newest
  version's files as the current ones, the earlier links in `former_urls`, and marks, requests,
  stars and collections carried over. For the copies made before 0.5.1 when the Claude account
  changed. The folded folders stay in the archive's git history.

## 0.5.1 — 2026-11-20

### Fixed

- When the Claude account changes in the middle of a session (clauth, a re-login), the agent
  cannot update the artifact the other account made and publishes the same work again under a
  new link. That no longer makes a second copy: the item continues under the new link when the
  same session published the same file (or, for a Design canvas, the same type and title), and
  publishing to the earlier link finds it again. The versions are labelled "continued on a new
  link". `"continue_republished": false` turns it off. Copies made before this stay as they are.

## 0.5.0 — 2026-11-20

### Changed

- The README leads with what you gain instead of what you might lose: one place for everything
  agents make, agents that reuse their own work, every version with its reason. It adds a
  by-hand versus artikeep comparison and real numbers from a long-running archive. The package
  description follows.

### Added

- `artikeep digest [--days N] [--project P] [--format html|md] [-o FILE]` shows what the agents
  made over the last week, grouped by project: new items and items with new versions, with a
  thumbnail, the version count and the requests behind them. `html` (default) is written to
  `digest.html` in the archive and opens like the gallery; `md` is printed, to paste into a
  report or a chat.
- Collections: named groups of related items (a page, its device screenshots, the icon set).
  `artikeep collection list|show|add|remove|rename|delete`, `artikeep add FILES --collection NAME`
  and `artikeep search --collection NAME` on the command line; in `artikeep serve`, an
  "Add to a collection…" button in the item panel and a Collections filter in the gallery. An
  item can be in several; the MCP `search_artifacts` tool takes `collection`, and `read_artifact`
  names the other items kept with the one you read. The groups live in `collections.json`
  at the archive root.
- Design review in the gallery. The compare view has a **Slider** (drag across two versions
  of a page) and a **Difference** mode (black where nothing changed) next to side by side. The
  item panel shows a **filmstrip** with a thumbnail of every version (made a few per background
  pass, newest first). In `artikeep serve` a version can be marked **chosen** or **rejected**
  and an item **starred**; marks show on the version, on the card, and two filters find
  starred items and items with a chosen version.
- `artikeep attach ITEM --pr N [--from vA --to vB]` posts a before/after of an archived page as
  a pull request comment: two screenshots side by side, the text lines that changed and a link
  to the original. Running it again updates the same comment. The screenshots are committed to
  an `artikeep-attachments` branch of the repository, so a public repository needs `--public`;
  `--no-images` posts the text only and `--dry-run` shows the comment without posting.

## 0.4.0 — 2026-11-20

### Added

- Before each push the archive is checked for secrets: cloud and GitHub keys, Slack, Stripe,
  Anthropic/OpenAI and Telegram tokens, private keys and random-looking `key = "..."` values
  in what the unpushed commits add. On a hit the files stay on disk, the push is held back, you
  get a notification, and `artikeep secrets` (also `doctor`) shows the file and line.
  `artikeep allow ITEM` marks a false alarm; deleting the item lets the push go ahead without
  the text. `"secret_scan": "warn"` or `"off"` relaxes it.
- `artikeep export <id> [--version N] [--format html|zip|pdf] [-o FILE]`, and an Export button
  in `artikeep serve`, turn an archived page or canvas into one file to send. `html` inlines
  scripts, styles, images and fonts (a Design canvas carries its boards) and opens from disk
  with no network; it lists what it could not inline. `zip` is the item's files with a README.
  `pdf` prints the page with Playwright. The archive is not changed.

## 0.3.0 — 2026-11-20

### Added

- opencode is captured too. `artikeep install --agents opencode` (found automatically) adds a
  small plugin to `~/.config/opencode/plugins/` and registers the MCP server in `opencode.json`.
  When a session goes idle, the files it wrote that git does not keep are archived, with the
  request behind each one, by the same rules as Codex. `artikeep scan opencode` recovers past
  sessions from opencode's session database.
- `artikeep add` and `artikeep import` put what they keep into the project you run them in:
  the repository of the file if it is in one, else the one of the current folder. `--project PATH`
  names another, `--no-project` keeps none. Agents working in that repository now find these
  items through MCP, and the gallery's project filter groups them. An item's project can also
  be changed from its Rename dialog in `artikeep serve`.
- Each version keeps the request that led to it (the user's message, up to 500 characters)
  and the session id, for Claude Code publishes and Docs exports and for Codex deliverables.
  The gallery shows it under the version and in the compare view, search finds a version by
  the words of its request, and the MCP `list_versions` tool returns it. `"provenance": false`
  in `artikeep.json` turns it off. Versions saved earlier have none.
- `artikeep restore <id> [--version N] [--to DIR]` and the MCP `restore_artifact` tool copy an
  archived page or canvas out and say how to publish it again, for a dead link, another account,
  or to continue old work. When the agent publishes those files, the new link joins the same
  item as a new version ("republished from vN") instead of creating a duplicate.

### Fixed

- The plugin's MCP server is declared in `plugin.json`, not in a `.mcp.json` at the repository
  root. Opening a clone of the repository in Claude Code no longer starts a broken project
  server that shadowed a working `artikeep` server of the same name.

## 0.2.1 — 2026-11-18

### Changed

- The README recommends the Claude Code plugin: two `/plugin` commands, nothing to install
  first. The `uv tool` / `pipx` route covers Codex and Claude Desktop.

### Fixed

- Claude Design canvases published in several calls no longer split between `project/` and
  `data/project/` in the archive, which left most boards blank and the page tabs stale
  (#6). Canvases already archived that way are merged on the next background pass, newest
  copy first, in every version too.
- The canvas viewer says when it is a static preview: the Design runtime stays on the host,
  so computed text, theme colors and repeated parts may be missing.
- A page file outside the publish `root` is reported as not saved instead of being copied
  next to the item's folder.

## 0.2.0 — 2026-10-25

### Added

- `artikeep serve`: the gallery as a local app on 127.0.0.1. Full-text search with
  highlighted matches, live updates when an agent saves something, rename and describe an
  item, make an old version current, delete an item (it stays in git history), show it in
  Finder, drop files or chat exports on the page to add them, archive status.
- Claude Desktop: `artikeep install --agents claude-desktop` wires the MCP server into
  `claude_desktop_config.json`, so a chat can save what it made when asked.
- React components (`.jsx`/`.tsx`, as claude.ai makes them) open as live pages, offline too.
- Desktop notification when capturing fails (macOS, or `notify-send` on Linux), at most once
  an hour per kind of failure; `"notify": false` turns it off.
- Markdown documents bring their local images along.
- `install` links the `artikeep` command into `~/.local/bin` when that folder is on `PATH`.
- `doctor` recognises the Claude Code plugin, flags the plugin and the installer hooks both
  saving every artifact, and says how to keep transcripts.
- `scripts/e2e-codex.sh`: a live end-to-end check of the Codex adapter.
- Packaged for PyPI: each GitHub release builds and publishes `artikeep` (trusted publishing).

### Changed

- The gallery is titled artikeep, like the project.
- README with a demo, screenshots and a diagram; a Russian translation (`README.ru.md`).
- FORMAT.md lists every manifest field the code writes.

### Fixed

- The CLI help no longer offers `search --all`, which never existed.

## 0.1.0 — 2026-10-09

First version: hooks for Claude Code and Codex, importers for ChatGPT and claude.ai data
exports, `artikeep add`, a static gallery with version comparison, full-text search, an MCP
server, git sync to a private remote, and a Claude Code plugin.
