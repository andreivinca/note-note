import "../../services/platform"
import QtQuick
import "../../services/processes"
import "../../services/providers"
import "../../design"
import "../../design/controls"

// Notion: the pages shared with an internal integration, through the
// official API (notion.py). Setup is a pasted integration secret, stored by
// the provider itself; blocks are shown and edited as Markdown.
LaneProvider {
  id: root

  readonly property string id: "notion"
  readonly property string name: "Notion"
  readonly property url logo: Qt.resolvedUrl("logo.svg")
  readonly property bool markdown: true
  readonly property bool hasTitle: true
  readonly property bool canCreate: true
  readonly property bool canDelete: true
  readonly property bool canReorder: false
  readonly property bool canCreateSection: false
  // Formatting tools this provider can store (see docs/providers.md). No table:
  // Notion tables are not representable as Markdown tables here.
  readonly property var tools: ["bold", "italic", "underline", "strikeout", "highlight", "code",
                                "h1", "h2", "h3", "p", "ul", "ol", "todo", "indent", "outdent",
                                "quote", "codeblock", "rule", "link"]

  readonly property string dir: Platform.localPath(Qt.resolvedUrl(".")).replace(/\/$/, "")
  script: dir + "/notion.py"
  // Keyed to Notion's own limit: a Microsoft throttle has nothing to do
  // with it (docs/providers.md).
  laneKey: "notion"

  property bool configured: false
  property string workspace: ""
  property var pages: []          // [{ id, title, parent, edited }]
  // A page's text as last read or saved here, served again while the
  // page's edit time is still `version`.
  property var bodies: ({})       // id -> { title, body, editable, reason, version }
  // The integration the runs are made under (notion.py, SESSION_ENV): a new
  // one with every new secret. Each run carries it, and an answer that lands
  // after another has taken its place is refused (LaneProvider).
  property string integration: ""
  session: root.integration
  environment: ({ NOTE_NOTE_NOTION_SESSION: root.integration })

  // Another secret is another integration, likely another workspace: what
  // was listed and read under the old one goes before the new one lists,
  // so none of it is shown as the new workspace's.
  function switchIntegration(integration) {
    if (integration === root.integration) {
      return
    }
    root.integration = integration
    root.pages = []
    root.bodies = ({})
    root.rebuild()
  }

  function idOf(path) { return path.substring(root.id.length + 1) }
  function pathOf(id) { return root.id + ":" + id }
  function pageAt(path) {
    var id = idOf(path)
    for (var i = 0; i < root.pages.length; i++) {
      if (root.pages[i].id === id) {
        return root.pages[i]
      }
    }
    return null
  }

  // A page's right-click menu (docs/providers.md, `menu`): the app's own delete.
  readonly property var noteMenu: [{ id: "delete", title: "Delete", icon: "󰆴", command: "deleteNote" }]

  function rebuild() {
    var rows = []
    var footerActions = []
    if (!root.configured) {
      rows.push({ kind: "action", path: "setup", title: "Set up…", icon: "󰒓" })
    } else {
      for (var i = 0; i < root.pages.length; i++) {
        rows.push({ kind: "note", path: pathOf(root.pages[i].id), title: root.pages[i].title, preview: "", version: root.pages[i].edited || "", modified: root.pages[i].edited || "",
                    menu: root.noteMenu })
      }
      if (root.pages.length > 0) {
        footerActions.push({ path: "newNote", title: "New Note", icon: "󰐕", shortcut: "newNote" })
      }
      footerActions.push({ path: "refresh", title: "Refresh", icon: "󰑐" })
      footerActions.push({ path: "settings", title: "Settings…" + (root.workspace ? " (" + root.workspace + ")" : ""), icon: "󰒓" })
    }
    // Notion is black and white, which has no hue to soften; a warm
    // neutral is the honest answer.
    root.sections = [{ key: "notion", name: "Notion", color: "#B8B0A8", rows: rows, footerActions: footerActions }]
    root.updated()
  }

  // No `search()` here, deliberately: the public API's search endpoint
  // matches page *titles* only (developers.notion.com/reference/post-search —
  // the page is titled "Search by title"), so the only way to search content
  // would be fetching every page's blocks on every query. The titles are
  // already in the listing, where the host matches them itself.
  function crumb(path) { return root.workspace ? "Notion › " + root.workspace : "Notion" }
  // New pages go under the page you are on; otherwise under the first page
  // (the API cannot create top-level pages).
  function createTargetFor(path) {
    var pg = pageAt(path)
    if (pg) {
      return "parent:" + pg.id
    }
    return root.pages.length ? "parent:" + root.pages[0].id : ""
  }
  // One search request per minute while open.
  property int pollTick: 0
  function poll() {
    if (!root.configured) {
      return
    }
    root.pollTick++
    if (root.pollTick % 3 !== 0) {
      return
    }
    root.listPages(true)
  }

  function action(id) {
    if (id === "newNote" && root.configured) {
      root.host.newNote(root.id, createTargetFor(root.host.currentPath))
    } else if (id === "setup" || id === "settings") {
      root.viewRequested(root.configured ? "Notion — settings" : "Set up Notion", setupView, {})
    } else if (id === "refresh") {
      root.listPages(true)
    }
  }

  function refresh() {
    statusProc.start()
  }

  // The listing. Deduped, so the poll and an open() collapse into one; a
  // Refresh replaces a queued one so the user's explicit ask is the one sent.
  function listPages(force) {
    if (!root.rq || !root.configured) {
      return
    }
    root.rq.enqueue({ key: "list", mode: force ? "replace" : "dedupe", priority: 1, owner: root, label: "listing" },
      function(ctx) { root.runScript(["list"].concat(force ? [] : ["--max-age", "300"]), "", ctx) },
      function(r) {
        if (!r) {
          return
        }
        if (r.error) {
          root.statusRequested("Notion: " + r.error)
        } else if (r.pages instanceof Array) {
          root.pages = r.pages
        }
        root.rebuild()
      })
  }

  // ── notes ───────────────────────────────────────────────────────────
  function load(path, cb) {
    var id = idOf(path), cached = root.bodies[id], pg = pageAt(path)
    if (cached && (!pg || cached.version === (pg.edited || ""))) {
      cb({ title: cached.title, body: cached.body, editable: cached.editable, reason: cached.reason || "",
           version: cached.version || "" })
      return
    }
    if (!root.rq) {
      cb({ error: "not ready" })
      return
    }
    // The handle goes back to the caller: the host withdraws the load of a
    // note the user has stepped past, so the one they stopped on is not
    // stuck queueing behind it.
    return root.rq.enqueue({ key: "load:" + path, mode: "dedupe", priority: 0, owner: root, label: "page" },
      function(ctx) { root.runScript(["page", id], "", ctx) },
      function(r) {
        if (!r) {
          if (cb) {
            cb({ error: "not loaded — the window closed" })
          }
          return
        }
        if (r.error) {
          if (cb) {
            cb({ error: r.error })
          }
          return
        }
        // The page's own edit time, read with its blocks: a listing that
        // lands meanwhile may already name a later one.
        var b = root.bodies
        var loaded = { title: r.title || "", body: r.body || "", editable: r.editable === true,
                       reason: r.reason || "", version: r.edited || "" }
        b[root.idOf(path)] = loaded
        root.bodies = b
        if (cb) {
          cb(loaded)
        }
      })
  }

  // The model follows the backend, never runs ahead of it: a page's title
  // and body change here when Notion has taken them, and a page leaves here
  // when Notion has removed it. The host keeps the draft of a save in
  // flight (services/notes/NoteSession.qml), so nothing waits on this; a
  // model that moved first would serve a failed save's text as the page,
  // and show a failed delete as done.
  function save(path, title, body, cb) {
    if (!root.rq) {
      if (cb) {
        cb({ error: "not ready" })
      }
      return
    }
    var id = idOf(path)
    var payload = JSON.stringify({ title: title, body: body })
    root.rq.enqueue({ key: "page:" + id, mode: "replace", priority: 0, owner: root, flush: true, label: "save" },
      function(ctx) { root.runScript(["update", id, "-"], payload, ctx) },
      function(r, info) {
        if (!r) {
          if (cb) {
            cb(root.unsentSave(info))
          }
          return
        }
        if (r.error) {
          if (cb) {
            cb({ error: r.error })
          }
          return
        }
        // The page's edit time as this save left it is its version
        // everywhere: in its row, on the text kept for it, and in the
        // answer, so the next listing finds the page as saved here.
        var edited = r.edited || ""
        var b = root.bodies
        b[id] = { title: title, body: body, editable: true, reason: "", version: edited }
        root.bodies = b
        root.pages = root.pages.map(function(page) {
          return page.id === id ? { id: id, title: title, parent: page.parent, edited: edited || page.edited } : page
        })
        rebuild()
        if (cb) {
          cb({ version: edited })
        }
      })
  }

  function create(target, cb) {
    if (!root.configured || !root.rq) {
      if (cb) {
        cb({ error: "not ready" })
      }
      return
    }
    var parent = target === "new" ? (root.pages.length ? root.pages[0].id : "") : (target.indexOf("parent:") === 0 ? target.substring(7) : "")
    if (!parent) {
      if (cb) {
        cb({ error: "share at least one page with the integration first — new pages need a parent" })
      }
      return
    }
    root.statusRequested("Creating a Notion page…")
    root.rq.enqueue({ key: "create:" + parent, mode: "append", priority: 0, owner: root, flush: true, label: "new page" },
      function(ctx) { root.runScript(["create", parent, "-"], JSON.stringify({ title: "", body: "" }), ctx) },
      function(r) {
        root.statusRequested("")
        if (!r) {
          if (cb) {
            cb({ error: "the window closed before the page was made" })
          }
          return
        }
        if (r.error) {
          if (cb) {
            cb({ error: r.error })
          }
          return
        }
        root.pages = [r.page].concat(root.pages)
        var b = root.bodies
        b[r.page.id] = { title: "", body: "", editable: true, reason: "", version: r.page.edited || "" }
        root.bodies = b
        root.rebuild()
        if (cb) {
          cb({ path: root.pathOf(r.page.id) })
        }
      })
  }

  function remove(path, cb) {
    if (!root.rq) {
      if (cb) {
        cb({ error: "not ready" })
      }
      return
    }
    var id = idOf(path)
    root.rq.enqueue({ key: "page:" + id, mode: "replace", priority: 0, owner: root, flush: true, label: "delete" },
      function(ctx) { root.runScript(["delete", id], "", ctx) },
      function(r) {
        if (!r) {
          if (cb) {
            cb({ error: "not deleted — the request was cancelled" })
          }
          return
        }
        if (!r.error) {
          root.pages = root.pages.filter(function(p) { return p.id !== id })
          rebuild()
        }
        if (cb) {
          cb(r.error ? { error: r.error } : {})
        }
      })
  }

  // ── processes ───────────────────────────────────────────────────────
  ProcessTask {
    id: statusProc
    command: ["python3", root.script, "status"]
    raw: true
    onFinished: function(result) {
      var st = root.parse(result.text || "")
      if (st.error) {
        // The setup is whatever it was; an unreadable answer is said, not
        // taken for "not configured", which would throw the pages away.
        root.statusRequested(root.name + ": could not check the setup — " + st.error)
        return
      }
      var wasConfigured = root.configured
      root.configured = st.configured === true
      root.workspace = st.workspace || ""
      if (!root.configured) {
        if (wasConfigured) {
          root.pages = []
          root.bodies = ({})
        }
        rebuild()
        return
      }
      root.switchIntegration(st.session || "")
      cachedProc.session = root.integration
      cachedProc.start()
      root.listPages(false)
    }
  }
  // The cache, read straight off disk: no request, so no lane — the sidebar
  // fills instantly and keeps filling while Notion is parked. A reading that
  // lands after another integration was set up is the old one's, unshown.
  ProcessTask {
    id: cachedProc
    property string session: ""
    command: ["python3", root.script, "list", "--cached"]
    raw: true
    onFinished: function(result) {
      if (cachedProc.session !== root.integration) {
        return
      }
      var res = root.parse(result.text || "")
      if (!res.error && res.pages instanceof Array) {
        root.pages = res.pages
      }
      root.rebuild()
    }
  }
  // Removing the secret is the sign-out (notion.py logout). One the script
  // could not remove leaves the setup as it was and says why; a page cache
  // that stayed behind is said beside a sign-out that did happen.
  function removeIntegration() {
    logoutProc.start()
  }
  ProcessTask {
    id: logoutProc
    command: ["python3", root.script, "logout"]
    onFinished: function(result) {
      if (result.error || result.ok !== true) {
        root.noticeRequested("Could not remove the Notion integration",
          result.error || "the removal could not be confirmed", "", [])
        return
      }
      if (result.warning) {
        root.statusRequested(root.name + ": " + result.warning)
      }
      root.bodies = ({})
      root.refresh()
    }
  }

  // ── setup: the provider's own screen ────────────────────────────────
  property bool setupBusy: false
  property string setupError: ""
  function submitToken(token) {
    var t = token.trim()
    if (!t) {
      root.setupError = "Paste the integration secret."
      return
    }
    if (!root.rq) {
      root.setupError = "The request queue is not available."
      return
    }
    root.setupBusy = true
    root.setupError = ""
    // Verifying the secret is a request to Notion like any other, so it is
    // paced like one — and it is interactive, so it goes ahead of any listing.
    root.rq.enqueue({ key: "setup", mode: "replace", priority: 0, owner: root, flush: true, label: "setup" },
      function(ctx) { root.runScript(["setup", "-"], JSON.stringify({ token: t }), ctx) },
      function(r, info) {
        root.setupBusy = false
        if (!r) {
          root.setupError = info.cancelled ? "The window closed before the secret was checked." : ""
          return
        }
        if (r.error) {
          root.setupError = r.error
          return
        }
        root.setupError = ""
        root.switchIntegration(r.session || "")
        root.viewCleared()
        root.refresh()
      })
  }

  Component {
    id: setupView
    FocusScope {
      id: view
      property bool confirmingRemove: false
      width: parent ? parent.width : Style.space(600)
      height: column.implicitHeight

      Column {
        id: column
        spacing: Style.spacing.md
        leftPadding: Style.spacing.md
        topPadding: Style.spacing.md

        Text {
          textFormat: Text.PlainText
          width: Style.space(560)
          wrapMode: Text.Wrap
          lineHeight: 1.25
          text: "Note Note talks to Notion through an integration of your own:\n\n"
              + "1. Open notion.so/profile/integrations and create an internal integration for your workspace (any name, read + update + insert content).\n"
              + "2. Copy its Internal Integration Secret and paste it below.\n"
              + "3. In Notion, open each page you want here → ··· → Connections → add the integration. Sub-pages come along.\n\n"
              + "The secret is stored only on this machine, readable by you alone."
          color: Colors.menu.text
          font.family: Style.font.menuFamily
          font.pixelSize: Style.font.body
        }
        TextField {
          id: tokenField
          width: Style.space(420)
          placeholderText: "ntn_… or secret_…"
          password: true
          foreground: Colors.menu.text
          accent: Colors.accent
          font.family: Style.font.menuFamily
          focus: true
          Keys.onReturnPressed: root.submitToken(text)
        }
        Text {
          textFormat: Text.PlainText
          visible: root.setupError.length > 0
          text: root.setupError
          color: Colors.urgent
          font.family: Style.font.menuFamily
          font.pixelSize: Style.font.bodySmall
        }
        Row {
          spacing: Style.spacing.sm
          Button {
            text: root.setupBusy ? "Checking…" : "Save"
            iconText: "󰆓"
            bordered: true
            enabled: !root.setupBusy
            foreground: Colors.menu.text
            accent: Colors.accent
            onClicked: root.submitToken(tokenField.text)
          }
          Button {
            text: "Cancel"
            bordered: true
            foreground: Colors.menu.text
            accent: Colors.accent
            onClicked: root.viewCleared()
          }
          // Confirmed inline, unlike the sign-out confirms elsewhere: this
          // button lives inside the setup view, and a notice would replace
          // the view — half-pasted token and all.
          Button {
            visible: root.configured && !view.confirmingRemove
            text: "Remove integration"
            iconText: "󰍃"
            bordered: true
            foreground: Colors.menu.text
            accent: Colors.accent
            onClicked: view.confirmingRemove = true
          }
          Button {
            visible: root.configured && view.confirmingRemove
            text: "Really remove it?"
            bordered: true
            foreground: Colors.urgent
            accent: Colors.accent
            onClicked: {
              root.viewCleared()
              root.removeIntegration()
            }
          }
          Button {
            visible: root.configured && view.confirmingRemove
            text: "Keep it"
            bordered: true
            foreground: Colors.menu.text
            accent: Colors.accent
            onClicked: view.confirmingRemove = false
          }
        }
      }
    }
  }
}
