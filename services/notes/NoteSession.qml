import QtQuick

// Owns document identity, load generations, drafts and save completion.
// UI, provider lookup and status presentation are injected, so transitions
// can be exercised with delayed providers without a desktop or account.
Item {
  id: session
  property var editor: null
  property var providerFor: null
  property var versionFor: null
  // report(message, kind): what the session has to say, and about what.
  // "note" is the note on screen — its load, why it is read-only, a
  // refusal — worth saying only to whoever is looking; "save" is the
  // outcome of a write the user made, a save or a delete, which must reach
  // them even when it lands while the window is away.
  property var report: null

  property string currentPath: ""
  property bool loadingNote: false
  property bool loadFailed: false
  property bool dirty: false
  // Held by an operation that must not see the note change (lock).
  property bool locked: false
  // Whether the provider lets the displayed document be written: what its
  // load said (noteReady). One of the conditions `writable` weighs.
  property bool documentEditable: false
  // The merge conflict under review for the open note, or null. The review
  // is the session's own: it stands in the editor until the user answers it
  // or the note goes, whatever notices come and go over it meanwhile.
  property var conflict: null
  // A provider can require consent for a specific write. It belongs to
  // the failed draft, so a late answer cannot authorize a different edit.
  property var saveConfirmation: null
  // The editor may change the document: one is shown, loaded, the
  // provider's to write, held by no operation and under no review. The
  // editor's read-only flag is this, bound where the two are put together
  // (Workspace.qml): nothing pushes it, so no transition can leave it stale.
  readonly property bool writable: session.currentPath !== "" && !session.loadingNote && !session.loadFailed
    && !session.locked && session.conflict === null && !session.saveConfirmation && session.documentEditable
  property string loadingPath: ""
  property var loadHandle: null
  property string loadedVersion: ""
  // Opaque provider baseline belonging to the document actually displayed.
  property var editingView: null
  property int noteLoadSeq: 0
  property var saveEpoch: ({})
  // What the open note's provider is known to hold, in the editor's own
  // form: { path, document } (snapshotDocument), or null. A save of exactly
  // that changes nothing and is not sent — a space typed and taken back
  // costs no request, and OneNote's are rationed. Known from the note shown
  // as loaded and from its save landing; forgotten as a save starts, since
  // nobody knows what the provider holds until it lands, nor after it fails,
  // and as a note is opened or deleted.
  property var stored: null
  property var savesPending: ({})
  // Replaced wholesale, never mutated (setDraft), like savesPending:
  // unsavedTitles follows them.
  property var drafts: ({})
  // The titles the list shows over its providers' while they are unsaved:
  // path -> title. The open note's is the editor's while it holds edits no
  // save has taken yet; any other's is the one its draft carries — a save
  // still in flight, or one that failed and is kept. A note leaves once its
  // save lands, and its provider's row says the same by then.
  readonly property var unsavedTitles: {
    var titles = {}
    for (var path in session.drafts) {
      titles[path] = session.drafts[path].document.title
    }
    if (session.dirty) {
      titles[session.currentPath] = session.editor.title
    }
    return titles
  }
  property var pathAliases: ({})
  property var pendingDeletions: ({})
  readonly property bool busy: Object.keys(session.savesPending).length > 0 || Object.keys(session.pendingDeletions).length > 0
  readonly property string notDisplayable: "This note could not be displayed — it has not been changed"

  function resolvedPath(path) {
    return session.pathAliases[path] || path
  }

  // A note's identity changes under it — a remote note's provisional one
  // replaced as it is created, a local note moved with its folder — without
  // loading the document again or changing the caret and undo history.
  // Callbacks accepted under the old identity still settle the same draft.
  // An alias leads from a path out of use to the one in use, never further:
  // a path in use again (a folder renamed back) is nobody's alias, and the
  // aliases that led to `previous` lead to `next` now.
  function replacePath(previous, next, view) {
    delete session.pathAliases[next]
    for (var alias in session.pathAliases) {
      if (session.pathAliases[alias] === previous) {
        session.pathAliases[alias] = next
      }
    }
    session.pathAliases[previous] = next
    if (previous in session.saveEpoch) {
      session.saveEpoch[next] = session.saveEpoch[previous]
      delete session.saveEpoch[previous]
    }
    if (session.stored && session.stored.path === previous) {
      session.stored = { path: next, document: session.stored.document }
    }
    var drafts = Object.assign({}, session.drafts)
    if (previous in drafts) {
      drafts[next] = drafts[previous]
      delete drafts[previous]
    }
    session.drafts = drafts
    var pending = Object.assign({}, session.savesPending)
    if (previous in pending) {
      pending[next] = pending[previous]
      delete pending[previous]
    }
    session.savesPending = pending
    var deletions = Object.assign({}, session.pendingDeletions)
    if (previous in deletions) {
      deletions[next] = deletions[previous]
      delete deletions[previous]
      deletions[next].view = deletions[next].view || view || null
    }
    session.pendingDeletions = deletions
    var draft = session.drafts[next]
    if (draft && !draft.view) {
      draft.view = view || null
    }
    if (session.loadingPath === previous) {
      session.loadingPath = next
    }
    if (session.currentPath === previous) {
      session.currentPath = next
      session.editingView = session.editingView || view || null
    }
  }

  // Holds the open note still while an operation that must not see it
  // change finishes — a delete, a settings change draining its writes, a
  // row's action.
  function lock() {
    session.locked = true
  }

  function unlock() {
    session.locked = false
  }

  function showConflict(path, conflict) {
    path = session.resolvedPath(path)
    if (path !== session.currentPath || session.saveInFlight(path)) {
      return
    }
    var provider = session.providerFor(path)
    session.conflict = conflict
    editor.showConflict({
      conflict: conflict,
      // The other copy goes by the provider's name, or by what the provider
      // calls it when its own name is the app's (the local notebooks').
      remoteName: provider ? provider.conflictSource || provider.name : "Elsewhere",
      retry: function() {
        if (path !== session.currentPath) {
          return
        }
        session.closeConflict()
        session.flushSave()
      },
      continueEditing: function() {
        if (path !== session.currentPath) {
          return
        }
        session.closeConflict()
      },
      resolve: function(choices) {
        if (path !== session.currentPath) {
          return
        }
        session.closeConflict()
        session.flushSave({ id: conflict.id, choices: choices })
      }
    })
  }

  // The review goes — answered, or its note put away — and the note is
  // editable again unless something else holds it.
  function closeConflict() {
    session.conflict = null
    editor.clearConflict()
  }

  function cancelLoad() {
    var handle = session.loadHandle
    session.loadHandle = null
    if (handle) {
      handle.cancel()
    }
  }

  function selectPath(path) {
    path = session.resolvedPath(path)
    if (session.locked || path === session.currentPath || (path && !session.providerFor(path))) {
      return
    }
    session.flushSave()
    session.currentPath = path
    session.load(false)
  }

  // Puts the note away for the caller that holds the lock: a settings
  // commit retiring the provider whose note is open, or a row action that
  // took the open note with it. selectPath refuses while locked, and it
  // flushes; this does neither: the caller already saved, and holds the
  // lock for exactly that reason.
  function putAway() {
    session.currentPath = ""
    session.load(false)
  }

  function reloadCurrent() {
    if (!session.locked && !session.dirty && !session.saveInFlight(session.currentPath)) {
      session.load(true)
    }
  }

  function load(reload) {
    var path = session.currentPath
    var generation = ++session.noteLoadSeq
    session.cancelLoad()
    session.loadingNote = true
    session.loadFailed = false
    session.loadingPath = path
    session.dirty = false
    session.editingView = null
    session.stored = null
    // The version belongs to the document this load shows: a draft or a
    // failed load shows no provider version, and the next listing's is
    // taken as it stands (reconcile).
    session.loadedVersion = ""
    // A note opens at its top (NoteEditor.showBody); a reload in place
    // keeps the caret and the scroll where the reader had them.
    var view = reload ? editor.viewState() : null
    editor.clearNotice()
    session.closeConflict()
    session.saveConfirmation = null
    editor.documentBase = ""
    if (!reload) {
      editor.setNote("", "")
    }
    if (!path) {
      session.loadingNote = false
      return
    }
    // An accepted save can outlive selection. Returning to that note shows
    // its captured document, including a draft whose conversion/save failed.
    var draft = session.drafts[path]
    if (draft) {
      editor.restoreDocument(draft.document)
      session.editingView = draft.view || null
      session.noteReady(false, "")
      session.dirty = !!draft.error
      if (draft.conflict) {
        session.showConflict(path, draft.conflict)
      } else if (draft.confirmation) {
        session.saveConfirmation = draft.confirmation
      }
      return
    }
    var provider = session.providerFor(path)
    if (!provider) {
      session.noteUnavailable("The notebook is not available")
      return
    }
    var handle = provider.load(path, function(result) {
      if (!session.ownsLoad(path, generation)) {
        return
      }
      session.loadHandle = null
      if (result.error) {
        session.noteUnavailable(provider.name + ": " + result.error)
        return
      }
      session.loadedVersion = result.version || session.versionFor(session.resolvedPath(path))
      editor.documentBase = result.base || ""
      editor.setNote(result.title || "", result.body || "", function(shown, unkept) {
        if (!session.ownsLoad(path, generation)) {
          return
        }
        if (!shown) {
          session.noteUnavailable(session.notDisplayable)
          return
        }
        if (view) {
          editor.restoreViewState(view)
        }
        session.editingView = result.view || (session.resolvedPath(path) !== path ? session.editingView : null)
        session.noteReady(result.editable === false || !!unkept, result.reason || unkept || "")
        if (result.recovered) {
          session.dirty = true
          session.setDraft(session.resolvedPath(path), { document: editor.snapshotDocument(),
              view: session.editingView, error: "Recovered unsaved changes", conflict: result.conflict })
          session.report("Recovered unsaved changes", "note")
          if (result.conflict) {
            session.showConflict(path, result.conflict)
          } else if (result.retry) {
            // Once this load has settled: the save it asks for reads the
            // session's state, which this very callback is still writing.
            Qt.callLater(function() {
              if (session.ownsLoad(path, generation) && !session.saveInFlight(path)) {
                session.flushSave()
              }
            })
          }
        } else {
          session.stored = { path: session.resolvedPath(path), document: editor.snapshotDocument() }
          if (reload) {
            session.report(provider.name + ": reloaded, changed elsewhere", "note")
          }
        }
      })
    })
    // A synchronous provider may have finished before returning its handle.
    if (session.ownsLoad(path, generation) && session.loadingNote) {
      session.loadHandle = handle || null
    }
  }

  function ownsLoad(path, generation) {
    return session.currentPath === session.resolvedPath(path) && session.noteLoadSeq === generation
  }

  // `reason` is the provider's own words for why the note is read-only, said
  // once on the status line; the view bar keeps showing "Read-only" after it.
  function noteReady(readOnly, reason) {
    session.documentEditable = !readOnly
    session.loadFailed = false
    session.loadingNote = false
    session.loadingPath = ""
    session.dirty = false
    if (readOnly && reason) {
      session.report(reason, "note")
    }
  }

  function noteUnavailable(message) {
    session.loadFailed = true
    session.loadingNote = false
    session.loadingPath = ""
    session.report(message, "note")
  }

  function onEdited() {
    if (!session.writable) {
      return
    }
    session.dirty = true
    var provider = session.providerFor(session.currentPath)
    if (provider && typeof provider.noteEdited === "function") {
      provider.noteEdited(session.currentPath)
    } else {
      schedule.path = session.currentPath
      schedule.restart()
    }
  }

  Timer {
    id: schedule
    property string path: ""
    interval: 1500
    onTriggered: {
      if (path === session.currentPath) {
        session.flushSave()
      }
    }
  }

  function saveInFlight(path) {
    return (session.savesPending[session.resolvedPath(path)] || 0) > 0
  }

  // Whether `document` (snapshotDocument) is what the provider of `path`
  // already holds.
  function isStored(path, document) {
    var known = session.stored
    return !!known && known.path === path && known.document.title === document.title
      && known.document.body === document.body
  }

  // A draft carries its document and view, plus any error and review.
  // Passing null drops it.
  function setDraft(path, draft) {
    var drafts = Object.assign({}, session.drafts)
    if (draft) {
      drafts[path] = draft
    } else {
      delete drafts[path]
    }
    session.drafts = drafts
  }

  function countSave(path, delta) {
    path = session.resolvedPath(path)
    var count = (session.savesPending[path] || 0) + delta
    var pending = Object.assign({}, session.savesPending)
    if (count > 0) {
      pending[path] = count
    } else {
      delete pending[path]
    }
    session.savesPending = pending
  }

  // Used only after the user confirms deleting this note, or the notebook
  // or section it was in.
  function cancelPendingSave(path) {
    path = session.resolvedPath(path)
    if (path) {
      session.saveEpoch[path] = (session.saveEpoch[path] || 0) + 1
      session.setDraft(path, null)
    }
    if (session.stored && session.stored.path === path) {
      session.stored = null
    }
  }

  // The session reports every delete it does not complete, whether refused
  // here or failed by the provider, so its callers act on success only.
  function remove(path, callback) {
    path = session.resolvedPath(path)
    if (session.pendingDeletions[path]) {
      session.refuseRemoval("The note is already being deleted", callback)
      return
    }
    if (session.locked) {
      session.refuseRemoval("A note operation is still finishing", callback)
      return
    }
    var provider = session.providerFor(path)
    if (!provider) {
      session.refuseRemoval("The notebook is not available", callback)
      return
    }
    var current = path === session.currentPath
    // The open note, when it is another, is saved first, as before any
    // operation that holds the note still: a save it asks for meanwhile
    // would find the session locked and be lost.
    if (!current) {
      session.flushSave()
    }
    var unsaved = session.holdForDeletion(path)
    session.lock()
    provider.remove(path, function(result) {
      path = session.resolvedPath(path)
      if (!result.pending) {
        session.finishDeletion(path, result)
      }
      if (current) {
        session.dirty = !!result.error && unsaved
      }
      session.unlock()
      callback(result)
    })
  }

  // Sets a note's unsaved text aside while a delete runs, its saves
  // stopped: a delete that fails gives it back as a draft (finishDeletion).
  // Answers whether the note held unsaved text.
  function holdForDeletion(path) {
    path = session.resolvedPath(path)
    var held = session.pendingDeletions[path]
    if (held) {
      // A delete already under way holds the note's text, and keeps it.
      return held.unsaved
    }
    var current = path === session.currentPath
    var recovery = current ? editor.snapshotDocument() : (session.drafts[path] || {}).document
    var recoveryView = current ? session.editingView : (session.drafts[path] || {}).view
    var unsaved = current ? session.dirty || session.saveInFlight(path) : !!session.drafts[path]
    session.cancelPendingSave(path)
    var deletions = Object.assign({}, session.pendingDeletions)
    deletions[path] = { document: recovery, view: recoveryView, unsaved: unsaved }
    session.pendingDeletions = deletions
    return unsaved
  }

  function refuseRemoval(message, callback) {
    session.report(message, "note")
    callback({ error: message })
  }

  // An optimistic delete releases the editor immediately, but keeps its
  // recovery document until the provider confirms the remote outcome.
  function finishDeletion(path, result) {
    path = session.resolvedPath(path)
    var recovery = session.pendingDeletions[path]
    if (!recovery) {
      return
    }
    if (result.error) {
      if (recovery.document && recovery.unsaved && !session.drafts[path]) {
        session.setDraft(path, { document: recovery.document, view: recovery.view,
            error: result.error })
        if (path === session.currentPath) {
          session.dirty = true
        }
      }
      var provider = session.providerFor(path)
      session.report((provider ? provider.name + ": " : "") + result.error, "save")
    }
    var deletions = Object.assign({}, session.pendingDeletions)
    delete deletions[path]
    session.pendingDeletions = deletions
  }

  function answerSaveConfirmation(accepted) {
    var pending = session.saveConfirmation
    session.saveConfirmation = null
    var draft = session.drafts[session.currentPath]
    if (!pending || !draft || draft.confirmation !== pending) {
      return
    }
    draft.confirmation = null
    if (accepted) {
      session.flushSave(draft.resolution, pending.token)
    } else {
      session.report(draft.error, "save")
    }
  }

  function flushSave(resolution, confirmation) {
    var path = session.currentPath
    if (!session.dirty || !session.writable) {
      return
    }
    var provider = session.providerFor(path)
    if (!provider) {
      return
    }
    var document = editor.snapshotDocument()
    if (session.isStored(path, document)) {
      session.dirty = false
      return
    }
    session.stored = null
    var epoch = (session.saveEpoch[path] || 0) + 1
    session.saveEpoch[path] = epoch
    var draft = { document: document, view: session.editingView, error: "", resolution: resolution }
    session.setDraft(path, draft)
    session.dirty = false
    session.loadedVersion = ""
    session.countSave(path, 1)
    editor.requestMarkdown(function(body, ok) {
      path = session.resolvedPath(path)
      if (session.saveEpoch[path] !== epoch) {
        session.countSave(path, -1)
        return
      }
      if (!ok) {
        session.finishSave(path, draft, { error: "the note could not be read for saving" })
        return
      }
      provider.save(path, draft.document.title, body, function(result) {
        session.finishSave(path, draft, result || {})
      }, { view: draft.view, resolution: resolution, confirmation: confirmation })
    })
  }

  function finishSave(path, draft, result) {
    path = session.resolvedPath(path)
    var showConflict = false
    if (session.drafts[path] === draft) {
      if (result.error) {
        // A conflict computed for an older edit cannot decide newer text.
        var newerEdits = path === session.currentPath && session.dirty
        draft.conflict = newerEdits ? null : result.conflict
        draft.confirmation = newerEdits ? null : result.confirmation
        showConflict = !!draft.conflict && path === session.currentPath
        draft.error = result.error
        if (path === session.currentPath) {
          session.dirty = true
          if (draft.confirmation) {
            session.saveConfirmation = draft.confirmation
          }
        }
      } else {
        session.setDraft(path, null)
        // A merge leaves the provider holding more than this draft; a note
        // no longer open is known again when it is.
        if (!result.merged && path === session.currentPath) {
          session.stored = { path: path, document: draft.document }
        }
        if (path === session.currentPath && !session.dirty && result.version) {
          session.loadedVersion = result.version
        }
      }
    }
    if ((result.error || result.warning) && (!result.confirmation || session.saveConfirmation !== result.confirmation)) {
      session.report(result.error || result.warning, "save")
    }
    // Release last: observers checking whether retirement is safe see the
    // final draft/error state, never a gap before a failed draft is restored.
    session.countSave(path, -1)
    if (showConflict) {
      session.showConflict(path, result.conflict)
    }
  }

  function reconcile(exists, version) {
    if (session.locked || session.loadingNote || session.dirty || session.saveInFlight(session.currentPath)) {
      return
    }
    if (session.currentPath && !exists) {
      session.selectPath("")
    } else if (session.currentPath && version && session.loadedVersion && version !== session.loadedVersion) {
      session.reloadCurrent()
    } else if (version && !session.loadedVersion) {
      session.loadedVersion = version
    }
  }

  function failureFor(providerIds) {
    for (var path in session.drafts) {
      if (providerIds.indexOf(path.substring(0, path.indexOf(":"))) >= 0 && session.drafts[path].error) {
        return "A note has unsaved changes: " + session.drafts[path].error
      }
    }
    return ""
  }
}
