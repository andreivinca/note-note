# Note Note providers

A provider is a QML `Item` (file `Provider.qml`) that supplies one or more
sidebar sections and the notes in them. Built-ins live in self-contained
`plugins/org.note-note.<id>/` packages; new external providers use
`~/.config/notenote/plugins/<package>/` and a `plugin.json` manifest.
See [plugin installation, enable policy and legacy migration](plugins.md).
The legacy host-specific provider directories remain supported for the 1.x
compatibility window. All paths respect `XDG_CONFIG_HOME`.
The workspace instantiates each with `host` and `services` set, and
right after creation assigns any settings from the provider's entry in the
host's config (see "Settings from the host's config").

## Portable host services

The provider contract works in both hosts. For portable setup views, import
standard `QtQuick` and `QtQuick.Controls`, as `examples/hello/Provider.qml`
does. A provider that imports `Quickshell` or `qs.*` directly requires Omarchy.

The following injected services are available in addition to requests and
Microsoft accounts:

| Service | Contract |
|---|---|
| `services.platform` | `env(name)`, `copyText(text)`, `openUrl(url)`, `localPath(url)`, `fileUrl(path)`; `configDir`, `stateDir`, `cacheDir`, `pasteDir`, `providersDir` and `environment` |
| `services.style`, `services.colors` | Shared theme dimensions and colors, using the active host's palette |
| `services.processes.create(owner)` | Creates an owned process runner; `run(options, callback)` returns an idempotent `cancel()` handle |

Process options include `command` (argv), `environment`, optional stdin
`payload`, `timeoutMs` (default 30 seconds), `maxOutputBytes` (default 32 MiB)
and `raw` (return `{text}` instead of decoding a JSON object). The callback
settles once on success, failure, timeout or cancellation. Use the request
queue for remote jobs as before. Every runner supplies the active host's
storage environment to its scripts. Resolve paths from those services;
do not hardcode an Omarchy cache directory in a portable provider.

The existing paths shown later in this document are plugin defaults. See
[the complete storage map](standalone.md#storage) for native paths
and manual script environment overrides.

## Properties the host reads

| property            | type   | meaning |
|---------------------|--------|---------|
| `id`                | string | unique, lowercase; every note path starts with `id + ":"` |
| `name`              | string | the provider's display name: the header titles it (with `logo`) while one of its tabs is open, and status messages start with it |
| `markdown`          | bool   | bodies are Markdown (rendered); false = plain text |
| `hasTitle`          | bool   | notes have a separate editable title; false also uses normal text weight for the first-line label in the list and search results |
| `canCreate`         | bool   | `create()` is supported |
| `canDelete`         | bool   | `remove()` is supported |
| `canReorder`        | bool   | legacy shorthand for note rows within a tab; new providers declare each row's `reorder` group |
| `canCreateSection`  | bool   | `createSection()` is supported; the provider supplies its creation action in `footerActions` |
| `fixedTableStructure` | bool | When true, the editor keeps row and column counts fixed, including on double Enter. Text, formatting, nested tables and calendars remain editable. Defaults to false. |
| `canImages`         | bool   | a pasted picture can be stored: the editor writes it into the note as `![](file:///…)` and `save()` must carry it to the backend. False (the default) makes ctrl+v say so rather than swallow the paste, and makes a rich paste holding a picture the plain paste. An image may carry a display width the author set with the editor's corner handle, written as `![alt](src){width=N}` — a provider stores it with the image if the backend can, and must at least round-trip the marker |
| `tools`             | list   | optional: formatting-toolbar capabilities the backend can store — the `toolId`s under `ui/tools/` (`bold italic underline strikeout highlight textColor code h1 h2 h3 p ul ol todo indent outdent quote codeblock rule link`), plus `table` for the table and calendar tools, `h4` `h5` `h6` and `listStyles` for deeper headings and list markers other than a list's default, which no toolbar tool makes but a rich paste can bring, and any other capability a package's tool names; omitted = all (when `markdown`), `[]` = no toolbar. State it: a construct the backend flattens must not be offered, and a save holding one must fail rather than lose it. A rich paste honours the list too: colours the list lacks come off, and anything else it lacks makes the paste plain text (ui/PasteFit.js) |
| `conflictSource`    | string | optional: what the conflict view calls the other copy of a note (its "Keep …" choice); left out, the provider's `name`. Give it when `name` would not tell the two copies apart — the local notebooks go by the app's own name, so theirs is "File on disk" |
| `logo`              | url    | optional: a mark shown at the head of every one of this provider's tabs, and beside the header title while one of them is open |
| `sections`          | list   | `[{ key, name, rows, color?, count?, notes?, footerActions? }]` — one binder tab each; `count` overrides the tab's note count. `notes` (`[{ path, title, preview }]`) is every note the section holds, for search: give it when `rows` can hide notes (a folded tree); left out, the note rows are taken to be all of them |
| `footerActions`     | list   | optional actions available before any tabs exist, such as creating the first notebook; otherwise each section supplies its own footer |

`name` labels a horizontal notebook tab and is elided when long. The tab uses
`logo` when supplied; tabs without a logo show text alone. Chrome and
selection fills follow Omarchy’s theme. `color` remains accepted as provider
metadata for existing integrations.

The editor discovers its tools from `ui/tools/` and plugin packages; see the
[editing-tool contract](editing-tools.md) to add one. The `tools`
capabilities govern toolbar buttons, menu entries, shortcuts and IPC actions.
Table row/column actions and the calendar package's tools share the `table`
capability; providers that support tables automatically support calendar
insertion.
Nested tables use semantic HTML table blocks within the Markdown body, with
block content in their cells. The common Markdown parser exposes these as
table tokens whose cells have `attrs.block: true`; their children are block
tokens rather than inline runs. OneNote renders and reads those cells
recursively; the local provider stores the Markdown unchanged.

`logo` is an image the provider ships beside its own `Provider.qml` —
`Qt.resolvedUrl("logo.svg")`. SVG and raster both load; it is drawn at icon size
and shown exactly as given, so a provider that has a mark has already decided
what it looks like (which means it should read on a dark theme and a light one).
Leave it out and the tab simply has no mark, which is what the local notebooks
do — a folder is not a brand.

`collapsedByDefault` is ignored since 2.8: the sidebar shows one section at a
time and which one is open is the user's, kept between runs. Passing it is
harmless.

A row is `{ kind, path, title, preview, icon, tab, level, expanded, count, menu, reorder, version, modified }` with
`kind` one of `note`, `new` (path = create target), `action` (path = action
id), `tree` (path = tree id, `expanded`).
Tree rows can supply `count`, a nonnegative note count displayed in a badge after the
title, including when collapsed. Count all notes in the group, including subpages,
and omit notes hidden by pending deletion. Omit `count` when unavailable.
A tree row can also supply `icon`, a glyph shown before its title, where one
kind of tree row has to be told from another: OneNote marks its section
groups with one. A tree row with `tab: true` shows a section tab in place of
its fold arrow, gray, drawn as OneNote on the web draws a section it has not
loaded, which tells a section from its notes: OneNote's sections and the
local provider's ask for one.

### Row menus

A right-click on a row opens the menu its provider lists in the row's
`menu`: `[{ id, title, icon?, command?, rename?, prompt?, confirm?, enabled? }]`,
in the order given. A row without one has no menu; search results have none.
Which rows offer what is the provider's alone — the host adds no item of its
own. An item with `enabled: false` is shown dimmed and cannot be chosen; the
provider lists its rows again when that changes.

- `command: "deleteNote"` on a note row is the app's own delete: its
  confirmation, then `remove()` and everything that flow does. A note is
  deleted from the list no other way, so a provider that can delete gives
  its notes this item.
- Any other item calls `rowAction(path, id, value, cb)`. With `rename: true`
  the host first asks for the row's new name in a small dialog — the item's
  `icon` beside "<item title> “<row title>”", the field opening on the row's
  title — and `value` is the new name; the old name again calls nothing.
  With `prompt`, the host first asks for a name in the same dialog — "<item
  title> in “<row title>”", the `prompt` as the field's placeholder — and
  `value` is the name. `value` is `""` otherwise. With `confirm`, the host
  asks that question first, beside the item's `icon`, the item's `title` on
  the button that goes ahead.
- Before `rowAction` runs, the host writes the open note and holds it still
  until `cb({ error?, removed? })`: queue the action behind your accepted
  writes. Call `cb` exactly once: the note stays held until you do (`cb()`
  counts as `{}`). Report each note it moves with `notePathChanged` before
  you answer, and the paths of the notes it deletes in `removed`: the host
  drops their unsaved edits and puts the open note away when it is one of
  them. The host reports an `error` on the status line.
- A delete need not keep the user waiting: hide what goes, answer
  `cb({ pending: true, removed })` at once, then report each removed note's
  outcome with `noteDeletionFinished(path, result)` — `{}` once it is gone,
  `{ error }` if it stays — as for `remove()`. The host keeps their unsaved
  text meanwhile and gives it back if the delete fails.

```js
{ kind: "tree", path: "book:Work", title: "Work", menu: [
  { id: "newSection", title: "New section", icon: "󰉗", prompt: "Section name" },
  { id: "rename", title: "Rename", icon: "󰑕", rename: true },
  { id: "delete", title: "Delete", icon: "󰆴", confirm: "Delete the notebook “Work” and its 3 notes?" }
] }
```

Local notebooks are the folders under its root, and their sections the
folders inside them, 16 levels down at most: each folder lists its sections
first, shut until opened, then its own notes. A notebook row (with
`notebookTabs` off) and a section row make a section inside, or rename or
delete their folder; a folder holding anything but notes is not deleted,
and the delete is offered only while the listing read everything — a tree
deeper than 16 levels or wider than 4096 folders lists as partial, and its
folders cannot be deleted from the app. OneNote's
notebook rows, in its one-tab shape, make a section or a section group, as
its tab's two buttons do otherwise, and its group rows make a section, and
rename or delete the group with everything in it on a section's terms: a
notebook lists its sections and groups in the places OneNote gives them,
a group the order pass could not place A–Z after the rest, each group a marked tree row
holding sections — and, made in OneNote, groups of its own, to any depth —
with a count of every page inside it; the app itself makes groups directly
in a notebook alone. OneNote's section rows list
the section's pages again (Refresh) in any notebook, and rename and delete
one in personal notebooks the account can edit. Graph's OneNote API can
neither rename nor delete a section, but such a section is a
`.one` file in its owner's OneDrive, named after the section: renaming the
file renames the section in every OneNote app, and deleting it sends the
section to the OneDrive recycle bin. A section group is the folder holding
its sections' files and its groups' folders, renamed and deleted the same
way, a deleted one going to the recycle bin with everything in it. A new
section is listed at once and takes
pages once OneNote has made it; a deleted one leaves the list at once and
comes back if OneNote keeps it.

### Provider-defined ordering

Declare reorderable rows with `reorder: { scope, id, descendants? }` and
implement `reorder(scope, ids, callback)`. Both identifiers are opaque strings
owned by the provider; an empty scope is valid. Groups are isolated by provider
and scope, independently of notebook tabs, row kind and displayed hierarchy.
Set `reorder: null` when ordering is unavailable, such as insufficient
permissions, an unsupported resource or an inventory that could not be listed
in full. Work in flight is no reason: a listing, a save or a creation leaves
the group declared, and an order asked for meanwhile is queued until it can be
written.

```js
{ kind: "note", path: "example:page", level: 1,
  reorder: { scope: "pages-in-section", id: "page", descendants: true } }
```

`descendants: true` carries all following rows with a greater `level` as a
single block. A provider can therefore enable future section/tree ordering by
declaring a different group on those parent rows and handling that scope in
its existing hook. The workspace needs no provider-specific branches.
Rows within a carried block must not belong to the parent's reorder group.

The callback settles exactly once with `{}` or `{ error }`. Validate the full
unique permutation (`isPermutation(current, ids)` in
`services/notes/ordering.js`) and current remote membership before writing; update the
provider's canonical rows before reporting success. Accepted mutations belong
in the write queue and contribute to `writeBusy`, including while queued.
The UI projects the pending order across refreshes and returns to canonical
rows with a status message on failure. A drag while a group's order is
saving is allowed: it calls `reorder` again with the whole new order, which
is shown from then on, and only the newest call's answer settles the group
or is reported. Give a group's writes one queue key, so they run in turn,
and have each read the provider's state when it starts rather than when it
was asked for: the write before it may have changed it. With mode `replace`,
a newer order replaces a write not yet started, whose callback answers `{}`.
Drags never reorder search results. Escape cancels; viewport edges scroll.

For compatibility, `canReorder: true` and a note row with neither `reorder`
nor `fixed: true` still imply scope = tab key and id = note path. Legacy
`setOrder(sectionKey, paths)` remains supported, but its synchronous hook
cannot acknowledge persistence failures. An explicit `reorder`, `null`
included, takes precedence over the legacy flag and `fixed` field; providers
using descriptors need neither.

Action and tree ids are plain strings and several providers use the same ones
(`login`, `logout`, `refresh`): the host resolves a click against the open
tab first, so a shared name never reaches another provider's row.

`footerActions` supplies **every** button at the right of the sidebar's
header, the row that shows the note count, in display order. Each descriptor
is `{ path, title, icon?, prompt?, shortcut? }`. The app draws each one as an
icon button, its `title` (and the shortcut's keys) the tooltip; one without an
`icon` shows its `title` instead, so give every action an icon of its own.
It does not add creation buttons based on provider identity or capabilities.
Keep footer actions out of `rows`: they do not scroll, contribute to note
counts, or become search matches. They remain available during search.

A click calls the owning provider's `action(path, value, sectionKey)`, where
`value` is normally `""` and `sectionKey` is the provider's own section key.
With `prompt`, a small dialog asks for a name first — headed by the action's
`icon` and `title`, the `prompt` as the field's placeholder, Create on its
button — and its nonempty, trimmed answer is the `value`. No special notebook input exists in the host. Action
ids need only be unique within the section;
the host carries ownership explicitly, so another provider's identical id
cannot receive the click. Existing `action(path)` handlers can ignore the
additional arguments.

The optional `shortcut` names a shared keyboard action, currently `newNote`
or `newNotebook`, connecting Ctrl+N or Ctrl+Shift+N to that same button.
Creation handlers can call `host.newNote(id, target)` or
`host.newNotebook(value, id)` to use the common save, creation and selection
flow. Providers choose their own target and when to offer each action.
For example:

```qml
footerActions: [
  { path: "add", title: "New Note", icon: "󰐕", shortcut: "newNote" },
  { path: "collection", title: "New notebook", icon: "󱘒",
    prompt: "Notebook name", shortcut: "newNotebook" }
]
```

Local supplies New Note and New notebook, and New section in a notebook's
own tab. OneNote supplies account actions, and New section in a notebook's
own tab; its New Note rows appear only inside sections. In the combined
OneNote tab, New section is on each notebook row's menu instead.
Sticky Notes supplies New Note and account actions. An external provider uses
the same contract.

`version` (optional) is an opaque change marker for a note — a file mtime,
a `lastModifiedDateTime`, an etag. The host compares it with the `version`
returned by `load()`: when a listing shows a newer version for the note that
is open (and it has no unsaved edits), the host reloads it.

`modified` (optional) is an ISO 8601 timestamp with timezone or milliseconds
since the Unix epoch. It supplies the note preview’s date and the editor’s
modification caption. Lists keep the provider’s note order, and tree rows
retain their original hierarchy. Supply `modified` in `notes` as well as `rows`
when publishing a separate search inventory. It is display metadata, independent
of the opaque `version` used for change detection.

## Settings from the host's config

The host keeps one entry per provider in its own config file
(`~/.config/notenote/config.json`, described in the README). A provider
declares its settings in `settings`, a list of property names; each
property's initial value is the default. Right after creating a provider
the host records those defaults and writes any the entry lacks into it, so
the file shows every setting that applies with the value it has, and then
assigns every declared setting the entry holds — verbatim, the provider
interprets its own values. `enabled` is never assigned (whether the
instance exists is what it means), and a key the provider does not declare
is not its business. External providers get the same: declare the setting,
and its default appears in the user's config. When an entry changes, the
provider is destroyed and recreated with the new values, so a live one
never watches for them — except for the settings it names in
`liveSettings`, a presentation it can change in place: those are assigned
to the running instance and `rebuild()` is called.

| key | type | meaning |
|---|---|---|
| `notebookTabs` | bool | true: build `sections` with one entry per notebook, a binder tab each, the way the local folders show; false: fold them into a single section as `tree` rows. Declare it only when your notes have notebooks to spread — Sticky Notes and Notion do not. Local and OneNote both default to true |
| `notesDir` | string | the local provider's root directory; `~` is the provider's to expand |

## Functions

- `refresh()` — (re)load; emit `updated` when `sections` are ready.
- `load(path, cb)` → `cb({ title, body, editable, reason, error, base, view, version, recovered, conflict, retry })`
  `reason` says, in the user's words, why `editable` is false — a note cut at
  a size limit, a page holding what the backend cannot write back. The host
  shows it once when the note opens. A read-only note without one opens in
  silence, so give one.
  `view` (optional) is an opaque editing baseline. The host accepts it with
  the displayed document and passes it back in `save` options. A provider
  must not infer the active editor's baseline from its body cache or from a
  load callback that the host may have discarded.
  `version` (optional) is the change marker of the text this answers, read
  with it: the host compares later listings with it (rows' `version`), so a
  value taken from a listing that landed meanwhile can hide a change.
  `recovered: true` means this is an unsaved recovery draft. The host keeps
  it marked unsaved and shows the common conflict view if `conflict` exists;
  with `retry: true` instead, the draft merges cleanly now and the host saves
  it again at once.
  May return a handle `{ cancel() }` — `services.requests`' `enqueue()` hands
  you one. The host cancels the load of a note the user has already stepped
  past (Ctrl+↑/↓ through a slow provider), so the note they stopped on is not
  stuck queueing behind every note they crossed. Cancelling withdraws only a
  read that has not started; one in flight is delivered normally. Answer the
  withdrawn `cb` too (the queue's cancelled answer counts): every load is
  answered exactly once. Return nothing when the answer is immediate.
  `base` (optional) is the note's own directory, for a provider whose notes
  name their images by a relative path (the local provider's `.assets/`):
  the editor resolves the links against it and the converter measures the
  files through it. Leave it out when every image is an absolute file:// URL.
- `save(path, title, body, cb, options)` → `cb({ error, warning, conflict, confirmation, version, merged })`
  `options` is optional; `view` identifies the captured document's baseline,
  and `resolution` carries explicit choices from the conflict view.
  A merge-aware provider returns `{error, conflict}` when a
  save needs review and must validate the choices against a fresh remote read.
  For a write requiring consent, return `{error, confirmation: {message, action, token}}`
  before writing. Cancel leaves the draft in the editor. Accept submits
  the draft again with the token in `options.confirmation`. The provider
  checks it against both the fresh remote source and the requested edit.
  The shared [Python merge library](../lib/notemerge/README.md) implements the
  algorithm, conflict protocol, editing baselines and private recovery storage.
  Providers own format conversion, account identity and conditional writes.
  The OneNote provider and the local notebooks use it. Existing providers can
  ignore `options` and retain their four-argument function.
  `version` is the note's change marker as this save left it — the value its
  row shows from now on. Answer it: without one the host takes the row's
  version when the save lands, which is the one from before it, and reloads
  the note as changed elsewhere once a listing shows the new one.
  `merged: true` says the save wrote more than the editor's text (another
  copy's edits merged in); the host then keeps no copy of the document as
  saved, and the provider's `noteChanged(path)` brings the rest in.
  Call `cb` exactly once, always. A save superseded by a newer one answers
  `{}`: the newer save contains this one's intent and answers for it. A save
  you could not send at all — your lane emptied by a sign-out, your provider
  being turned off — answers `{ error }`: nobody else will write that text,
  and the host marks the note unsaved and says so rather than showing it as
  saved (see `unsentSave` in `services/providers/LaneProvider.qml`, the base
  the built-in request-lane providers extend). The host
  counts saves in flight per note, and a save that is never answered is one
  that looks unfinished for ever.
  Change your own model when the backend has changed, not before: the host
  keeps the draft of a save in flight and shows it if the note is reopened
  meanwhile, so nothing waits on your model — while a model that moves
  first serves a failed save's text as the stored note and shows a failed
  delete as done. The local provider commits after the file is written;
  Sticky Notes and Notion after Graph or Notion has answered.
  A `body` from a provider with `canImages` may contain `![alt](file:///…)`
  pointing either at a file the provider itself cached on `load()` (the same
  picture, already on the backend) or at a freshly pasted file staged in
  `~/.cache/omarchy/note-note-paste/` (a picture to upload). Telling the two
  apart is the provider's job — see `plugins/org.note-note.onenote/onenote.py`, which
  keeps an index of what it cached and hands unchanged pictures back to the
  backend by reference rather than uploading them again, and
  `plugins/org.note-note.local/images.py`, which copies staged pastes into `.assets/`
  beside the note and makes the links relative.
- `noteEdited(path)` (optional) — the open note has just been changed, and
  the change is not written yet. **When it gets written is yours to decide.**
  The host says only that it happened; keep whatever schedule your backend
  wants — a short pause for a local file, a longer one for a note that costs a
  request, a longer one still while your lane is cooling, or nothing at all
  until something you are waiting for arrives — and emit `saveRequested(path)`
  when you want the write. It is called on every edit, so debouncing is the
  usual shape and the one every built-in provider takes: see the
  `saveRequested` signal, `noteEdited` and the `Timer` beside them in
  `services/providers/LaneProvider.qml` (the local provider has its own,
  with a shorter pause, near the top of its `Provider.qml`).
  Implement neither this nor `saveRequested` and your notes are written on the
  host's own default pause (1500 ms), so a provider that does not care about
  the question still autosaves.
- `noteOpened(path)` (optional) — the user chose that note; it is now the one
  on screen. The host keeps its own record of the note last chosen in each
  tab and needs nothing from you for it; take this only when the tab is not
  the unit you want to answer by. OneNote does, because its `notebookTabs`
  setting turns one tab holding every notebook into a tab each and back, so
  it remembers per notebook instead, keeps that in its `saveState()` and
  emits `persistRequested()` when it moves. Notes the app put on screen
  without the user choosing them — a search landing on its first hit — are
  not reported here.
- `defaultNote(key)` (optional) → the path a tab should open with, or `""`
  for none. `key` is the section's own key, the one you gave it in
  `sections` — the same shape `setOrder` receives, never the host's composite
  tab key. Asked when that tab becomes the open one — on a switch and at
  startup — and asked again on every rebuild until it can be answered, so a
  note whose row has not listed yet is opened when it arrives rather than
  lost. Answer `""` and the tab opens empty; the host never falls back to
  picking a note of its own. Implement neither this nor `noteOpened` and your
  tabs open on the note last chosen in them, which is what the host remembers
  for everyone (a provider that implements `defaultNote` is not remembered by
  the host as well: the entry would never be read).
- `create(target, cb)` → `cb({ path, error })`. A provider may list an editable
  provisional note and answer immediately, then create its remote page in the
  background. Keep saves and deletes behind that creation, retain the draft on
  failure, and use `notePathChanged` when the permanent identity arrives.
  Keep a provisional note through an account change too: the host may hold
  unsaved text for its path, and its row is the only way back to it. Report a
  failed creation to the saves and deletes waiting on it; with none waiting,
  on the status line.
- `remove(path, cb)` → `cb({ error })`. A delete the lane never sent — cancelled
  by a sign-out or the provider going — answers `{ error }` like an unsent
  save: nothing removed the note, and `{}` would show it as gone.
  For immediate deletion, hide the row and answer `cb({ pending: true })`.
  Keep the row's content and order while the remote request runs; on failure,
  restore the row. Report the final outcome with `noteDeletionFinished`, after
  the remote request settles — an account change does not settle it. A note
  that has no row yet is deleted all the same. The host reports every failed
  delete, so do not report one on the status line as well.
- `createSection(name, cb)` → `cb({ key, target, error })`. `key` is the new
  section's key; the host opens it as the active tab. `target` is optional — the
  create target for a first note in it (the same string your `new` row carries),
  and the host makes that note when you give one. Have the section listed before
  you call back, or the tab it opens will be empty.
- `action(id, value, sectionKey)` — footer actions include the name a `prompt`
  asked for and the section; inline actions supply only the id. Extra arguments can be ignored.
- `rowAction(path, id, value, cb)` (optional) → `cb({ error?, removed?, pending? })` —
  an item of a row's `menu` (see "Row menus"); needed only by a provider
  whose menus hold more than `command` items.
- `toggleTree(id)`
- `recording(source, title, cb)` (optional) — fetch one recording for
  playback, when someone presses Play on it; never fetch recordings with a
  note. `source` is the `<audio src>` the note holds; answer
  `cb({ url })` with a private `file://` copy of its bytes, or
  `cb({ error })`. A provider without it cannot play recordings that are not
  local files, and the player says so.
- `revealPath(path)` (optional) — unfold whatever tree state hides this
  note's row, and rebuild, so the row exists on screen. The host calls it
  when a search ends on a note, then scrolls to the row; a provider whose
  rows never fold simply leaves it out.
- `search(query, cb)` (optional) — content search: call back with
  `{ paths: [...] }`, the paths of notes whose *body* contains `query`,
  case-insensitively. The host matches titles and previews itself on every
  keystroke; once the typing pauses it asks this for what only the backend
  can see, and folds the answer into the same result set (rows, tab hit
  counts). Whether bodies are searched at all is the host's decision, made
  by asking or not asking — a provider is never called just to say no.
  Call `cb` exactly once per call, an empty list included: the host shows
  a "searching…" state until every asked provider has answered. Best-effort
  by design: answer with what the backend can — an empty list when it
  cannot — and the host says nothing either way, since title matching has
  already answered something. Paths not in the current `sections` are
  ignored, and a reply to text no longer in the field is discarded, so a
  slow answer is always safe. Leave it out and the provider's notes are
  searched by title and preview alone (Notion does: its public API searches
  titles only, and fetching every page's blocks per keystroke is not a
  search).
- `searchChanged()` (optional signal) — searchable content or its coverage
  changed. The host updates the coverage and, if a query is open, coalesces
  another `search()` call to this provider. Each call still gets exactly one
  callback. An older answer to the same query cannot replace the newer one.
- `searchStatus(sectionKey)` (optional) — a short coverage/status string for
  the current provider section, or `""` when no notice is needed. The host
  displays it below the result count. Incomplete coverage keeps an empty
  result from appearing to be a complete content search. OneNote reports
  initial indexing, refreshes, unavailable pages and pauses here.
- `reorder(scope, ids, callback)` — persist a declared reorder group; see above
- `setOrder(sectionKey, paths)` — legacy ordering hook
- `crumb(path)` → string for the editor's description line
- `storageLabel(path)` (optional) → status-bar storage location, such as a
  local filename; omitted means no storage label. Save state is shown separately.
- `createTargetFor(path)` → target for Ctrl+N while `path` is open, or ""
- `restoreState(obj)`, `saveState()` → obj (kept in the host's state file)
- `watch(on)` (optional) — the app became visible / hidden; start or stop
  whatever event source is cheap (the local provider runs one `inotifywait`).
- `poll(currentPath)` (optional) — called every 20 s while the app is
  visible with the path of the open note; do the cheapest check for external
  changes (one small request), or nothing. A provider whose backend has no
  trustworthy change marker (OneNote) may re-read the open note and emit
  `noteChanged(path)`; the host reloads it if it has no unsaved edits.

## Signals

- `updated()` — sections/rows changed; the host rebuilds the list.
- `statusRequested(string text)` — a transient message in the header.
- `noticeRequested(string title, string text, string code, var actions)` /
  `noticeCleared()` — full-pane message (actions: `[{ label, icon, action }]`).
- `viewRequested(string title, var component, var props)` / `viewCleared()` —
  show a provider-supplied QML `Component` in the note pane, with `props`
  assigned to it once loaded. This is how a provider does its own **setup**
  and **settings**: it builds the form (the shell's `qs.Ui` controls are
  available: `TextField`, `Button`, `Toggle`, …), validates, stores its
  values and secrets itself (e.g. an owner-only file under
  `~/.local/state/omarchy/`), then emits `viewCleared()` and `updated()`.
  A provider that is not configured should show a `Set up…` action row in its
  section and open the view from `action(id)`; a `Settings…` row can reopen it.
- `persistRequested()` — ask the host to persist `saveState()`.
- `notePathChanged(string previous, string next, var view)` (optional) — a
  provisional note acquired its permanent path and editing baseline. Replace
  its provider row and cached body before emitting this, then emit `updated()`.
  The host transfers the open note and pending saves without reloading the
  editor, preserving its content, caret and undo history. Callbacks already
  accepted under the previous path still settle the same draft. Update paths
  in the provider's own saved state too.
- `noteDeletionFinished(string path, var result)` (optional) — settle a delete
  previously accepted with `{ pending: true }`, using `{}` on success or
  `{ error }` on failure. Emit this exactly once, after restoring the provider
  row on failure and before `updated()`. The host keeps the deleted note's
  unsaved document until this arrives, restores its draft on failure, and
  drains pending deletes before closing or replacing the provider. The user
  can continue editing other notes while the request runs.
- `saveRequested(string path)` (optional) — write that note now: the host
  takes the editor's text and calls your `save()` with it. Emit it whenever
  your schedule says so, having been told by `noteEdited(path)`.
  It is answered only for the note that is open, because the text being
  written is the editor's, and it is free to arrive late or never: a note the
  user has moved away from or closed the window on has already been written
  by then, one they deleted has had its edits dropped with it, and a request
  to write a note with nothing pending does nothing. So you never have to
  cancel a schedule — let it fire.

## Setup and settings

Setup is the provider's business end to end — the host never sees
credentials or settings. Typical shape:

```qml
readonly property bool configured: settings.url !== ""
function rebuild() {
  var rows = configured ? noteRows() : [{ kind: "action", path: "setup", title: "Set up…", icon: "󰒓" }]
  ...
}
function action(id) { if (id === "setup" || id === "settings") viewRequested("Nextcloud Notes", setupView, { current: settings }) }
Component { id: setupView; Column { property var current; TextField { … } Button { onClicked: { save(); root.viewCleared(); root.refresh() } } } }
```

## Example

`examples/hello/` is a complete minimal provider package: one section,
notes kept in its own state, and a setup screen of its own. Copy the entire
folder to `~/.config/notenote/plugins/hello/`, enable `org.example.hello` in
Settings, and restart. Package roots/resources cannot be symlinks. Put
`focus: true` on the field that should receive the keyboard when a view
opens; the host focuses the view once it is in the scene.

## Limits

Everything a provider reads is the provider's responsibility to bound — file
sizes, HTTP response bodies, list lengths, cached downloads — before it
reaches the host. The host never reads provider data from disk or network
itself; it only retains what `sections` and `load()` hand it, so an unbounded
provider means unbounded shell memory. Each built-in declares its limits at
the top of its files (`MAX_NOTE_BYTES` in `plugins/org.note-note.local/notefile.py`,
`MAX_*` in `sticky.py` / `onenote.py`); a note that is too large should be
listed but fail `load()` with an explanatory error, or return an explanatory
body with `editable: false`. It must never become an editable partial note. Read a file once with a hard ceiling and use those bytes — a
size check followed by a separate open is not a bound, because the file can
change in between. For local files use `lib/readfile.py` (one descriptor,
no symlink following, regular files only, capped, with a deadline), as the
local provider and the host's own state file do.

## Services

### `services.requests` — the request queue

Everything a provider asks of a network backend goes through a **lane**: a
queue that orders the requests, coalesces the ones that make each other
pointless, runs a few at a time, and parks the whole lane when the backend
says it has had enough. One lane per *rate key*; the host owns them, so a lane
outlives the provider that asked for it (a provider is destroyed and rebuilt
when its settings change, and a backend's cooldown must survive that).

```qml
property var rq: null
Component.onCompleted: { if (services && services.requests) root.rq = services.requests.queueFor("my-api", root) }
Component.onDestruction: { if (services && services.requests) services.requests.cancelOwner(root) }
```

- `services.requests.queueFor(key, provider)` → the lane for `key`, made on
  first ask. `provider` is optional and only used to name it in a status
  message ("OneNote is rate-limited — retrying in 40s").
- `services.requests.cancelOwner(owner)` → answer everything queued or
  running for that owner, across every lane, as cancelled; a running job's
  own answer, should it still come, is ignored. Call it on destruction and
  on sign-out.

A lane exposes `depth`, `writeDepth` (the accepted writes among them, which a
close and a settings change wait on), `cooling`, `cooldownRemaining`, `paused`
(the host sets it while the window is hidden), `settling` (the host sets it
while an operation holds the open note still and waits for the accepted
writes), `holdUntil` (yours to set: see `held` below) and the signal
`updated()`, plus:

```qml
var handle = rq.enqueue(opts, start, settled)   // handle.cancel(), handle.promote()
rq.cancelOwner(owner)
```

`handle.promote()` moves a queued background job to interactive priority —
a section the user just unfolded, say — and does nothing once it runs.

| `opts` | meaning |
|---|---|
| `key` | what may not overlap itself. Jobs sharing a key run strictly in order, oldest first, whatever their priority — a page's save and its delete share one, so a delete can never overtake the save it supersedes |
| `mode` | what a newcomer does to a **queued** job of the same key. `append` (default) nothing; `replace` supersedes it, because the newer job contains its intent (a newer save of one page); `dedupe` joins it, so three asks for one listing are one request |
| `priority` | `0` interactive, `1` background. 0 dispatches first, and a background job never takes the lane's last slot, so a keystroke never waits behind a poll |
| `owner` | your provider, for `cancelOwner` and for the round-robin that stops one provider starving another |
| `flush` | this is a **write**. Writes keep draining while the window is hidden; ordinary reads do not |
| `runWhenPaused` | explicit background work such as content indexing may run while the window is hidden. It remains cancellable read work and still obeys priority and service cooldowns |
| `held` | this job waits for the lane's `holdUntil` (wall-clock ms) before it runs, so that a newer one of its key can `replace` it meanwhile: a save spaced from the last one, for a backend whose requests are rationed. Set `rq.holdUntil` as your backend answers how long the next write should wait; it is read when the job could run, so a save queued behind one in flight waits out what that one asked for. The hold ends whenever nothing newer can come: while the lane is `paused`, the window being hidden, and while it is `settling`, so a row action or a settings change never waits out a hold. A provider that puts a request of its own off until its writes are done ends its hold for as long (OneNote, `afterWrites`) |
| `label` | a word for warnings |

`start(ctx)` begins the work and calls `ctx.done(result)` **exactly once** — a
second call is ignored, so a script that answers twice cannot double-deliver.
`ctx` also carries `key`, `label` and `attempts`.

`settled(result, info)` is the answer, with
`info = { superseded, cancelled, attempts }`. **Every enqueue is answered
exactly once** — delivered, superseded, or cancelled. `result` is `null` when
the job never ran (superseded or cancelled); handle that case, because a
provider that never hears back is a note that silently did not save.

A lane need not be for a backend. OneNote keeps a second one,
`onenote-drafts`, for the step of a save that asks nothing of OneNote
(keeping the text on the device before it is written to the page): the same
ordering, replacing and exactly-once answers, with no budget behind it and
nothing that parks it. A built-in provider that accepts writes outside its
own lane this way sets `writingAside` (`LaneProvider.qml`) while it has any,
so its `writeBusy` counts them.

**The result decides what happens next.** `ctx.done()` is given whatever the
script printed, and the lane reads one field of it:

| `kind` | what the lane does |
|---|---|
| `"throttled"` | park **the whole lane** until `retryAfter` seconds have passed (10s → 20s → 40s → 60s when the field is absent), then re-run this job at the head of the queue. Retried for as long as the app is open |
| `"transient"` | re-run **this job only**, after 2.5s and then 5s; the third answer is delivered whatever it says. A throttle's re-run spends none of these |
| anything else | delivered as it stands — including a plain `{ "error": … }`, which is what every script answered before this existed |

### Microsoft retry policies

A script names its own budget and scopes once with `msgraph.configure()`.
What the library cannot answer it raises as `msgraph.GraphError`, carrying
the `kind` above; the script's entry point (`run()`) turns it into the JSON
error line, and nothing in the library writes to stdout on a script's behalf.
Microsoft adapters pass a `msgraph.RetryPolicy` through `graph()`, `http()`,
or `request()`: `REPLAY` permits repeating a safe read, `RESTART` returns a
retry signal so the job fetches and merges again, and `NEVER` returns an
uncertain response without retrying. Reads default to `REPLAY`, other methods
to `RESTART`; creates, uploads, and partial-write handlers explicitly use
`NEVER`. A 503 records the account cooldown under every policy. A 429 is an
explicit rejection and can be retried under any policy. Do not turn an
uncertain mutation into a `throttled` or `transient` job result unless a new
run can reconcile its outcome before writing again. A job of several writes
records each accepted one before sending the next: OneNote commits the body
to its merge journal (`accepted_fields=("body",)`) before the title request,
so a title throttled into a rerun finishes the title, and the rerun merges
against the body it wrote rather than sending it again.

`request()` sends a bearer token only to a `msgraph.graph_url()` — https to
exactly `graph.microsoft.com`, no userinfo or port, a `/v1.0/` path with no
dot segment or fragment — so an absolute URL taken from a response, such as
an `@odata.nextLink`, is checked before it is signed. Every request goes
through `msgraph.OPENER`, which answers a redirect with its 3xx instead of
following it. Each attempt's `timeout` is a deadline for its whole answer,
error bodies included.

`notion.api()` follows the same rule. A 429 is sent again in place, whatever
the request; a 503 records the cooldown, and only a GET is sent again in
place. Another request that meets a 503 follows `transient_5xx`: a page
update parks the lane as `throttled` and runs again, since it reads the page
afresh and replaces every block, while a create passes `transient_5xx=False`
and its 503 is delivered as the error it is.

### Rate keys

Each provider paces against its own key, and shares none: a OneNote throttle
parks OneNote while Sticky Notes keeps listing. A provider that calls more
than one Microsoft service keeps a key for each, since Microsoft limits each
service on its own. Pick your own key; these are the built-ins'.

| key | used by | windows |
|---|---|---|
| `graph-onenote` | `onenote.py`'s OneNote API requests, images included | (60s, 100) and (3600s, 350) — Microsoft allows 120/min and 400/hr per app+user |
| `graph-onenote-drive` | `onenote.py`'s OneDrive requests: a section's file and its preview, a shared notebook's item, the changed sections and a shared section's change marker ([OneNote changes](onenote-changes.md)); `msgraph.budget_for` routes them by path | (60s, 100) and (3600s, 350) — OneDrive's own limits apply, not OneNote's |
| `onenote-web` | OneNote's web revision service (`services/microsoft/onenote_web.py`): list levels and edits, blank lines, page order | (60s, 100) and (3600s, 350) — Microsoft publishes no limit, so it is held to OneNote's |
| `graph-onenote-section-order` | optional OneDrive metadata | (60s, 30) and (3600s, 180); throttles fall back to alphabetical sections without parking the normal note lane |
| `graph-mail` | `sticky.py` | (60s, 240) — politeness; mailbox limits are far higher |
| `notion` | `notion.py` | (1s, 3) — Notion's published average |
| *(none)* | `login.microsoftonline.com` | unpaced: signing in must never wait behind a Graph cooldown |

### `lib/ratelimit.py` — the other half

The lane orders *jobs*; one job is one script run, which can be forty HTTP
requests the lane cannot see. `lib/ratelimit.py` paces those, across every
process at once (`flock`'d sliding-window counters under
`~/.cache/omarchy/note-note-rate/`), and an external provider may import it:

```python
import ratelimit
with ratelimit.slot("my-api", [(60, 100)]):
    ...one request...
```

It admits by rolling **count**, not by a fixed gap, so a burst under budget
runs at full speed; it caps concurrent requests per key at 4 across all
processes; and it sleeps only **short** waits (up to `PACE_TIMEOUT`, 20s).
Anything longer is not slept out in a script the user cannot cancel — it
raises `Throttled`, which your `main()` reports as the JSON above and the lane
waits out instead. Two layers, one wait, never both.

```python
except ratelimit.Throttled as t:
    fail("rate limited", kind="throttled", retry_after=t.retry_after)
```

The same state file says where a budget went. A script names what its
process is doing once, `ratelimit.doing("save")`, and every request it is
admitted for is counted under that name, by the hour, for two days:
`ratelimit.usage(key)` answers `{hour: {name: requests}}`. OneNote counts
each run under its command, and `onenote.py usage` prints its three budgets
that way ([testing](testing.md#where-the-budget-goes)). A process that names
nothing is counted as `unnamed`.

And it says how far apart to repeat an operation that costs requests:
`ratelimit.spacing(key, windows, cost)` is 0 while less than half of every
window is spent, and past that the seconds that spread what is left, less a
reserve, until the window gives requests back. `ratelimit.spent(key)` is
what this process has been admitted for, which is what its operation cost.
OneNote answers every save with that wait, and its lane holds the next save
for it (`held`, above).

### `services.microsoft`

`services.microsoft.create(providerId, scopes, clientId)` returns an account
of the provider's own (see `services/microsoft/Account.qml`): it signs in
through the provider's own app registration — `clientId`, the application
(client) id of an Entra public client that allows personal and work accounts;
every provider brings its own and none is shared — into its own token file
(`~/.local/state/omarchy/note-note-ms-<providerId>.json`), for only the
Graph `scopes` it asked for — so nothing about one provider's account
touches another's. It exposes `configured`, `signedIn`, `loggingIn` (a sign-in is
under way), `account`, `hasScope(s)`, `login()`, `relogin()`,
`cancelLogin()`, `logout()`, `refresh()`, `env` (environment for
processes that run `msgraph.py`-based scripts), `scriptDir`, and the signals
`updated()`, `signedOut()`, `statusFailed(error)` and `signOutFailed(error)`.
`updated()` fires for every answer; `signedOut()` is the transition — a
status answer of signed out, or a sign-out the script confirmed — and is the
one signal on which to throw the account's caches and queued work away. A
probe that could not answer leaves the sign-in as it was and fires
`statusFailed` instead: say it on the status line, and do not read it as
signed out. `msgraph.py logout` answers `{"ok": true}` only once the token
file is gone (one already absent counts); a token it could not delete is an
error, and so is a script that crashed or answered anything else. The
account then stays signed in, drops a pending `relogin()`, and fires
`signOutFailed`, which the host shows as a notice. The host renders the
device-code screen for any account it created. What providers share is only the code. A user who prefers a
registration of their own gives it to your provider alone, in
`~/.config/omarchy/note-note.json` as
`{"microsoft": {"<providerId>": {"clientId": "…", "tenant": "…"}}}`.

An account may declare `optionalScopes` (space-separated): scopes a grant may
lack and still renew. `login()` requests every scope declared in `scopes`,
optional ones included. The process environment excludes optional scopes from
the required renewal grant. Only already-granted optional scopes are renewed,
and a rejected optional refresh is retried with required scopes, so a sign-in
from before a provider asked for a scope keeps working. The provider decides
when to ask for a new sign-in. `login()` while signed in, unlike `relogin()`,
does not sign out first: when Graph shows the new sign-in is the same user as
the current one, the account keeps its `cacheSession`, so the provider's
caches, drafts and running jobs survive; any other sign-in starts a new
session. The account's `env` includes `NOTE_NOTE_MS_OPTIONAL_SCOPES`.

OneNote requests `Notes.ReadWrite` and `Files.ReadWrite`, and treats
`Files.Read` and `Files.ReadWrite` as optional during renewal. Its notes stay
readable on an older grant; its list asks to sign in again until the grant
holds `Files.ReadWrite`, which section order, page order and blank-line
removal need. Unavailable section-order metadata falls back to alphabetical
sections.


### Retirement and process ownership

A provider may expose `busy` while it owns active operations outside the host's
request queue. The settings controller drains accepted writes and this busy
state before destroying an instance; it leaves the instance intact if a note
cannot be saved. `notebookTabs` is a presentation change and calls `rebuild()`
on the existing provider. Other setting changes replace the drained instance.

Expose `writeBusy` separately for accepted mutations, including queued writes.
The standalone window waits for this state and host-queued writes when closing;
background reads must not keep it open. Providers without `writeBusy` retain
the conservative `busy` behavior. After saves settle, the native host disposes
providers while their request lanes are still alive, stopping remaining read
processes before exiting. Failed saves keep the window and draft open.

Use `services/processes/ProcessRunner.qml` for framed script requests. It sends
stdin after startup, waits for both output and exit, and settles failure,
cancellation or timeout exactly once. Streaming device-code sign-in remains a
separate protocol. An editable file is read through `lib/readfile.read_document`,
which answers with either the complete UTF-8 text, its byte count and version,
or an explicit error — never a partial note. The local provider's
`operations.py read` splits that text the one way its format is split
(`plugins/org.note-note.local/notefile.py`, which the listing, the search and the save
share): a front-matter line the app does not own is kept and written back.
A note with CRLF or lone-CR line endings, or a leading UTF-8 byte-order
mark, reads exactly like one with LF; a save writes the app's own format,
LF without a mark.
