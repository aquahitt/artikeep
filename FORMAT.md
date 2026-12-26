# Archive format, version 1

An artikeep archive is a folder. Everything a reader needs is in plain files; the
search index and logs are caches that can be deleted at any time. Other tools may
write items into an archive as long as they follow this document.

```
<archive>/
  manifest.json          the item list (below)
  collections.json       named groups of items: {"version": 1, "collections": {name: [item folder, ...]}}
  artikeep.json          settings (optional; see artikeep/config.py for keys)
  index.html             the gallery, regenerated
  items/<dir>/           one folder per item: its newest files
    project/, …          files of a page made from an artifact type, at their published paths
    assets/              uploaded assets
    doc-<tab>.md         Claude Docs tabs as exported; docs-ops.jsonl logs the edits
    versions/NNN-<time>/ a frozen copy of every distinct state, oldest first
    server/index.html    optional: the host's copy, saved when an agent read it back
    index.offline.html   optional: index.html with CDN files vendored into _vendor/
    _thumb.jpg           optional: gallery thumbnail
  drafts/<date>-<id>/    unpublished pages mirrored from agent session folders
    _meta.json           {"session", "agent", "project"}
  .gitignore             excludes .hooklog/, .cache/ and /.trash/
  .trash/                local recovery data, never a disposable cache
  .hooklog/              local errors.log, payloads.jsonl, locks and sync.json (push evidence)
  .cache/                not committed: index.sqlite (search), codex-summary/ (latest local outcomes per project)
```

## manifest.json

```json
{"version": 1, "items": {"<key>": { ...entry... }}}
```

The **key** identifies an item by its origin, so the same artifact always lands in the
same entry: a URL (`https://claude.ai/artifact/…`), or a prefixed id:
`codex:<absolute path>`, `opencode:<absolute path>`, `chatgpt:<conversation>:<n>`, `claude-ai:<conversation>:<artifact id>`,
`file:<absolute path>`, `mcp:<project>:<slug>:<file name>`, `local:<path>`.

Entry fields (all optional except `dir`):

| Field | Meaning |
|---|---|
| `dir` | folder name under `items/`, `YYYY-MM-DD-<slug>` of the first save, unique |
| `title`, `description` | for people |
| `agent` | `claude-code`, `codex`, `opencode`, `chatgpt`, `claude-ai`, `claude-desktop`, `import`, `mcp`; absent means `claude-code` |
| `project` | absolute path of the git repository the item was made in |
| `url` | where the original lives on the web |
| `origin` | the source path or URL, when not a web original |
| `main` | file to open, relative to the item folder; default `index.html` |
| `created`, `updated` | ISO 8601 with offset |
| `versions` | `[{"n", "at", "label", "dir", "changed", "diff"?, "request"?, "session"?, "mark"?}]`, `dir` relative to the item folder; `changed` lists files that differ from the previous version (`-name` for removed); `request` is the user message that led to the version, one line of at most 500 characters with pasted material replaced by `[pasted text]`; `mark` is `chosen` or `rejected`, set in the gallery; `session` is the agent session id (resume it from the item's `project` folder) |
| `former_urls` | web links retained after merging items (including URL origins) and earlier keys of the item, when the same work was published again under a new link: files restored with `artikeep restore`, or a republish after the Claude account changed (the item takes the new url as its key) |
| `star` | `true` when the item is starred in the gallery |
| `publishes` | one record per save: `{"at", "session", "source", "copied", ...}` |
| `kind` | `claude-doc` for Claude Docs documents |
| `deleted` | time the original was deleted at the source; the copy stays |
| `restore_fidelity` | for items recovered after the fact: `exact`, `recreated`, `missing` |
| `issues` | GitHub issue numbers that link to the item |
| `service` | true for test items the gallery hides by default |
| `sha256` | hash of the single source file (Codex), to skip unchanged saves |
| `source_name` | the published file's own name (Claude Code), when it was not `index.html` |
| `type_url` | the artifact type a Claude Code page was made from |
| `layout` | `2`: the files of a typed page sit at their published paths. Typed items archived by 0.2.0 or earlier lack it and may have `file_path` copies under `data/<path>`; the background pass moves those to `<path>` (the copy a later version changed wins), leaves files the `files` map put under `data/`, and sets it |
| `foreign_files` | files the page takes from other artifacts, as published, not copied |
| `url_unknown` | true when the publish did not say the page's URL |
| `server_snapshot` | time `server/index.html` was last saved |
| `exported` | time of the last Claude Docs export |
| `aliases` | other keys or URLs the same item was known by |
| `diff_first_last` | cached text diff of the first and newest versions (gallery) |

## Versions

A save copies the new files into `items/<dir>/`, then compares every file (except
`versions/`, `_vendor/`, `server/`, generated viewers, the offline copy and the
thumbnail) with the newest version. If anything differs, the whole set is copied to
`versions/NNN-YYYYMMDDTHHMM/` and appended to `versions`. Identical saves add nothing.

## Generated pages

`index.html` inside an item is either the published page or a viewer artikeep generated
(a Claude Design canvas, or Markdown documents named `doc-*.md` or given as `main`).
Viewers start with the comment `<!-- artikeep canvas viewer -->` or
`<!-- artikeep doc viewer -->` and are rebuilt when their sources change; they are not
part of versions. Any HTML file written by artikeep gets `<meta charset="utf-8">` if it
lacks one.

## Revision evidence (0.9.0)

When known, `main` records the main source for that revision even after a later rename.
Each new version carries `sources`, keyed by relative source path. Each value records
`size` in bytes and `sha256` as lowercase hex at capture time. The exclusions used by
`Store.version_files` apply, including generated viewers, thumbnails and the top-level
`.cache/`. No checksum is backfilled. Merging carries this evidence unchanged through
renumbering. For versions without it, a merge preserves the previously inferred paths
in `legacy_paths` before recalculating `changed`. These paths can only prove omissions.
The catalog version remains 1. The manifest is trusted, not signed.


## Local recovery and status (0.10.0)

`.trash/<token>/` holds the original item tree. Its sibling `<token>.json`
preserves the key, complete entry, deletion time and collection membership.
A pending move records the pre- and post-move groups in `pending.json`.
The manifest determines which side owns the files at recovery. Preserve this
directory during backup and recovery. Never serve it as item content.

Codex entries can carry `capture_events`, pairs of opaque SHA-256 fingerprints
for the project/source scope and session/revision. A path shared between
projects may use a scoped suffix on its Codex key. Only deleted captures have
local blocking markers in `.trash/replay/<scope>/<event>`. They outlive purge.
The local summary cache binds each new record to the hash of its project path.

`.hooklog/sync.json` records a fingerprint of the push destination and branch,
the last attempted commit and result, and the last successful commit and time
when available. Removing this evidence makes confirmation unavailable.
