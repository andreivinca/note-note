// Shared application state and UI composition. Launchers supply windows
// and platform services; providers own note storage and backend behavior.

import QtQuick
import "design"
import "design/controls"
import "services/platform"
import "services/processes"
import "ui"
import "ui/TabColors.js" as TabColors
import "services/shortcuts" as Shortcuts
import "services/clipboard" as Clipboard
import "services/markdown" as Markdown
import "services/microsoft" as Microsoft
import "services/requests" as Requests
import "services/notes" as NoteServices
import "services/notes/sidebar.js" as Sidebar
import "services/notes/ordering.js" as Ordering
import "services/providers" as ProviderServices
import "services/files" as Files
import "services/settings" as SettingsServices
import "services/extensions" as Extensions
import "services/themes" as Themes
import "services/commands" as Commands
import "ui/commands" as CommandUi
import QtQuick.Window

// Providers implement the same contract in both hosts. Built-in providers
// live in plugin packages; legacy external directories use a compatibility adapter.
Item {
  id: root
  property bool supportsOverlay: false
  property Item contentHost: root
  // The application's version, as its host knows it: About shows it.
  property string version: ""
  // A close under way: the UI is already closed, and the host exits once
  // every accepted write has answered (finishClose). Opening ends it.
  property bool closing: false
  property bool initialized: false
  readonly property string statePath: Platform.stateDir + "/note-note.json"
  readonly property alias configPath: settingsStore.path
  property bool opened: false
  onOpenedChanged: {
    if (!opened) {
      commandPalette.requestClose()
    }
  }
  property bool detached: !supportsOverlay
  // The sidebar width the user dragged the splitter to, in pixels, kept
  // across runs. 0 means they never did, and the default width stands.
  property real listWidth: 0
  // The sidebar folded away behind the view bar's toggle, kept across runs.
  property bool listCollapsed: false
  property bool deleteConfirmOpen: false
  property bool aboutOpen: false
  // Which page stands in for the workspace, by name — "" while the notes
  // themselves are on screen. A name rather than a flag each, so two pages
  // cannot both believe they are the one being looked at.
  property string page: ""
  readonly property bool pageOpen: root.page !== ""
  property string filterText: ""
  property string statusText: ""
  // Who said it: a message that refreshes itself (the rate-limit countdown)
  // replaces only its own text, never another's.
  property string statusKey: ""
  // The status bar's provider badge follows the active notebook.
  property string sourceName: "Note Note"
  property url sourceLogo: ""
  property color sourceBase: "transparent"
  readonly property color sourceInk: sourceBase.a > 0 ? Qt.tint(foreground, Util.alpha(sourceBase, TabColors.inkAlpha())) : foreground
  // Current note. `loadingNote` guards against editor change signals firing
  // a save while a note is being swapped in.
  property alias currentPath: session.currentPath
  property alias loadingNote: session.loadingNote
  // The open note's load ended in an error and the pane is showing nothing.
  // Retried on the next open() — a queued read is dropped when the window
  // hides, so this is the ordinary way a hidden window ends a load.
  property alias loadFailed: session.loadFailed
  property alias dirty: session.dirty
  // The open note's crumb, its tab, and that tab's search coverage, as the
  // chrome shows them. A provider's model changes by its `updated()` signal,
  // not by a property a binding could follow, so these are published where
  // they change: every rebuild, a note opened (onCurrentPathChanged), a
  // provider's searchChanged.
  property string currentCrumb: ""
  property string shownKey: ""
  property string shownSearchStatus: ""
  onCurrentPathChanged: root.currentCrumb = crumbOf(root.currentPath)
  property alias loadingPath: session.loadingPath
  // Shares the [menu] surface tokens, so a theme that styles the launcher
  // styles this too.
  property color background: Colors.menu.background
  property color foreground: Colors.menu.text
  property color borderColor: Colors.menu.border
  // The overlay card paints its rounded background and border under the
  // content, and clips nothing: chrome that sits flush in a corner would
  // square it off. So the flush pieces round their own corners to nest
  // inside the border's arc — the card's radius minus the border they are
  // inset by. Zero when detached: there the window is square and the
  // compositor does the rounding.
  readonly property real chromeRadius: detached ? 0 : Math.max(0, Style.cornerRadius - Math.max(1, Style.space(2)))
  property color scrim: Colors.menu.scrim
  property color accent: Colors.accent
  // The document and chrome share a bundled sans-serif family in four faces.
  readonly property string noteFont: nimbusSans.name
  readonly property string interfaceFont: nimbusSans.name
  // The type scale, hung off the shell's base size so it follows the
  // theme. Three steps: the note's text stands a step above the chrome
  // around it (sidebar, tabs), and the view bar's captions a step below,
  // so the eye lands on the note first.
  readonly property int noteFontSize: Math.round(Style.font.baseSize * 1.25)
  readonly property int chromeFontSize: Style.font.subtitle
  readonly property int captionFontSize: Style.font.bodySmall
  // ── services & providers ────────────────────────────────────────────
  // Providers get their own Microsoft sign-in (own registration, own token,
  // own scopes) from the shared service code:
  // services.microsoft.create(providerId, scopes, clientId).
  property var accounts: []
  // Links use the theme accent blended with its text color for readable ink.
  readonly property string linkColour: Colors.token("editor.link").toString()
  // A quote keeps the theme's own ink at reduced strength; the editor draws
  // the classic bar beside it and the rounded slab behind a code block
  // (NoteEditor, block decorations). The document's own code background is
  // only the dialect's marker for "this block is code", so it is passed
  // fully transparent — presence is all anything reads back, and Qt Quick
  // paints even a faint one unevenly (first block only, measured on 6.11).
  readonly property string quoteInkColour: Colors.token("editor.quoteForeground").toString()
  readonly property string codeBackgroundColour: "transparent"
  // Native display styling paints the inline-code chip. A script-only host
  // cannot, so there the chip's colour is written into the document; such a
  // host keeps the System theme, so that colour is the system's.
  readonly property string codeChipColour: editor.canColorText
    ? "transparent" : Colors.token("editor.inlineCodeBackground").toString()
  readonly property var services: ({
    "platform": Platform,
    "style": Style,
    "colors": Colors,
    "processes": {
      "create": function(owner) {
        return processRunnerComponent.createObject(owner)
      }
    },
    "microsoft": {
      "create": function(owner, scopes, clientId) {
        return root.createMicrosoftAccount(owner, scopes, clientId)
      }
    },
    "requests": {
      "queueFor": function(key, provider) {
        return root.queueFor(key, provider)
      },
      "cancelOwner": function(owner) {
        root.cancelQueuedFor(owner)
      }
    }
  })
  // ── request queues ──────────────────────────────────────────────────
  // One lane per rate key, made on demand and owned by the host rather than
  // by the provider that asked for it. That is deliberate: a provider is
  // destroyed and rebuilt whenever its settings change, and a backend's
  // cooldown has to outlive that — the service is throttling the account, not
  // the QML object. See services/requests/RequestQueue.qml.
  property var queues: ({})
  property var queueList: []
  property var queueNames: ({})
  readonly property bool anyCooling: root.coolingQueue() !== null
  property var providers: []
  property var providerState: ({})
  property bool providersLoaded: false
  // id -> Provider.qml url, built-ins and externals alike, populated once by
  // loadProviders() regardless of enabled state — so re-enabling a provider
  // later never needs a re-scan.
  property var providerUrls: ({})
  property bool stateReady: false
  // ── settings (~/.config/notenote/config.json) ────────────────────────
  // Read alongside the state, not chained after it — a different concern, a
  // different directory. The plugin catalog is read once the settings say
  // which packages are enabled, and loadProviders() waits for all three, or
  // a disabled provider would flash on screen before disappearing.
  property alias config: settingsStore.config
  // The config file is still to be written for the first time: it did not
  // exist when read, and it is written once the providers have loaded.
  property alias configUnwritten: settingsStore.unwritten
  property alias configReady: settingsStore.ready
  readonly property alias settings: settingsStore
  readonly property alias catalog: pluginCatalog
  // ── sidebar rows ────────────────────────────────────────────────────
  property var rows: []
  property var pendingReorders: ({})
  property var footerActions: []
  property int revision: 0
  // Assignments to `rows`, each of which destroys and rebuilds every delegate.
  // Read beside `revision` (rebuildRows calls) it says how many rebuilds
  // produced a list that was already on screen — which should be most of
  // them (docs/testing.md).
  property int rowWrites: 0
  // ── what a tab opens with ───────────────────────────────────────────
  // A tab opens on the note you last had open in it. That is a fact about
  // where the user was rather than about any backend — OneNote's API has no
  // opinion about which page this app showed last — so the host keeps it,
  // once, for every provider including the ones not written yet.
  //
  // A provider with a better answer says so with `defaultNote(sectionKey)`
  // and is believed instead. OneNote keeps its own, per *notebook*, because
  // its notebookTabs setting turns one tab holding every notebook into a tab
  // each and back: keys the host has never seen, about notebooks the user has
  // been reading all along.
  property var lastNotes: ({})       // section key -> the note last open there
  // True while the tab on screen is still owed its opening note: set at
  // startup and on every switch the user makes (setActiveSection), cleared
  // as soon as it is given one or the user picks something themselves. It
  // stays set while a provider is still
  // listing — OneNote answers a second or two after the window is up — so the
  // note is opened when its row arrives rather than lost to the race, and it
  // costs nothing left set for a note that never comes back.
  property bool defaultOwed: true
  // The tab the sidebar is open at, persisted verbatim. It is deliberately not
  // resolved against the live sections here: a provider that has not listed yet
  // (OneNote is async) must not cost the user their tab.
  property string activeSection: ""
  // The tab keys in the order the user dragged the tabs into, persisted. A
  // tab it does not name stands with its provider's (Sidebar.placed).
  property var tabOrder: []
  property var tabs: []
  // Per-tab search hit counts, keyed by tab key — beside `tabs`, not inside
  // them: the counts move on every keystroke, and a Repeater over a plain
  // array rebuilds every delegate when its model changes, so the rail's tabs
  // stay a stable model and only these numbers change under them.
  property var tabMatches: ({})
  property bool switchingTab: false
  // ── content search ────────────────────────────────────────────────────
  // Titles and previews are matched right here, on every keystroke — that is
  // matchesQuery, and it is instant because the rows are already in memory.
  // Note *bodies* are not: they live with the providers, so once the typing
  // pauses, every provider that offers the optional `search(query, cb)` is
  // asked, and the paths it answers with join the same match set the moment
  // they arrive. Hits are kept per provider — a slow OneNote answer must not
  // wipe the local hits already showing — and every answer names the query
  // generation it was asked for, so a reply to text no longer in the field
  // changes nothing.
  property var contentHits: ({})    // provider id -> { path: true }
  // Providers asked and not yet answered, provider id -> true. Replaced
  // wholesale, never mutated, like contentHits — reassignment is what lets
  // searchBusy recompute.
  property var searchWaiting: ({})
  property int searchSeq: 0
  property int searchRequestSeq: 0
  property var searchRequests: ({})
  property var invalidSearchProviders: ({})
  // Is a content answer still owed? True from the keystroke on: the debounce
  // window counts — the ask is coming, just not sent yet — and then each
  // provider's searchWaiting entry until its reply lands. Derived, never set:
  // the search panel reads it to say "searching…" instead of a premature
  // "No match".
  readonly property bool searchBusy: root.filterText.length >= 2 && (contentSearchTimer.running || Object.keys(root.searchWaiting).length > 0)
  // The list's keyboard cursor. Usually it is the open note; Ctrl+up/down
  // stepping onto a section row (kind "tree") parks it there instead — the
  // note stays open in the editor, only the highlight travels. Any real
  // selection pulls the cursor back to the note (selectPath).
  property string treeCursor: ""
  property string deletePath: ""
  // A row's menu item waiting on its confirmation: { row, item }.
  property var rowActionPending: null
  // A name being asked for (`prompt`, `rename`): { message, icon,
  // placeholder, text, confirmText, run(name) }, the field opening on `text`.
  property var promptPending: null
  // The writes that failed while nobody was looking, each said once on the
  // next open(): distinct messages, oldest first.
  property var missedSaveNotices: []
  // ── state ───────────────────────────────────────────────────────────
  // Asked for by anyone whose state moved — a provider through
  // persistRequested, the host itself — and written once per turn of the
  // event loop, however many asked: one selection can move the host's memory
  // and a provider's in the same breath, and that is one write, not two.
  property bool stateWriteDue: false
  readonly property int maxStateBytes: 1024 * 1024
  // Every accepted write has settled: the note's saves, the file store's,
  // the state file's, each lane's, and each provider's own — the moment a
  // close may finish and a settings change may commit. Bound to the state
  // it reads, so those follow the last write rather than poll for it. A
  // provider without `writeBusy` (an older external one) is waited on by
  // its `busy`, which covers reads too (docs/providers.md).
  readonly property bool writesSettled: !session.busy && !files.busy && !settingsStore.busy && !root.stateWriteDue
    && !root.providers.some(function(provider) {
      return provider.writeBusy === true || (provider.writeBusy === undefined && provider.busy === true)
    })
    && !root.queueList.some(function(queue) {
      return queue.writeDepth > 0
    })
  // The close follows the settling — once the notification has completed:
  // the host's answer to readyToClose retires the providers this state
  // reads, and a reaction that writes its own inputs mid-update is a
  // binding loop.
  onWritesSettledChanged: Qt.callLater(root.finishClose)

  signal dismissRequested()
  signal readyToClose()

  // ── shell contract ──────────────────────────────────────────────────
  function open(payloadJson) {
    root.opened = true
    // A close still writing in the background ends here: the workspace is
    // wanted again, so the process stays.
    root.closing = false
    root.deleteConfirmOpen = false
    root.rowActionPending = null
    root.promptPending = null
    root.aboutOpen = false
    root.page = ""
    root.pauseQueues(false)
    // A write that failed while nobody was looking is reported now, once.
    if (root.missedSaveNotices.length > 0) {
      root.showStatus(root.missedSaveNotices.join(" · "))
      root.missedSaveNotices = []
    }
    // A note whose load never landed — the window closed over it, or the
    // backend was busy — would otherwise sit blank and read-only until the
    // user picked something else and came back. Ask again.
    if (root.currentPath && root.loadFailed) {
      root.reloadCurrent()
    }

    // Not while a sign-in is under way: entering its device code means
    // switching to a browser, which can hide and reopen this overlay — that
    // must not wipe the very code the user is about to type in.
    if (!root.accounts.some(function(a) {
      return a.loggingIn
    })) {
      editor.clearNotice()
    }

    for (var a = 0; a < root.accounts.length; a++) {
      root.accounts[a].refresh()
    }
    for (var i = 0; i < root.providers.length; i++) {
      root.providers[i].refresh()
      if (typeof root.providers[i].watch === "function") {
        root.providers[i].watch(true)
      }
    }
    Qt.callLater(function() {
      editor.focusEditor()
    })
  }

  function stopWatching() {
    for (var i = 0; i < root.providers.length; i++) {
      if (typeof root.providers[i].watch === "function") {
        root.providers[i].watch(false)
      }
    }
  }

  function close() {
    root.flushSave()
    root.opened = false
    stopWatching()
    root.pauseQueues(true)
  }

  // A close is final. The UI closes at once (`opened`); the process stays
  // until every conversion and accepted write has answered, and then the
  // host exits (readyToClose), whatever they answered: a write that fails
  // meanwhile is let go, unannounced. Only opening the workspace again, on
  // another launch, ends the close (open).
  function requestClose() {
    commandPalette.requestClose()
    if (root.closing) {
      return
    }
    root.flushSave()
    root.opened = false
    session.cancelLoad()
    root.stopWatching()
    root.pauseQueues(true)
    root.saveState()
    // Last, once the flush and the state write are under way: the close
    // finishes the moment they settle, which may be now.
    root.closing = true
    root.finishClose()
  }

  function finishClose() {
    if (!root.closing || !root.writesSettled || lifecycle.busy) {
      return
    }
    root.closing = false
    root.readyToClose()
  }

  function dismiss() {
    root.flushSave()
    root.opened = false
    stopWatching()
    root.pauseQueues(true)
    root.dismissRequested()
  }

  function releaseProviders() {
    // Dispose dependents while the workspace and its request lanes still
    // have live QML contexts. Their read processes stop with their owners.
    var owned = root.providers.slice()
    for (var i = 0; i < owned.length; i++) {
      root.retireProvider(owned[i])
    }
  }

  function toggle() {
    if (root.opened) {
      root.dismiss()
    } else {
      root.open("{}")
    }
  }

  function setDetached(value) {
    if (!root.supportsOverlay) {
      return
    }

    var next = value === true || value === "true"
    if (next === root.detached) {
      return
    }

    commandPalette.requestClose()
    root.detached = next
    saveState()
    root.showStatus(next ? "Detached — an ordinary window now, so move, resize and tile it as usual" : "Back to the summoned overlay")
  }

  // A page stands in for the workspace, so it is not dismissed the way a
  // dialog is: what closes it is asking to see notes again — its own ✕,
  // Escape, or a notebook tab in the bar above it. Opening one while another
  // is up simply swaps them; there is only ever the one.
  function openPage(name) {
    root.page = name
  }

  function closePage() {
    if (!root.pageOpen) {
      return
    }

    root.page = ""
    // The editor is only just visible again; let the frame that reveals it
    // finish before handing it the keyboard.
    Qt.callLater(function() {
      editor.focusEditor()
    })
  }

  // The page on screen, or null for the notes. One place to ask, so another
  // page is a row in the menu and a line here rather than a flag threaded
  // through the layout.
  function currentPage() {
    if (root.page === "settings") {
      return settingsPage
    }

    if (root.page === "keys") {
      return keysPage
    }

    return null
  }

  function goBack() {
    if (titleBar.searchFocused) {
      if (root.filterText.length > 0) {
        root.clearSearch()
      } else if (!root.detached) {
        root.dismiss()
      }
      return
    }
    if (root.detached) {
      titleBar.focusSearch()
    } else {
      root.dismiss()
    }
  }

  function showStatus(text, key) {
    root.statusText = text
    root.statusKey = text ? (key || "") : ""
    if (text) {
      statusTimer.restart()
    }
  }

  function copyText(text) {
    Platform.copyText(text)
  }

  // An account is its provider's, keyed by the provider's id (`owner`), and
  // goes when the provider does (retireProvider).
  function createMicrosoftAccount(owner, scopes, clientId) {
    var acc = accountComponent.createObject(root, {
      "owner": owner,
      "clientId": clientId || "",
      "scopes": ["offline_access", "User.Read"].concat(scopes || []).join(" ")
    })
    acc.codeReceived.connect(function(code, uri) {
      editor.showNotice("Sign in to Microsoft for " + owner, "Open " + uri + " in a browser, enter this code, and sign in with your Microsoft account. This screen updates by itself once you are done.", code, [{
        "label": "Copy code",
        "icon": "󰆏",
        "action": function() {
          root.copyText(code)
        }
      }, {
        "label": "Copy link",
        "icon": "󰌹",
        "action": function() {
          root.copyText(uri)
        }
      }, {
        "label": "Open sign-in page",
        "icon": "󰖟",
        "action": function() {
          Platform.openUrl(uri)
        }
      }])
    })
    // The "signed in" notice clears itself once the account reports in —
    // and only itself, by the serial the editor handed back.
    var signedInNotice = 0
    acc.loginSucceeded.connect(function() {
      signedInNotice = editor.showNotice("Signed in", "Fetching your notes…", "", [])
    })
    acc.loginFailed.connect(function(error) {
      editor.showNotice("Sign-in failed", error, "", [{
        "label": "Try again",
        "icon": "󰑐",
        "action": function() {
          acc.login()
        }
      }])
    })
    acc.signOutFailed.connect(function(error) {
      editor.showNotice("Sign-out failed", "You are still signed in to Microsoft for " + owner + ": " + error, "", [{
        "label": "Try again",
        "icon": "󰑐",
        "action": function() {
          acc.logout()
        }
      }])
    })
    acc.updated.connect(function() {
      if (acc.signedIn && signedInNotice) {
        editor.clearNotice(signedInNotice)
        signedInNotice = 0
      }
      root.rebuildRows()
    })
    root.accounts = root.accounts.concat([acc])
    // An account knows its own status from birth, not from the next open():
    // a provider made while the window is already open (a settings change)
    // would otherwise sit at "not signed in" until the overlay is summoned
    // again, since open() is the only other thing that asks.
    acc.refresh()
    return acc
  }

  function queueFor(key, provider) {
    if (provider && provider.name) {
      root.queueNames[key] = provider.name
    }

    if (root.queues[key]) {
      return root.queues[key]
    }

    var q = queueComponent.createObject(root, {
      "domain": key,
      "paused": !root.opened,
      "settling": session.locked
    })
    if (!q) {
      console.warn("note-note: could not create a request queue for", key)
      return null
    }
    root.queues[key] = q
    root.queueList = root.queueList.concat([q])
    return q
  }

  function cancelQueuedFor(owner) {
    for (var i = 0; i < root.queueList.length; i++) {
      root.queueList[i].cancelOwner(owner)
    }
  }

  // Hidden: ordinary reads and polls stop. Writes keep draining, and explicit
  // background work such as the search index can continue in the same lane.
  function pauseQueues(paused) {
    for (var i = 0; i < root.queueList.length; i++) {
      root.queueList[i].paused = paused
    }
  }

  // An operation that holds the open note still is waiting for the accepted
  // writes, and nothing newer can be typed meanwhile: no lane holds a write
  // back for a newer one (RequestQueue.qml, settling).
  function settleQueues(settling) {
    for (var i = 0; i < root.queueList.length; i++) {
      root.queueList[i].settling = settling
    }
  }

  // Of the parked lanes, the one with the longest still to wait — or null.
  // Each lane's `cooling` and `cooldownRemaining` are properties, so a
  // binding over this follows them.
  function coolingQueue() {
    var worst = null
    for (var i = 0; i < root.queueList.length; i++) {
      var q = root.queueList[i]
      if (q.cooling && (worst === null || q.cooldownRemaining > worst.cooldownRemaining)) {
        worst = q
      }
    }
    return worst
  }

  // A note's path is its provider's id, a colon, and the rest (docs/providers.md).
  function providerOf(path) {
    return path ? providerById(path.substring(0, path.indexOf(":"))) : null
  }

  function providerById(id) {
    for (var i = 0; i < root.providers.length; i++) {
      if (root.providers[i].id === id) {
        return root.providers[i]
      }
    }
    return null
  }

  // The provider of the open tab. Section keys start with the provider's id.
  function activeProvider() {
    var k = activeKey()
    return k ? providerOfKey(k) : null
  }

  // A provider's entry in config.providers is the host's file, but its keys
  // are the provider's own settings: the ones it declares in `settings`,
  // each a property whose initial value is the default (docs/providers.md).
  // Every declared setting the entry holds is assigned right after
  // creation, verbatim. `enabled` is never assigned (whether the instance
  // exists is what it means), and a key the provider does not declare is
  // not its business — so a hand-edited config cannot break a provider,
  // only miss it.
  function applyProviderSettings(p) {
    var entry = (root.config.providers || {})[p.id] || {}
    var keys = p.settings instanceof Array ? p.settings : []
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i]
      if (!(k in entry)) {
        continue
      }
      try {
        p[k] = entry[k]
      } catch (e) {
        console.warn("note-note: provider", p.id, "setting", k, "was not taken:", e.message)
      }
    }
  }

  // The defaults each provider declared, read off a fresh instance before
  // its settings were applied: the one place a default is written is the
  // provider's own property, and the config file shows it from here.
  property var providerDefaults: ({})
  function recordProviderDefaults(p) {
    var keys = p.settings instanceof Array ? p.settings : [], defaults = {}
    for (var i = 0; i < keys.length; i++) {
      defaults[keys[i]] = p[keys[i]]
    }
    var all = Object.assign({}, root.providerDefaults)
    all[p.id] = defaults
    root.providerDefaults = all
  }

  // The config with this provider's entry filled in from its defaults, so
  // the file shows every setting that applies; what the entry holds wins.
  function withProviderDefaults(cfg, id) {
    var providers = Object.assign({}, cfg.providers || {})
    providers[id] = Object.assign({ "enabled": true }, root.providerDefaults[id] || {}, providers[id] || {})
    return Object.assign({}, cfg, { "providers": providers })
  }

  // A provider is what it was registered as: the instance carries the
  // identity its package declared, and that identity is loaded once.
  function providerRefusal(provider, id) {
    if (!provider) {
      return "could not be created"
    }
    if (provider.id !== id) {
      return "calls itself \"" + provider.id + "\""
    }
    return root.providerById(id) ? "is loaded already" : ""
  }

  function addProvider(id) {
    var url = root.providerUrls[id]
    var comp = Qt.createComponent(url)
    if (comp.status === Component.Error) {
      console.warn("note-note: provider failed:", url, comp.errorString())
      return null
    }
    var p = comp.createObject(root, {
      "host": root,
      "services": root.services
    })
    var refusal = root.providerRefusal(p, id)
    if (refusal) {
      console.warn("note-note: provider", id, refusal + ":", url)
      if (p) {
        root.retireProvider(p)
      }
      return null
    }
    root.recordProviderDefaults(p)
    root.config = root.withProviderDefaults(root.config, p.id)
    root.applyProviderSettings(p)
    p.updated.connect(function() {
      root.rebuildRows()
    })
    if (p.searchChanged) {
      p.searchChanged.connect(function() {
        root.shownSearchStatus = root.activeSearchStatus()
        root.invalidateContentSearch(p)
      })
    }

    p.statusRequested.connect(function(t) {
      root.showStatus(t)
    })
    p.noticeRequested.connect(function(title, text, code, actions) {
      editor.showNotice(title, text, code, actions)
    })
    p.noticeCleared.connect(function() {
      editor.clearNotice()
    })
    p.viewRequested.connect(function(title, component, props) {
      editor.showView(title, component, props)
    })
    p.viewCleared.connect(function() {
      editor.clearNotice()
    })
    p.persistRequested.connect(function() {
      root.saveState()
    })
    // The provider asking for the write it was told about. Answered for the
    // open note only, since the text to be written is the editor's — and it
    // costs nothing when the note has already gone: a switch and a close
    // flush it, a delete drops its edits with it, so flushSave finds nothing
    // dirty either way. That is what lets a provider's schedule fire late
    // without the host having to reach back and cancel it.
    if (p.saveRequested) {
      p.saveRequested.connect(function(path) {
        if (session.resolvedPath(path) === root.currentPath) {
          root.flushSave()
        }
      })
    }

    if (p.noteChanged) {
      p.noteChanged.connect(function(path) {
        path = session.resolvedPath(path)
        if (path === root.currentPath && !root.dirty && !root.saveInFlight(path) && !root.loadingNote) {
          root.reloadCurrent()
        }
      })
    }

    if (p.notePathChanged) {
      p.notePathChanged.connect(function(previous, next, view) {
        session.replacePath(previous, next, view)
        root.replaceRememberedNote(previous, next)
        if (root.deletePath === previous) {
          root.deletePath = next
        }
        root.invalidateContentSearch(p)
      })
    }

    if (p.noteDeletionFinished) {
      p.noteDeletionFinished.connect(function(path, result) {
        session.finishDeletion(path, result)
      })
    }

    if (root.providerState[p.id]) {
      p.restoreState(root.providerState[p.id])
    }

    root.providers = root.providers.concat([p])
    return p
  }

  // Manifest descriptors name provider identities before activation. The
  // catalog has already rejected ambiguous IDs; disabled providers are never
  // instantiated merely to discover their metadata. They are created in the
  // catalog's order, which is the tabs' own until the user drags one
  // (tabOrder).
  function loadProviders(entries) {
    var urls = {}
    for (var e = 0; e < entries.length; e++) {
      urls[entries[e].id] = entries[e].url
    }
    root.providerUrls = urls
    for (var u = 0; u < entries.length; u++) {
      if (root.providerEnabledIn(root.config, entries[u].id)) {
        root.addProvider(entries[u].id)
      }
    }
    root.providersLoaded = true
    if (root.configUnwritten) {
      root.writeFirstConfig()
    }
    if (root.opened) {
      root.open("{}")
    }
  }

  function maybeLoadProviders() {
    if (!pluginCatalog.ready || !root.configReady || !root.stateReady || root.providersLoaded) {
      return
    }

    root.loadProviders(pluginCatalog.providers)
  }

  function providerEnabledIn(cfg, id) {
    var p = cfg && cfg.providers, e = p && p[id]
    return !(e && e.enabled === false); // absent or malformed => enabled
  }

  // The defaults are written once the providers have recorded theirs, so the
  // file shows every known setting from the moment it exists.
  function writeFirstConfig() {
    settingsStore.create(JSON.stringify(root.config), function(result) {
      if (result.error) {
        root.reportSave(result.error)
      }
    })
  }

  // `revision` is the one the edited text was read at; a file that moved on
  // since is not overwritten.
  function applySettingsJson(text, callback, revision) {
    lifecycle.apply(text, callback, revision)
  }

  // What the title bar's Providers submenu lists: every provider the catalog
  // found, in its order, whether it runs or not. One that is off was never
  // created to say its own name, so each goes by its package's.
  readonly property var providerSwitches: pluginCatalog.providers.map(function(descriptor) {
    return { id: descriptor.id, name: descriptor.packageName,
             enabled: root.providerEnabledIn(root.config, descriptor.id) }
  })

  // Whether a provider can be switched just now. A switch saves the settings
  // in force with one provider turned on or off, so no other settings change
  // may be under way, they must be all the file holds, and no Settings edit
  // may be waiting to be saved over them.
  readonly property bool providersSwitchable: !lifecycle.busy && settingsStore.refusal() === ""
    && !settingsPage.dirty && !settingsStore.readError && settingsStore.problems.length === 0

  // A provider turned on or off from the Providers submenu, applied as a
  // Settings save is: it is created, or retired once its writes settle.
  function setProviderEnabled(id, enabled) {
    if (!root.providersSwitchable) {
      return
    }
    var providers = Object.assign({}, root.config.providers)
    providers[id] = Object.assign({}, providers[id], { "enabled": enabled })
    var text = JSON.stringify(Object.assign({}, root.config, { "providers": providers }))
    root.applySettingsJson(text, function(result) {
      if (result.error) {
        root.showStatus(result.error)
      }
    }, settingsStore.revision)
  }

  function retireProvider(provider) {
    root.cancelQueuedFor(provider)
    // Its writes die with it, so their callbacks never come: a group left
    // pending would never settle, and its order would stay projected over
    // the rows of the provider that takes its place.
    Object.keys(root.pendingReorders).forEach(function(key) {
      if (root.pendingReorders[key].provider === provider) {
        root.setPendingReorder(key, null)
      }
    })
    root.providers = root.providers.filter(function(p) {
      return p !== provider
    })
    // Its Microsoft account goes with it: left in the list, it would cost a
    // status process on every open, and a rebuild on each of its updates,
    // for nobody.
    root.accounts = root.accounts.filter(function(a) {
      if (a.owner !== provider.id) {
        return true
      }

      a.destroy()
      return false
    })
    var waiting = Object.assign({}, root.searchWaiting)
    delete waiting[provider.id]
    root.searchWaiting = waiting
    delete root.invalidSearchProviders[provider.id]
    provider.destroy()
  }

  // Back in the catalog's order after a settings change, so a provider
  // created again takes its tabs' places rather than the end.
  function reorderProviders() {
    var ids = pluginCatalog.providers.map(function(descriptor) {
      return descriptor.id
    })
    root.providers = root.providers.slice().sort(function(a, b) {
      return ids.indexOf(a.id) - ids.indexOf(b.id)
    })
  }

  // A provider turned off gives up its tabs' places, and they come last
  // when it is turned on again.
  function forgetTabsOf(provider) {
    root.tabOrder = Sidebar.without(root.tabOrder, root.providerTabKeys(), provider.id)
  }

  // The one place `rows` is written, so the count means what it says.
  function setRows(out) {
    root.rows = out
    root.rowWrites++
  }

  // `request` is { group, ids, provider }; null settles the group's entry.
  function setPendingReorder(key, request) {
    var pending = Object.assign({}, root.pendingReorders)
    if (request) {
      pending[key] = request
    } else {
      delete pending[key]
    }
    root.pendingReorders = pending
  }

  // A drag's result, handed to the group's provider to persist. Until it
  // answers, the order is a pending projection over the provider's rows
  // (projectReorders), and every publication of it goes through
  // rebuildRows, which is what keeps the list's scroll position. A drag
  // while an order is still saving is taken the same way: its order is the
  // one on screen from then on, and the provider is handed it as well,
  // to save after the other.
  function reorderItems(group, ids) {
    var provider = group ? root.providerById(group.provider) : null
    if (!provider || root.filterText || root.closing) {
      return
    }
    if (!Ordering.apply(root.rows, group, ids) || JSON.stringify(Ordering.ids(root.rows, group)) === JSON.stringify(ids)) {
      return
    }
    var modern = typeof provider.reorder === "function"
    if (!modern && (!provider.canReorder || typeof provider.setOrder !== "function")) {
      return
    }
    var key = Ordering.key(group)
    var request = { group: group, ids: ids.slice(), provider: provider }
    root.setPendingReorder(key, request)
    root.rebuildRows()
    var finished = false
    function done(result) {
      if (finished) {
        return
      }
      finished = true
      // Retiring the provider settles its requests (retireProvider), and a
      // newer request may hold the group by now: neither is this one's.
      // The newer order is the one that is saved last, so its answer, not
      // this one's, says how the group ends — a failure here included.
      if (root.pendingReorders[key] !== request) {
        return
      }
      root.setPendingReorder(key, null)
      root.rebuildRows()
      if (result && result.error) {
        root.showStatus(provider.name + ": " + result.error)
      }
    }
    try {
      if (modern) {
        provider.reorder(group.scope, ids, done)
      } else {
        // Compatibility for external providers implementing the 1.x hook.
        // It has no acknowledgement: its projection stays on screen until
        // the provider's next update, matching the previous host behavior.
        provider.setOrder(group.scope, ids)
        root.setPendingReorder(key, null)
      }
    } catch (error) {
      done({ error: "the order could not be saved" })
    }
  }

  function projectReorders(rows) {
    var out = rows
    if (!root.filterText) {
      Object.keys(root.pendingReorders).forEach(function(key) {
        var pending = root.pendingReorders[key]
        out = Ordering.apply(out, pending.group, pending.ids) || out
      })
    }
    return out
  }

  // The user chose this note: it is what its tab opens with next time. Told
  // to the note's own provider, and kept here for the tab it was chosen in —
  // two different questions, and a search landing in another tab is where
  // they come apart. A provider that answers `defaultNote` itself keeps its
  // own memory and is not remembered here as well: the entry would never be
  // read. Entries for providers no longer loaded go with the next write.
  function rememberOpened(path) {
    var owner = providerOf(path)
    if (owner && typeof owner.noteOpened === "function") {
      owner.noteOpened(path)
    }

    if (owner && typeof owner.defaultNote === "function") {
      return
    }

    var key = activeKey()
    if (!key || root.lastNotes[key] === path) {
      return
    }

    // Replaced wholesale, never mutated, like contentHits (below): a binding
    // sees the reassignment and nothing else.
    var next = {}
    for (var k in root.lastNotes) {
      if (providerOfKey(k)) {
        next[k] = root.lastNotes[k]
      }
    }
    next[key] = path
    root.lastNotes = next
    saveState()
  }

  // A provisional note that gained its permanent path stays the note its
  // tabs open with. Replaced wholesale, as above.
  function replaceRememberedNote(previous, path) {
    var keys = Object.keys(root.lastNotes).filter(function(key) {
      return root.lastNotes[key] === previous
    })
    if (keys.length === 0) {
      return
    }

    var next = Object.assign({}, root.lastNotes)
    for (var i = 0; i < keys.length; i++) {
      next[keys[i]] = path
    }
    root.lastNotes = next
    saveState()
  }

  // Empty means open nothing: a tab you have not been in, or one whose note
  // is gone, opens empty rather than opening something you did not ask for.
  // A provider is asked with the section's own key, the one it gave the
  // section, as setOrder is.
  function defaultNoteFor(key) {
    var p = providerOfKey(key)
    if (p && typeof p.defaultNote === "function") {
      return p.defaultNote(ownKey(key)) || ""
    }

    return root.lastNotes[key] || ""
  }

  function openDefaultNote() {
    // The tab on screen while a provider is still listing may be a stand-in:
    // activeKey() falls back to the first section that exists, and the tab
    // the user actually left open — activeSection, which is deliberately not
    // resolved against the live list so that a slow provider cannot cost them
    // their tab — may be a OneNote one that arrives a second later. Answering
    // the stand-in would open a note from a tab they are about to stop
    // looking at, and spend what the real tab is owed doing it. A tab that
    // never arrives at all (signed out of its provider since) leaves the
    // note owed, which costs a comparison per rebuild and opens nothing,
    // until the user names a tab by clicking one. No intent at all — a fresh
    // state file, a user who has never switched — means the first tab is the
    // tab, and it is owed its note like any other.
    var key = activeKey()
    if (root.activeSection && key !== root.activeSection) {
      return
    }

    var path = defaultNoteFor(key)
    // Not yet, rather than not at all: a provider still listing has no row to
    // find the note in, and the next rebuild asks again.
    if (!path || !noteExists(path)) {
      return
    }

    choosePath(path)
    // Deferred: revealPath rebuilds the provider's rows, and this is being
    // called from inside a rebuild.
    Qt.callLater(function() {
      root.revealCurrent()
    })
  }

  // A tab's key: the spelling lives in sidebar.js, which builds the tabs;
  // everything here goes through these, in one direction or the other.
  function sectionKey(p, s) {
    return Sidebar.sectionKey(p, s)
  }

  function providerOfKey(key) {
    return providerById(Sidebar.providerIdOf(key))
  }

  function ownKey(key) {
    return Sidebar.ownKey(key)
  }

  // Every tab, in the order the strip shows them.
  function sectionKeys() {
    return Sidebar.arranged(root.tabOrder, root.providerTabKeys())
  }

  // Every tab, provider by provider.
  function providerTabKeys() {
    var out = []
    eachSection(function(p, s, k) {
      out.push(k)
    })
    return out
  }

  // A tab dragged to stand before the tab `before`, or last.
  function moveTab(key, before) {
    root.tabOrder = Sidebar.moved(root.tabOrder, root.providerTabKeys(), key, before)
    rebuildRows()
    saveState()
  }

  // What the rail actually opens: the stored tab while it exists, else the
  // first tab on the strip.
  function activeKey() {
    var keys = sectionKeys()
    if (keys.indexOf(root.activeSection) >= 0) {
      return root.activeSection
    }

    return keys.length ? keys[0] : ""
  }

  function eachSection(fn) {
    for (var p = 0; p < root.providers.length; p++) {
      var prov = root.providers[p], secs = prov.sections || []
      for (var s = 0; s < secs.length; s++) {
        fn(prov, secs[s], sectionKey(prov, secs[s]))
      }
    }
  }

  // The user opening a tab.
  function setActiveSection(key) {
    if (session.locked) {
      return
    }

    if (!key || key === root.activeSection) {
      return
    }

    // The tab already on screen, standing in for one that is not listed or
    // for no intent at all: naming it makes it the tab, and there is nothing
    // to put away — the note in the editor is this tab's own.
    if (key === activeKey()) {
      root.activeSection = key
      rebuildRows()
      saveState()
      return
    }
    // The tab being opened is owed the note it opens with — the one last
    // chosen in it, or its provider's own answer — and nothing at all when
    // nothing is remembered (docs/decisions.md).
    root.defaultOwed = true
    // Opening another notebook puts the one you were reading away: a note from
    // a tab you have left is not what the panel beside it is showing. Unsaved
    // edits are flushed on the way out.
    selectPath("")
    showSection(key)
    saveState()
  }

  // A search moving to a tab that has hits: the search's doing, not the
  // user's. The note is put away and the search shows one of the tab's own
  // hits (searchLanding), so the tab is owed nothing; and the move is not
  // worth a state-file write per keystroke. The tab stays on screen once
  // the search ends, with the note it found, and is then the tab the next
  // write records.
  function hopToSection(key) {
    if (session.locked) {
      return
    }

    selectPath("")
    showSection(key)
  }

  // Puts a tab on screen, and only that: for a caller that brings its own
  // note (newNote, whose note may have been filed in another provider's tab)
  // and so has nothing to be owed and nothing to put away.
  function showSection(key) {
    root.activeSection = key
    root.switchingTab = true
    rebuildRows()
  }

  function cycleSection(delta) {
    var keys = sectionKeys()
    if (keys.length < 2) {
      return
    }

    setActiveSection(keys[(keys.indexOf(activeKey()) + delta + keys.length) % keys.length])
  }

  // Two notebooks whose names happen to hash to the same pastel are told apart
  // by walking the second one along the palette. Only the host can do this: it
  // is the only thing that sees every tab at once. A provider that named its
  // own colour keeps it — a brand is not ours to move.
  function decollide(tabs) {
    var taken = {}, i, j, c
    for (i = 0; i < tabs.length; i++) {
      if (tabs[i].color) {
        taken[TabColors.pastelize(tabs[i].color)] = true
      }
    }
    for (i = 0; i < tabs.length; i++) {
      if (tabs[i].color) {
        continue
      }
      var from = TabColors.indexFor(tabs[i].name)
      for (j = 0; j < TabColors.PALETTE.length; j++) {
        c = TabColors.PALETTE[(from + j) % TabColors.PALETTE.length]
        if (!taken[TabColors.pastelize(c)]) {
          break
        }
      }
      taken[TabColors.pastelize(c)] = true
      tabs[i].color = c
    }
    return tabs
  }

  function invalidateContentSearch(provider) {
    if (root.filterText.length < 2 || contentSearchTimer.running) {
      return
    }

    var pending = Object.assign({}, root.invalidSearchProviders)
    pending[provider.id] = provider
    root.invalidSearchProviders = pending
    // Repeated indexing progress cannot keep postponing the same query.
    if (!cachedSearchTimer.running) {
      cachedSearchTimer.start()
    }
  }

  function refreshCachedSearch() {
    var pending = root.invalidSearchProviders
    root.invalidSearchProviders = ({})
    if (root.filterText.length < 2 || contentSearchTimer.running) {
      return
    }

    var waiting = Object.assign({}, root.searchWaiting)
    for (var id in pending) {
      if (root.providers.indexOf(pending[id]) >= 0) {
        waiting[id] = true
      }
    }
    root.searchWaiting = waiting
    for (var key in pending) {
      if (root.providers.indexOf(pending[key]) >= 0) {
        askProvider(pending[key], root.filterText, root.searchSeq)
      }
    }
  }

  function activeSearchStatus() {
    var provider = root.activeProvider(), key = root.activeKey()
    return provider && typeof provider.searchStatus === "function" ? provider.searchStatus(root.ownKey(key)) : ""
  }

  function runContentSearch() {
    // One character is not a content query: title matching already answers
    // it, and a body holding some letter is every body there is.
    var q = root.filterText
    if (q.length < 2) {
      return
    }

    root.searchSeq++
    // Everyone about to be asked is owed from before the first ask goes out:
    // a provider that answers within its own call (sticky) then clears its
    // entry mid-loop, which is just an answer arriving early.
    var waiting = {}
    for (var i = 0; i < root.providers.length; i++) {
      if (typeof root.providers[i].search === "function") {
        waiting[root.providers[i].id] = true
      }
    }
    root.searchWaiting = waiting
    for (var j = 0; j < root.providers.length; j++) {
      askProvider(root.providers[j], q, root.searchSeq)
    }
  }

  function askProvider(p, q, seq) {
    if (typeof p.search !== "function") {
      return
    }

    var request = ++root.searchRequestSeq
    root.searchRequests[p.id] = request
    p.search(q, function(r) {
      if (seq !== root.searchSeq || root.searchRequests[p.id] !== request || !root.filterText || root.providers.indexOf(p) < 0) {
        return
      }

      var waiting = {}
      for (var w in root.searchWaiting) {
        if (w !== p.id) {
          waiting[w] = root.searchWaiting[w]
        }
      }
      root.searchWaiting = waiting
      var set = {}, paths = (r && r.paths) || []
      for (var j = 0; j < paths.length; j++) {
        set[paths[j]] = true
      }
      var hits = {}
      for (var k in root.contentHits) {
        hits[k] = root.contentHits[k]
      }
      hits[p.id] = set
      root.contentHits = hits
      rebuildRows()
      searchLanding()
    })
  }

  // What a row is called in the list. A title typed into a note shows at
  // once, over the one its provider listed, until the save lands
  // (NoteSession.unsavedTitles) — OneNote takes seconds to answer.
  function displayTitle(row) {
    var unsaved = row.hasTitle !== false && row.path in session.unsavedTitles
    var title = unsaved ? session.unsavedTitles[row.path] : row.title
    if (title) {
      return title
    }

    if (!row.preview) {
      return "Untitled"
    }

    // A checkbox line reads as a box, not as its Markdown.
    var text = row.preview.replace(/^\[[xX]\]\s*/, "☑ ").replace(/^\[\s?\]\s*/, "☐ ").replace(/\u00a0/g, " ").trim()
    if (!text) {
      return "Untitled"
    }

    var words = text.split(/\s+/).slice(0, 5).join(" ")
    return words.length < text.length ? words + "…" : words
  }

  function rebuildRows() {
    root.revision++
    // Opening another tab starts at the top; a refresh of the one already open
    // keeps its place.
    var keep = root.switchingTab ? 0 : list.scrollOffset(), active = activeKey()
    root.switchingTab = false
    var model = Sidebar.build(root.providers, active, root.filterText, root.contentHits)
    model.rows = root.projectReorders(model.rows)
    var sourceProv = active ? providerOfKey(active) : null
    var hits = model.hits, keys = sectionKeys()
    // The tabs themselves change rarely (a notebook made, a colour given); the
    // hit counts change per keystroke. Keeping the model still while only the
    // counts move is what keeps the rail from rebuilding its delegates.
    // Colours are told apart in the providers' order, so a drag moves a tab
    // without changing any.
    var newTabs = decollide(model.tabs).sort(function(a, b) {
      return keys.indexOf(a.key) - keys.indexOf(b.key)
    })
    if (JSON.stringify(newTabs) !== JSON.stringify(root.tabs)) {
      root.tabs = newTabs
    }

    root.tabMatches = hits
    if (JSON.stringify(model.footerActions) !== JSON.stringify(root.footerActions)) {
      root.footerActions = model.footerActions
    }

    // The same rule as the tabs above, and for a stronger reason: `rows` is a
    // plain JS array handed to the view as a value, so assigning one is not
    // an update to a list but a different list, and every delegate is
    // destroyed and built again — with or without the DelegateModel in
    // ui/NoteList.qml, which is there for the drag. This function runs once
    // per provider refresh, per OneNote listing and per account refresh, and
    // nearly every run reproduces the rows already on screen; a list that
    // differs in nothing the list shows is not handed over. That is what
    // the sidebar builder carrying only what the list shows buys: a field the delegates
    // never read would make equal lists unequal.
    var rowsChanged = JSON.stringify(model.rows) !== JSON.stringify(root.rows)
    if (rowsChanged) {
      setRows(model.rows)
    }

    var sourceTab = newTabs.find(function(tab) {
      return tab.key === active
    })
    root.sourceName = sourceProv ? sourceProv.name : "Note Note"
    root.sourceLogo = sourceProv ? (sourceProv.logo || "") : ""
    root.sourceBase = sourceTab ? TabColors.baseFor(sourceTab.color || "", sourceTab.name || "") : "transparent"
    root.shownKey = active
    root.shownSearchStatus = activeSearchStatus()
    root.currentCrumb = crumbOf(root.currentPath)
    // Only worth restoring when the list was actually rebuilt: a model that
    // never moved has kept its place already, and putting a remembered offset
    // back over it is one more jump for nothing.
    if (rowsChanged && keep > 0) {
      Qt.callLater(function() {
        list.setScrollOffset(keep)
      })
    }

    // Selection/reload runs after model publication, outside provider signals.
    Qt.callLater(root.reconcileNote)
  }

  function reconcileNote() {
    if (session.locked) {
      return
    }

    if (root.defaultOwed && !root.filterText) {
      openDefaultNote()
    }

    session.reconcile(root.filterText !== "" || noteExists(root.currentPath), versionOf(root.currentPath))
  }

  function versionOf(path) {
    var v = ""
    eachSection(function(prov, s, key) {
      (s.rows || []).forEach(function(r) {
        if (r.kind === "note" && r.path === path && r.version) {
          v = r.version
        }
      })
    })
    return v
  }

  function reloadCurrent() {
    session.reloadCurrent()
  }

  // A note is "in" its provider while a section shows its row — or holds it
  // in `notes`, the section's searchable whole: a folded tree hides the row
  // without the note going anywhere (docs/providers.md).
  function noteExists(path) {
    var found = false
    eachSection(function(prov, s, key) {
      if (found) {
        return
      }

      if ((s.rows || []).some(function(r) {
        return r.kind === "note" && r.path === path
      })) {
        found = true
        return
      }
      if ((s.notes || []).some(function(n) {
        return n.path === path
      })) {
        found = true
      }
    })
    return found
  }

  function rowIndexOf(path) {
    if (!path) {
      return -1
    }

    for (var i = 0; i < root.rows.length; i++) {
      if (root.rows[i].kind === "note" && root.rows[i].path === path) {
        return i
      }
    }
    return -1
  }

  // Ends a search and puts the field back. The open note is deliberately left
  // alone: it is the one you found, and it is what you want to be looking at
  // once the full list comes back.
  function clearSearch() {
    titleBar.setSearchText("")
    setFilter("")
    titleBar.focusSearch()
  }

  // The view bar's toggle, and ctrl+e: fold the sidebar away, or bring it
  // back.
  function toggleList() {
    root.listCollapsed = !root.listCollapsed
    root.saveState()
  }

  function setFilter(text) {
    var searchEnded = root.filterText.length > 0 && text.length === 0
    root.filterText = text
    // The results stand where the sidebar stands; a search while it is
    // folded away would answer out of sight, so the search opens it.
    if (text.length > 0 && root.listCollapsed) {
      root.listCollapsed = false
      root.saveState()
    }
    // Content answers belong to the text they were asked for: a keystroke
    // makes them stale, so they go, and any reply still in flight with them
    // (searchSeq). The pause that follows the typing asks again.
    root.searchSeq++
    root.contentHits = ({})
    root.searchWaiting = ({})
    root.invalidSearchProviders = ({})
    cachedSearchTimer.stop()
    if (text.length > 0) {
      contentSearchTimer.restart()
    } else {
      contentSearchTimer.stop()
    }
    rebuildRows()
    searchLanding()
    // However the search ended — esc, the clear button, the text backspaced
    // away — the note it landed on should be in sight on the list that returns.
    if (searchEnded) {
      revealCurrent()
    }
  }

  // Where a search puts you, applied when the matches change — a keystroke,
  // or a provider's content answer arriving. Searching still spans every
  // tab: when the open one has nothing, move to the first that does, so a
  // keystroke always lands on something (hopToSection).
  function searchLanding() {
    if (!root.filterText) {
      return
    }

    if (root.rows.length === 0) {
      for (var t = 0; t < root.tabs.length; t++) {
        if ((root.tabMatches[root.tabs[t].key] || 0) > 0) {
          hopToSection(root.tabs[t].key)
          break
        }
      }
    }
    if (rowIndexOf(root.currentPath) < 0) {
      for (var i = 0; i < root.rows.length; i++) {
        if (root.rows[i].kind === "note") {
          selectPath(root.rows[i].path)
          break
        }
      }
    }
  }

  // Puts the open note's row on screen. A provider whose tree can fold rows
  // away (OneNote) is first asked to unfold whatever hides it — revealPath is
  // optional in the provider contract — and its rebuild has already gone
  // through rebuildRows by the time it returns. The scroll waits a beat so the
  // list is laid out with the rows the reveal just added.
  function revealCurrent() {
    var p = providerOf(root.currentPath)
    if (!p) {
      return
    }

    if (typeof p.revealPath === "function") {
      p.revealPath(root.currentPath)
    }

    Qt.callLater(function() {
      var i = rowIndexOf(root.currentPath)
      if (i >= 0) {
        list.positionViewAtIndex(i, ListView.Contain)
      }
    })
  }

  function crumbOf(path) {
    var p = providerOf(path)
    return p ? p.crumb(path) : ""
  }

  // IPC helpers (omarchy-shell shell call <id> scrollList 400).
  function activateSection(key) {
    setActiveSection(String(key))
    return root.activeSection
  }

  function tabsInfo(x) {
    return JSON.stringify(root.tabs.map(function(t) {
      return Object.assign({
        "matches": root.tabMatches[t.key] || 0
      }, t)
    }))
  }

  function scrollList(y) {
    list.setScrollOffset(Number(y))
    return list.scrollOffset()
  }

  function listOffset() {
    return list.scrollOffset()
  }

  function debugState() {
    var lanes = []
    for (var q = 0; q < root.queueList.length; q++) {
      lanes.push({
        "key": root.queueList[q].domain,
        "depth": root.queueList[q].depth,
        "paused": root.queueList[q].paused,
        "cooling": root.queueList[q].cooling,
        "cooldown": Math.round(root.queueList[q].cooldownRemaining)
      })
    }
    var searches = {}
    for (var i = 0; i < root.providers.length; i++) {
      var provider = root.providers[i]
      if (typeof provider.searchDiagnostics === "function") {
        searches[provider.id] = provider.searchDiagnostics()
      }
    }
    return JSON.stringify({
      "opened": root.opened,
      "search": searches,
      "currentPath": root.currentPath,
      "loadingPath": root.loadingPath,
      "loadingNote": root.loadingNote,
      "status": root.statusText,
      "readOnly": editor.readOnly,
      "words": editor.wordCount,
      "notice": editor.noticeTitle,
      "conflict": editor.conflictReview !== null,
      "viewFocused": editor.viewHasFocus,
      "dirty": root.dirty,
      "saving": root.saveInFlight(root.currentPath),
      "defaultOwed": root.defaultOwed,
      "rows": root.rows.length,
      "revision": root.revision,
      "rowWrites": root.rowWrites,
      "offset": Math.round(list.scrollOffset()),
      "loadFailed": root.loadFailed,
      "queues": lanes,
      "providers": root.providers.map(function(p) {
        return p.id
      })
    })
  }

  // The provider whose section holds a row or footer action with this id. The open
  // tab's answers first: row ids are bare strings ("logout", "refresh") that
  // several providers use, and a click always lands on the open tab — load
  // order must never pick a same-named row of another provider. Rows of
  // closed tabs still resolve, so IPC can drive any tab.
  function providerWithRow(kind, id) {
    var active = activeKey(), onActive = null, anywhere = null
    eachSection(function(prov, s, key) {
      var matchesRow = (s.rows || []).some(function(r) {
        return r.kind === kind && r.path === id
      })
      var matchesFooter = kind === "action" && (s.footerActions || []).some(function(action) {
        return action.path === id
      })
      if (!matchesRow && !matchesFooter) {
        return
      }

      if (key === active && !onActive) {
        onActive = prov
      }

      if (!anywhere) {
        anywhere = prov
      }
    })
    return onActive || anywhere
  }

  function runAction(id) {
    var footer = root.footerActions.find(function(action) {
      return action.path === id
    })
    if (footer) {
      return root.runFooterAction(footer, "")
    }

    var p = providerWithRow("action", id)
    if (p) {
      p.action(id)
    }

    return !!p
  }

  // A footer button that names a `prompt` asks for the name first. The dialog
  // names only the action: the button sits under the open tab, and what the
  // provider makes need not go in it — a new local notebook does not.
  function runFooterAction(action, value) {
    var current = root.footerActions.find(function(item) {
      return item.provider === action.provider && item.section === action.section && item.path === action.path
    })
    var p = current ? providerById(current.provider) : null
    if (!p || session.locked) {
      return false
    }

    if (current.prompt && !value) {
      root.askName(current.icon, current.title, "", current.prompt, function(name) {
        p.action(current.path, name, current.section)
      })
    } else {
      p.action(current.path, value, current.section)
    }
    return true
  }

  function activateFooterShortcut(shortcut) {
    var action = root.footerActions.find(function(item) {
      return item.shortcut === shortcut
    })
    if (!action) {
      return false
    }

    return root.runFooterAction(action, "")
  }

  function rowsOf(providerId) {
    return JSON.stringify(root.rows.filter(function(r) {
      return r.provider === providerId
    }).map(function(r) {
      return r.kind + ":" + r.path.substring(0, 24)
    }))
  }

  function sectionsOf(providerId) {
    var p = providerById(providerId)
    return p ? JSON.stringify(p.sections.map(function(s) {
      return s.key + "(" + s.rows.length + ")"
    })) : "no provider"
  }

  function editorTool(id) {
    return editor.tool(id)
  }

  function editorPaste(x) {
    editor.paste()
    return true
  }

  function editorUndo(n) {
    for (var i = 0; i < Number(n || 1); i++) {
      editor.undo()
    }
    return editor.wordCount
  }

  function editorCursor(pos) {
    editor.setCursorPosition(Number(pos))
    editor.updateInTable()
    return editor.cursorPosition() + (editor.inTable ? " in-table" : " outside")
  }

  function treeToggle(id) {
    var p = providerWithRow("tree", id)
    if (p) {
      p.toggleTree(id)
    }

    return !!p
  }

  // ── selection ───────────────────────────────────────────────────────
  // The user chose this note — a click, the keyboard, a note they just made,
  // or the tab being given the one it was owed. Once it is the open note,
  // that settles what the tab opens with next time and ends what it is
  // owed: re-picking the note already open is still a choice, and a note
  // the session refused (held still by an operation, its notebook gone) was
  // never opened, so it is not chosen either.
  // Everything else that puts a note on screen — a search landing on its
  // first hit, the neighbour picked after a delete, a tab switch putting the
  // note away — is selectPath alone: shown, not chosen.
  function choosePath(path) {
    selectPath(path)
    if (path && root.currentPath === session.resolvedPath(path)) {
      root.defaultOwed = false
      root.rememberOpened(root.currentPath)
    }
  }

  function selectPath(path) {
    root.treeCursor = ""
    session.selectPath(path)
  }

  function moveSelection(delta) {
    var idx = [], cur = -1
    for (var i = 0; i < root.rows.length; i++) {
      var r = root.rows[i]
      if (r.kind !== "note" && r.kind !== "tree") {
        continue
      }

      if (atCursor(r)) {
        cur = idx.length
      }

      idx.push(i)
    }
    if (idx.length === 0) {
      return
    }

    var next = (cur + delta + idx.length) % idx.length
    if (cur < 0) {
      next = delta < 0 ? idx.length - 1 : 0
    }

    var row = root.rows[idx[next]]
    if (row.kind === "tree") {
      root.treeCursor = row.path
    } else {
      choosePath(row.path)
    }
    list.positionViewAtIndex(idx[next], ListView.Contain)
  }

  function atCursor(r) {
    if (root.treeCursor) {
      return r.kind === "tree" && r.path === root.treeCursor
    }

    return r.kind === "note" && r.path === root.currentPath
  }

  // ── create / delete ─────────────────────────────────────────────────
  function newNoteDestination(providerId, target) {
    var p = providerId ? providerById(providerId) : activeProvider()
    if (p && target === undefined) {
      target = p.createTargetFor(root.currentPath)
    }
    if (!providerId && (!p || !target)) {
      p = root.providers.find(function(candidate) {
        return candidate.canCreate && candidate.createTargetFor("")
      })
      target = p ? p.createTargetFor("") : ""
    }
    return { provider: p, target: target }
  }

  function newNote(providerId, target) {
    if (session.locked) {
      return
    }

    if (!providerId && root.activateFooterShortcut("newNote")) {
      return
    }

    root.flushSave()
    if (root.filterText) {
      titleBar.setSearchText("")
      setFilter("")
    }
    var destination = root.newNoteDestination(providerId, target)
    var p = destination.provider
    target = destination.target
    if (!p || !target) {
      root.startNewNotebook()
      return
    }
    if (!p.canCreate) {
      return
    }

    p.create(target, function(r) {
      if (r.error) {
        showStatus(p.name + ": " + r.error)
        return
      }
      // The fallback above may have filed the note in another provider's tab
      // (ctrl+n on a tab with no create target): open that tab, or the note
      // sits in the editor with no row anywhere on screen.
      var home = sectionKeyOf(r.path)
      if (home && home !== activeKey()) {
        showSection(home)
      }

      choosePath(r.path)
      var mi = rowIndexOf(r.path)
      Qt.callLater(function() {
        if (mi >= 0) {
          list.positionViewAtIndex(mi, ListView.Contain)
        }
      })
      if (p.hasTitle) {
        editor.focusTitle()
      } else {
        editor.focusEditor()
      }
    })
  }

  // The tab a note's row is on.
  function sectionKeyOf(path) {
    var found = ""
    eachSection(function(prov, s, key) {
      if (!found && (s.rows || []).some(function(r) {
        return r.kind === "note" && r.path === path
      })) {
        found = key
      }
    })
    return found
  }

  // "New notebook…" makes one inside the tab you are on, and only where the
  // provider says it can (canCreateSection — the local folders today). Which
  // tab the new notebook opens as is the provider's answer, not assumed here:
  // a tab of its own when the provider spreads notebooks into tabs, the one
  // tab that holds them all when it folds them (createSection's cb).
  function newNotebook(name, providerId) {
    if (session.locked) {
      return
    }

    var p = providerId ? providerById(providerId) : activeProvider()
    if (!p || !p.canCreateSection) {
      return
    }

    p.createSection(name, function(r) {
      if (r.error) {
        showStatus(p.name + ": " + r.error)
        return
      }
      setActiveSection(root.sectionKey(p, r))
      // Where a note in the new section goes is the provider's to say.
      if (r.target) {
        root.newNote(p.id, r.target)
      }
    })
  }

  function startNewNotebook() {
    var p = activeProvider()
    if (root.activateFooterShortcut("newNotebook")) {
      return
    }

    showStatus((p ? p.name : "This tab") + ": notebooks are made where they live, not here")
  }

  function requestDelete(path) {
    if (session.locked) {
      return
    }

    var target = path || root.currentPath, p = providerOf(target)
    if (!target || !p || !p.canDelete) {
      return
    }

    root.deletePath = target
    root.deleteConfirmOpen = true
  }

  function cancelDelete() {
    root.deleteConfirmOpen = false
    editor.focusEditor()
  }

  function confirmDelete() {
    root.deleteConfirmOpen = false
    var path = root.deletePath, p = providerOf(path)
    root.deletePath = ""
    if (!path || !p) {
      return
    }

    var wasCurrent = path === root.currentPath, mi = rowIndexOf(path)
    var next = ""
    if (wasCurrent) {
      for (var k = Math.max(mi, 0); k >= 0 && k < root.rows.length; k--) {
        if (root.rows[k].kind === "note" && root.rows[k].path !== path) {
          next = root.rows[k].path
          break
        }
      }
      if (!next) {
        for (var j = 0; j < root.rows.length; j++) {
          if (root.rows[j].kind === "note" && root.rows[j].path !== path) {
            next = root.rows[j].path
            break
          }
        }
      }
    }
    // The session reports a delete that fails or is refused.
    session.remove(path, function(result) {
      if (result.error) {
        return
      }
      if (wasCurrent) {
        selectPath(next)
        editor.focusEditor()
      }
    })
  }

  // ── row menus ───────────────────────────────────────────────────────
  // An item a provider put in one of its rows' `menu` (docs/providers.md).
  // `command: "deleteNote"` is the app's own delete, confirmation and all;
  // any other item is the provider's rowAction, with the row's new name it
  // asks for (`rename`) or the name it `prompt`s for, or asked first when
  // the item names a `confirm`.
  function chooseRowAction(row, item) {
    if (session.locked) {
      return
    }

    if (item.command === "deleteNote") {
      root.requestDelete(row.path)
    } else if (item.rename) {
      root.askRename(row, item)
    } else if (item.prompt) {
      root.askName(item.icon, item.title, row.title, item.prompt, function(name) {
        root.runRowAction(row, item, name)
      })
    } else if (item.confirm) {
      root.rowActionPending = { row: row, item: item }
    } else {
      root.runRowAction(row, item, "")
    }
  }

  function cancelRowAction() {
    root.rowActionPending = null
    editor.focusEditor()
  }

  // "<title> in “<place>”" beside the action's icon, the name typed going to
  // `run`. The title says what is made, so the button only says to make it.
  function askName(icon, title, place, placeholder, run) {
    root.promptPending = { message: place ? title + " in “" + place + "”" : title, icon: icon || "",
                           placeholder: placeholder, text: "", confirmText: "Create", run: run }
  }

  // "<title> “<row title>”", the field opening on the row's title to change
  // or add to; a name other than that one renames the row.
  function askRename(row, item) {
    var run = function(name) {
      if (name !== row.title) {
        root.runRowAction(row, item, name)
      }
    }
    root.promptPending = { message: item.title + " “" + row.title + "”", icon: item.icon || "",
                           placeholder: row.title, text: row.title, confirmText: item.title, run: run }
  }

  function cancelPrompt() {
    root.promptPending = null
    editor.focusEditor()
  }

  function submitPrompt(name) {
    var pending = root.promptPending
    root.promptPending = null
    pending.run(name)
  }

  function confirmRowAction() {
    var pending = root.rowActionPending
    root.rowActionPending = null
    root.runRowAction(pending.row, pending.item, "")
  }

  // An action can move the notes under its row or take them with it, the
  // open one too: that note is written first and held still until the
  // provider answers. The notes it reports `removed` went with what the user
  // deleted, so nothing of theirs is written again; while that delete still
  // runs (`pending`), their unsaved text is kept until each note's outcome
  // comes (noteDeletionFinished), as for a note's own delete.
  function runRowAction(row, item, value) {
    var p = providerById(row.provider)
    if (!p || !p.rowAction || session.locked) {
      return
    }

    root.flushSave()
    session.lock()
    p.rowAction(row.path, item.id, value, function(result) {
      result = result || {}
      var removed = (result.removed || []).map(function(path) {
        return session.resolvedPath(path)
      })
      removed.forEach(function(path) {
        if (result.pending) {
          session.holdForDeletion(path)
        } else {
          session.cancelPendingSave(path)
        }
      })
      if (removed.indexOf(root.currentPath) >= 0) {
        session.putAway()
      }
      session.unlock()
      if (result.error) {
        showStatus(p.name + ": " + result.error)
      }
    })
  }

  // ── keys ────────────────────────────────────────────────────────────
  function handleShortcut(event) {
    if (session.saveConfirmation) {
      return saveConfirm.handleKey(event)
    }
    if (root.deleteConfirmOpen) {
      return deleteConfirm.handleKey(event)
    }
    if (root.rowActionPending) {
      return rowActionConfirm.handleKey(event)
    }
    if (root.aboutOpen) {
      return aboutDialog.handleKey(event)
    }
    // The name field has the keys it uses; no shortcut runs under it.
    if (root.promptPending) {
      return false
    }
    if (commandPalette.opened) {
      commandPalette.handleKey(event)
      return true
    }
    if (editor.tools.panelOpen) {
      return false
    }
    var openPage = root.currentPage()
    if (openPage && openPage.handleKey(event)) {
      return true
    }
    var binding = shortcutRegistry.match(event, root.shortcutContext())
    if (!binding) {
      return false
    }
    if (event.isAutoRepeat && !binding.repeatable) {
      return true
    }
    return root.runBinding(binding)
  }

  // Where a key is pressed decides which bindings it can mean.
  function shortcutContext() {
    if (root.currentPage()) {
      return "page"
    }
    if (titleBar.searchFocused) {
      return "search"
    }
    return editor.bodyFocused ? "editor" : "workspace"
  }

  function focusOwner() {
    return content.Window.window ? content.Window.window.activeFocusItem : null
  }

  function runBinding(binding) {
    if (binding.kind === "tool") {
      editor.tools.execute(binding.action)
      return true
    }
    if (binding.kind === "command") {
      titleBar.closeMenu()
      commandRegistry.execute(binding.action, {}, root.focusOwner())
      return true
    }
    if (binding.workspace) {
      // The executor the palette uses, so a key and a command agree on when
      // an action can run and say why when it cannot.
      var result = workspaceActions.invoke(binding.action)
      if (result.error) {
        root.showStatus(result.error)
      }
      return true
    }
    var action = root.keyActions[binding.action]
    return action ? action(binding) !== false : false
  }

  // What the application's own bindings run (services/shortcuts/defaults.js
  // names them). The workspace's actions are WorkspaceActions' to run.
  readonly property var keyActions: ({
    commandPalette: function() {
      titleBar.closeMenu()
      commandPalette.open(root.focusOwner())
    },
    back: root.goBack,
    search: titleBar.focusSearch,
    nextSearch: function() {
      root.moveSelection(1)
    },
    previousSearch: function() {
      root.moveSelection(-1)
    },
    acceptSearch: editor.focusEditor,
    nextNote: function() {
      root.moveSelection(1)
    },
    previousNote: function() {
      root.moveSelection(-1)
    },
    nextTab: function() {
      root.cycleSection(1)
    },
    previousTab: function() {
      root.cycleSection(-1)
    },
    selectTab: function(binding) {
      var tab = root.tabs[binding.parameters.tab - 1]
      if (tab) {
        root.setActiveSection(tab.key)
      }
    },
    savePage: function() {
      var openPage = root.currentPage()
      return openPage ? openPage.runAction() : false
    },
    paste: function() {
      return editor.plain || editor.readOnly ? false : editor.paste()
    },
    pastePlain: function() {
      return editor.plain || editor.readOnly ? false : editor.pastePlain()
    }
  })

  function onEdited() {
    session.onEdited()
  }

  function flushSave() {
    session.flushSave()
  }

  function saveInFlight(path) {
    return session.saveInFlight(path)
  }

  // A write's failure: said now if anyone is looking, on the next open()
  // otherwise.
  function reportSave(message) {
    if (root.opened) {
      showStatus(message)
    } else if (root.missedSaveNotices.indexOf(message) < 0) {
      root.missedSaveNotices = root.missedSaveNotices.concat([message])
    }
  }

  // The session's word on the note on screen is for whoever is looking;
  // the outcome of a save or a delete is a write's (NoteSession.report).
  function reportSession(message, kind) {
    if (kind === "save") {
      reportSave(message)
    } else {
      showStatus(message)
    }
  }

  // Nothing is written until the state file has been read (stateReady): a
  // write before then would replace what it holds with the defaults.
  function saveState() {
    if (!root.stateReady || root.stateWriteDue) {
      return
    }

    root.stateWriteDue = true
    Qt.callLater(root.writeState)
  }

  // Every provider's state as it is now: what the state file writes, and
  // what a settings change takes (ProviderLifecycle.commit) before it
  // recreates a provider from providerState, so the fold state made since
  // startup goes with it.
  function providerSnapshot() {
    var ps = {}
    for (var i = 0; i < root.providers.length; i++) {
      ps[root.providers[i].id] = root.providers[i].saveState()
    }
    return ps
  }

  function writeState() {
    root.stateWriteDue = false
    // Until the providers are loaded, their state is the state as read: a
    // snapshot of none would forget every one of them.
    if (root.providersLoaded) {
      root.providerState = providerSnapshot()
    }
    // version 5: the order the tabs were dragged into, where 4 added what
    // each tab opens with, 3 the open tab itself and 2 kept two lists of
    // folded sections. An older file simply lacks the newer fields: without
    // `tabOrder` the tabs stand in their providers' order, and without
    // `lastNotes` every tab opens empty until it has been used once.
    var st = {
      "version": 5,
      "detached": root.detached,
      "active": root.activeSection,
      "lastNotes": root.lastNotes,
      "tabOrder": root.tabOrder,
      "providers": root.providerState
    }
    if (root.listWidth > 0) {
      st.listWidth = Math.round(root.listWidth)
    }

    if (root.listCollapsed) {
      st.listCollapsed = true
    }

    files.write(root.statePath, JSON.stringify(st, null, 2) + "\n")
  }

  function loadState(raw) {
    try {
      var s = JSON.parse(raw || "{}")
      if (s.detached === true) {
        root.detached = true
      }

      if (typeof s.active === "string") {
        root.activeSection = s.active
      }

      // The stored width is trusted only as a number; the list's own binding
      // clamps it against whatever window it wakes up in.
      if (typeof s.listWidth === "number" && isFinite(s.listWidth) && s.listWidth > 0) {
        root.listWidth = s.listWidth
      }

      if (s.listCollapsed === true) {
        root.listCollapsed = true
      }

      // Trusted entry by entry, as a map of strings and nothing else — the
      // way the two fields above are trusted only as their type.
      if (s.lastNotes && typeof s.lastNotes === "object") {
        var remembered = {}
        for (var key in s.lastNotes) {
          if (typeof s.lastNotes[key] === "string") {
            remembered[key] = s.lastNotes[key]
          }
        }
        root.lastNotes = remembered
      }
      if (s.tabOrder instanceof Array) {
        root.tabOrder = s.tabOrder.filter(function(key) {
          return typeof key === "string"
        })
      }
      if (s.providers) {
        root.providerState = s.providers
      }
    } catch (e) {
    } // a corrupt state file costs nothing
    root.stateReady = true
    root.maybeLoadProviders()
  }

  function initialize() {
    if (!Platform.backend) {
      throw new Error("Install the host platform before initializing the workspace")
    }

    if (root.initialized) {
      return
    }

    root.initialized = true
    files.read(root.statePath, root.maxStateBytes, function(result) {
      if (result.error && result.kind !== "missing") {
        console.warn("note-note: could not read state:", result.error)
      }

      root.loadState(result.text || "")
    })
    settingsStore.load()
  }

  FontLoader {
    id: nimbusSans
    source: "assets/fonts/nimbus-sans/NimbusSans-Regular.otf"
  }

  FontLoader {
    source: "assets/fonts/nimbus-sans/NimbusSans-Bold.otf"
  }

  FontLoader {
    source: "assets/fonts/nimbus-sans/NimbusSans-Italic.otf"
  }

  FontLoader {
    source: "assets/fonts/nimbus-sans/NimbusSans-BoldItalic.otf"
  }

  // While the app is visible, ask each provider every 20 s whether something
  // changed behind our back. Providers decide what is cheap (see poll()).
  Timer {
    id: pollTimer
    interval: 20000
    repeat: true
    running: root.opened && root.providersLoaded && !lifecycle.busy
    onTriggered: {
      for (var i = 0; i < root.providers.length; i++) {
        if (typeof root.providers[i].poll === "function") {
          root.providers[i].poll(root.currentPath)
        }
      }
    }
  }

  Timer {
    id: statusTimer
    interval: 3500
    onTriggered: root.showStatus("")
  }

  Component {
    id: accountComponent
    Microsoft.Account {}
  }

  // Markdown on disk, rich text in the editor: everything the note pane shows
  // or saves passes through here (services/markdown/Markdown.qml).
  Markdown.Markdown {
    id: markdownService
    link: root.linkColour
    quoteInk: root.quoteInkColour
    codeBackground: root.codeBackgroundColour
    codeChip: root.codeChipColour
    highlightInk: Colors.token("editor.highlightForeground")
  }

  // Pasting a picture into a note; only providers that can store one take it.
  Clipboard.Clipboard {
    id: clipboardService
  }

  Component {
    id: processRunnerComponent
    ProcessRunner {}
  }

  Component {
    id: queueComponent
    Requests.RequestQueue {}
  }

  // A backend saying "not now" is worth saying out loud, with the number:
  // "later" on its own is not information, and the queue does know when.
  Timer {
    id: cooldownStatus
    interval: 1000
    repeat: true
    running: root.opened && root.anyCooling
    triggeredOnStart: true
    onTriggered: {
      var q = root.coolingQueue()
      if (!q) {
        return
      }

      var lead = (root.queueNames[q.domain] || q.domain) + " is rate-limited"
      // Something else is being said — a save's error, "Section created". Let
      // it have its few seconds; the countdown picks up when it clears.
      if (root.statusText && root.statusKey !== "cooldown") {
        return
      }
      root.showStatus(lead + " — retrying in " + Math.ceil(q.cooldownRemaining) + "s" + (q.depth > 0 ? " (" + q.depth + " queued)" : ""), "cooldown")
    }
  }

  Extensions.PluginCatalog {
    id: pluginCatalog
    onLoaded: {
      if (pluginCatalog.problemSummary) {
        root.showStatus("Plugins: " + pluginCatalog.problemSummary)
      }
      root.maybeLoadProviders()
      themeService.setCommitted(root.config.appearance.theme)
    }
  }

  Files.FileStore {
    id: files
    onFailed: function(message) {
      root.reportSave(message)
    }
  }

  SettingsServices.SettingsStore {
    id: settingsStore
    providerIds: Object.keys(root.providerUrls)
    providerDefaults: root.providerDefaults
    onLoaded: {
      if (settingsStore.readError) {
        console.warn("note-note: could not read settings:", settingsStore.readError)
        root.showStatus("Settings could not be read (" + settingsStore.readError + "); running on the defaults")
      } else if (settingsStore.problems.length) {
        console.warn("note-note: settings:", settingsStore.problemSummary)
        root.showStatus("Settings: " + settingsStore.problemSummary)
      }
      pluginCatalog.load(root.config)
    }
  }

  Themes.ThemeCatalog {
    id: themeCatalog
    descriptors: pluginCatalog.themes
  }

  Themes.ThemeService {
    id: themeService
    catalog: themeCatalog
    supportsCustom: editor.canColorText
    Component.onCompleted: Colors.theme = themeService
    Component.onDestruction: {
      if (Colors.theme === themeService) {
        Colors.theme = null
      }
    }
  }

  Connections {
    target: settingsStore
    function onConfigChanged() {
      if (pluginCatalog.ready && settingsStore.config.appearance
          && settingsStore.config.appearance.theme !== themeService.committedThemeId) {
        themeService.setCommitted(settingsStore.config.appearance.theme)
      }
      if (!settingsPage.dirty) {
        settingsPage.configRevision = settingsStore.revision
        settingsPage.refreshIfClean()
      }
    }
  }

  Commands.WorkspaceActions {
    id: workspaceActions
    host: root
    blocked: session.locked || lifecycle.busy || !!session.saveConfirmation || root.deleteConfirmOpen || root.rowActionPending !== null
      || root.promptPending !== null || root.aboutOpen || editor.tools.panelOpen
  }

  Shortcuts.KeybindingRegistry {
    id: shortcutRegistry
    commands: pluginCatalog.commands
    contributions: pluginCatalog.keybindings
    tools: editor.tools.actions
    overrides: root.config.keybindings || []
  }
  readonly property alias shortcuts: shortcutRegistry

  Commands.CommandApi {
    id: commandApi
    registry: commandRegistry
    catalog: pluginCatalog
    themeCatalog: themeCatalog
    themes: themeService
    settings: settingsStore
    workspaceActions: workspaceActions
    picker: commandPalette
  }

  Commands.CommandRegistry {
    id: commandRegistry
    descriptors: pluginCatalog.commands
    api: commandApi
    workspaceActions: workspaceActions
    keybindings: shortcutRegistry
    picker: commandPalette
    notice: pluginCatalog.problemSummary ? "Plugins: " + pluginCatalog.problemSummary : ""
    contextState: ({
      hasDocument: !!root.currentPath,
      editorWritable: !!root.currentPath && !editor.readOnly,
      settingsClean: !settingsPage.dirty && !lifecycle.busy && !settingsStore.busy,
      extensionsAvailable: !!Platform.backend && Platform.backend.extensionsReady === true
    })
    onNotified: function(message) {
      root.showStatus(message)
    }
  }

  readonly property alias commands: commandRegistry
  readonly property alias commandApi: commandApi
  readonly property alias themes: themeService
  readonly property alias commandUi: commandPalette

  ProviderServices.ProviderLifecycle {
    id: lifecycle
    host: root
    session: session
    settings: settingsStore
    onBusyChanged: Qt.callLater(root.finishClose)
  }

  Timer {
    id: contentSearchTimer
    interval: 350
    onTriggered: root.runContentSearch()
  }

  Timer {
    id: cachedSearchTimer
    interval: 300
    onTriggered: root.refreshCachedSearch()
  }

  NoteServices.NoteSession {
    id: session
    editor: editor
    providerFor: root.providerOf
    versionFor: root.versionOf
    report: root.reportSession
    onLockedChanged: root.settleQueues(session.locked)
  }

  // ── content: lives in the overlay card or the detached window ───────
  Item {
    id: content
    palette: ControlPalette {}
    parent: root.contentHost
    enabled: !root.closing
    anchors.fill: parent
    Keys.priority: Keys.BeforeItem
    Keys.onPressed: function(event) {
      if (root.handleShortcut(event)) {
        event.accepted = true
      }
    }

    CommandUi.CommandPalette {
      id: commandPalette
      registry: commandRegistry
      onFallbackFocusRequested: {
        var current = root.currentPage()
        if (current) {
          current.focusBody()
        } else {
          editor.focusEditor()
        }
      }
    }

    Column {
      anchors.fill: parent
      spacing: 0

      // ---- title bar
      TitleBar {
        id: titleBar
        width: parent.width
        filterText: root.filterText
        sections: root.tabs
        matchCounts: root.tabMatches
        activeKey: root.shownKey
        detached: root.detached
        supportsOverlay: root.supportsOverlay
        pageOpen: root.pageOpen
        providers: root.providerSwitches
        providersSwitchable: root.providersSwitchable
        cornerRadius: root.chromeRadius
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.interfaceFont
        tabFontSize: root.chromeFontSize
        shortcutHandler: root.handleShortcut
        keybindings: shortcutRegistry
        onFilterEdited: function(text) {
          root.setFilter(text)
        }
        onClearRequested: root.clearSearch()
        onSectionActivated: function(key) {
          root.closePage()
          root.setActiveSection(key)
        }
        onTabMoved: function(key, before) {
          root.moveTab(key, before)
        }
        onSettingsRequested: root.openPage("settings")
        onKeysRequested: root.openPage("keys")
        onAboutRequested: root.aboutOpen = true
        onDetachToggled: root.setDetached(!root.detached)
        onProviderToggled: function(id, enabled) {
          root.setProviderEnabled(id, enabled)
        }
      }

      // ---- workspace: the binder rail and sidebar, the splitter, the note
      Row {
        id: body
        visible: !root.pageOpen
        width: parent.width
        height: parent.height - titleBar.height
        spacing: 0

        NoteList {
          id: list
          visible: !root.listCollapsed
          // The user's width when they have dragged the handle, the default
          // otherwise — clamped either way, so neither the list nor the note
          // can be squeezed out of use by a drag or a narrow window.
          width: {
            var w = root.listWidth > 0 ? root.listWidth : Style.space(300)
            return Math.max(Style.space(220), Math.min(w, body.width - Style.space(320)))
          }
          height: parent.height
          model: root.rows
          footerActions: root.footerActions
          keybindings: shortcutRegistry
          currentPath: root.currentPath
          treeCursor: root.treeCursor
          filtering: root.filterText.length > 0
          searchBusy: root.searchBusy
          searchStatus: root.shownSearchStatus
          sections: root.tabs
          activeKey: root.shownKey
          headerHeight: editor.toolbarHeight
          headerContentHeight: editor.toolbarRowHeight
          foreground: Colors.token("sidebar.foreground")
          accent: root.accent
          fontFamily: root.interfaceFont
          noteFontSize: root.chromeFontSize
          titleFor: root.displayTitle
          onActivated: function(path) {
            root.choosePath(path)
            editor.focusEditor()
          }
          onNewRequested: function(target) {
            for (var i = 0; i < root.rows.length; i++) {
              if (root.rows[i].kind === "new" && root.rows[i].path === target) {
                root.newNote(root.rows[i].provider, target)
                return
              }
            }
            root.newNote()
          }
          onFooterActionRequested: function(action, value) {
            root.runFooterAction(action, value)
          }
          onActionRequested: function(id) {
            root.runAction(id)
          }
          onTreeToggled: function(id) {
            root.treeToggle(id)
          }
          onMenuActionRequested: function(row, item) {
            root.chooseRowAction(row, item)
          }
          onReorderFinished: function(group, ids) {
            root.reorderItems(group, ids)
          }
        }

        // The seam takes no width beyond the line itself, so the sidebar's
        // wash on one side and the note's toolbar on the other both run into
        // it and no strip of the card is left showing between them. The width
        // belongs to the grab area instead, which is centred on the line and
        // overhangs both panes — hence the z, which lifts it over the note
        // pane laid out after it.
        // The seam between list and note is also the handle that resizes them:
        // drag it, and the sidebar follows the mouse; double-click, and the
        // default width is back. The bar only shows itself under the cursor —
        // the cursor's own change of shape is the invitation.
        Item {
          id: splitter
          visible: !root.listCollapsed
          width: Style.spacing.hairline
          height: parent.height
          z: 1

          Rectangle {
            anchors.fill: parent
            color: Util.alpha(root.foreground, splitterArea.pressed ? 0.35 : (splitterArea.containsMouse ? 0.22 : 0.08))

            Behavior on color {
              ColorAnimation {
                duration: 120
              }
            }
          }

          MouseArea {
            id: splitterArea
            // Where in the handle the drag was started, measured from the list
            // edge it moves: the width follows the mouse by that offset, so a
            // press anywhere on the handle takes hold of the edge where it is
            // instead of snapping it under the cursor.
            property real grabOffset: 0

            width: Style.space(8)
            x: (parent.width - width) / 2
            height: parent.height
            hoverEnabled: true
            cursorShape: Qt.SplitHCursor
            acceptedButtons: Qt.LeftButton
            onPressed: function(mouse) {
              grabOffset = splitterArea.mapToItem(body, mouse.x, 0).x - list.width
            }
            // The area moves with the list edge it is dragging, so the mouse
            // is mapped into the body each time rather than trusted locally.
            onPositionChanged: function(mouse) {
              if (!pressed) {
                return
              }

              root.listWidth = splitterArea.mapToItem(body, mouse.x, 0).x - grabOffset
            }
            onReleased: root.saveState()
            onDoubleClicked: {
              root.listWidth = 0
              root.saveState()
            }
          }
        }

        // The note and, along its bottom, the view bar. The bar belongs to
        // the note pane rather than the window, so the sidebar and its
        // splitter run the full height beside both; with the sidebar
        // folded away the pane is the whole width.
        Column {
          id: notePane
          width: parent.width - (list.visible ? list.width + splitter.width : 0)
          height: parent.height
          spacing: 0

          NoteEditor {
            id: editor
            objectName: "noteEditor"
            width: parent.width
            height: parent.height - viewBar.height
            markdown: markdownService
            clipboard: clipboardService
            canImages: {
              var p = root.providerOf(root.currentPath)
              return p ? p.canImages === true : false
            }
            fixedTableStructure: {
              var p = root.providerOf(root.currentPath)
              return p ? p.fixedTableStructure === true : false
            }
            hasNote: root.currentPath !== ""
            readOnly: !session.writable
            loading: root.loadingNote && root.loadingPath === root.currentPath
            plain: {
              var p = root.providerOf(root.currentPath)
              return p ? !p.markdown : false
            }
            hasTitle: {
              var p = root.providerOf(root.currentPath)
              return p ? p.hasTitle : true
            }
            enabledTools: {
              var p = root.providerOf(root.currentPath)
              return (p && p.tools !== undefined) ? p.tools : null
            }
            toolbarLayout: root.config.editor.toolbar
            toolContributions: pluginCatalog.ready ? pluginCatalog.tools : null
            modifiedText: {
              for (var i = 0; i < root.rows.length; i++) {
                var row = root.rows[i]
                if (row.kind === "note" && row.path === root.currentPath) {
                  var time = Sidebar.timestamp(row.modified)
                  return time ? Qt.formatDateTime(new Date(time), "d MMMM yyyy 'at' HH:mm") : ""
                }
              }
              return ""
            }
            foreground: Colors.token("editor.foreground")
            accent: root.accent
            background: Colors.token("editor.background")
            fontFamily: root.interfaceFont
            noteFontFamily: root.noteFont
            bodyFontSize: root.noteFontSize
            shortcutHandler: root.handleShortcut
            keybindings: shortcutRegistry
            onEdited: root.onEdited()
            onLinkOpenRequested: function(url) {
              if (!Qt.openUrlExternally(url)) {
                root.showStatus("Could not open link")
              }
            }
            onStatusRequested: function(text) {
              root.showStatus(text)
            }
            onRecordingRequested: function(source, title, answer) {
              var p = root.providerOf(root.currentPath)
              if (p && typeof p.recording === "function") {
                p.recording(source, title, answer)
              } else {
                answer({ error: "this notebook cannot play recordings" })
              }
            }
          }

          // ---- view bar
          ViewBar {
            id: viewBar
            keybindings: shortcutRegistry
            width: parent.width
            // The outer corner is the card's; the inner one, against the
            // sidebar, is square — unless the sidebar is folded away and the
            // bar runs the whole width.
            leftRadius: root.listCollapsed ? root.chromeRadius : 0
            rightRadius: root.chromeRadius
            listCollapsed: root.listCollapsed
            onListToggled: root.toggleList()
            sourceName: root.sourceName
            sourceLogo: root.sourceLogo
            sourceInk: root.sourceInk
            sourceBase: root.sourceBase
            crumb: root.currentCrumb
            // Storage describes the location; loading and save state belong
            // to the status on the right.
            storage: {
              if (!root.currentPath) {
                return ""
              }

              var p = root.providerOf(root.currentPath)
              return p && typeof p.storageLabel === "function" ? p.storageLabel(root.currentPath) : ""
            }
            loading: root.currentPath !== "" && root.loadingPath === root.currentPath
            readOnly: editor.readOnly
            unsaved: root.dirty || root.saveInFlight(root.currentPath)
            statusText: root.statusText
            hoveredLink: editor.hoveredLink
            wordCount: editor.wordCount
            countVisible: root.currentPath !== "" && !editor.showingNotice
            background: Colors.token("statusbar.background")
            foreground: Colors.token("statusbar.foreground")
            accent: root.accent
            fontFamily: root.interfaceFont
            fontSize: root.captionFontSize
          }
        }
      }

      // ---- the pages, in the workspace's place: everything under the title
      // bar, so the bar itself stays live and its tabs stay reachable. Only
      // one is ever opened (root.page), and each is laid out as if it were
      // the only one, since the other takes no space while it is not.
      TextPage {
        id: settingsPage
        shortcutHandler: root.handleShortcut
        width: parent.width
        height: parent.height - titleBar.height
        opened: root.page === "settings"
        title: "Settings"
        subtitle: root.configPath
        bodyText: JSON.stringify(root.config, null, 2)
        property string configRevision: ""
        onOpenedChanged: {
          if (opened) {
            configRevision = settingsStore.revision
            settingsStore.check(function(result) {
              var trouble = result.error || settingsStore.problemSummary
              if (trouble) {
                settingsPage.showNotice(trouble, true)
              }
            })
          }
        }
        actionText: "Save"
        actionTooltip: "Write this to the config file" + shortcutRegistry.hint("app/savePage") + ". The page stays open"
        cornerRadius: root.chromeRadius
        background: root.background
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.interfaceFont
        onCloseRequested: root.closePage()
        // Saving does not close the page: the config is a file you edit,
        // not a question you answer, and a bad key is easiest to fix while
        // the text that holds it is still in front of you.
        onActionRequested: function(text) {
          settingsPage.showNotice("Saving…", false)
          root.applySettingsJson(text, function(result) {
            if (!result.error) {
              settingsPage.configRevision = settingsStore.revision
              settingsPage.markSaved(text)
            }
            settingsPage.showNotice(result.error || "Saved. Plugin changes take effect after restart.", !!result.error)
          }, settingsPage.configRevision)
        }
      }

      // The key bindings have only something to show, so the page locks its
      // text and carries no action — and the foot goes with it, giving the
      // height back to the listing.
      TextPage {
        id: keysPage
        shortcutHandler: root.handleShortcut
        width: parent.width
        height: parent.height - titleBar.height
        opened: root.page === "keys"
        title: "Key bindings"
        subtitle: "Getting around your notes without reaching for the mouse"
        bodyText: shortcutRegistry.helpText
        readOnly: true
        cornerRadius: root.chromeRadius
        background: root.background
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.interfaceFont
        onCloseRequested: root.closePage()
      }
    }

    ConfirmDialog {
      id: saveConfirm
      anchors.fill: parent
      opened: session.saveConfirmation !== null
      z: 11
      message: session.saveConfirmation ? session.saveConfirmation.message : ""
      confirmText: session.saveConfirmation ? session.saveConfirmation.action : ""
      accent: root.accent
      scrim: root.scrim
      fontFamily: root.interfaceFont
      onCanceled: session.answerSaveConfirmation(false)
      onConfirmed: session.answerSaveConfirmation(true)
    }

    ConfirmDialog {
      id: deleteConfirm
      anchors.fill: parent
      opened: root.deleteConfirmOpen
      z: 10
      iconText: "󰆴"
      message: "Delete this note?"
      confirmText: "Delete"
      accent: root.accent
      scrim: root.scrim
      fontFamily: root.interfaceFont
      onCanceled: root.cancelDelete()
      onConfirmed: root.confirmDelete()
    }

    ConfirmDialog {
      id: rowActionConfirm
      anchors.fill: parent
      opened: root.rowActionPending !== null
      z: 10
      iconText: root.rowActionPending ? root.rowActionPending.item.icon || "" : ""
      message: root.rowActionPending ? root.rowActionPending.item.confirm : ""
      confirmText: root.rowActionPending ? root.rowActionPending.item.title : ""
      accent: root.accent
      scrim: root.scrim
      fontFamily: root.interfaceFont
      onCanceled: root.cancelRowAction()
      onConfirmed: root.confirmRowAction()
    }

    PromptDialog {
      id: promptDialog
      anchors.fill: parent
      prompt: root.promptPending
      z: 10
      accent: root.accent
      scrim: root.scrim
      fontFamily: root.interfaceFont
      onCanceled: root.cancelPrompt()
      onSubmitted: function(name) {
        root.submitPrompt(name)
      }
    }

    // Over a page as over the notes: it changes neither, and the keyboard
    // is where it was once it closes.
    AboutDialog {
      id: aboutDialog
      anchors.fill: parent
      opened: root.aboutOpen
      z: 10
      version: root.version
      accent: root.accent
      scrim: root.scrim
      fontFamily: root.interfaceFont
      onCloseRequested: root.aboutOpen = false
    }
  }
}
