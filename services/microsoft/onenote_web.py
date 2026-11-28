"""WORKAROUND: OneNote's web revision service, and the OneDrive files it
reaches a personal notebook's sections through.

The service (ENDPOINT) is an undocumented Microsoft interface, not a Graph
API. The OneNote provider writes through it what Graph cannot: page order,
blank-line removal and native list edits, all changing the objects its
revision_objects.py reads. Credentials are minted through Graph's driveItem
preview and live only in this process. No browser cookies, HAR files or
account-specific identifiers are needed. See docs/onenote-page-order.md for
the compatibility boundary, and README.md beside this file for what would
replace it.

A personal notebook's sections and groups are files and folders in its
owner's OneDrive, and their OneNote IDs name those items (PERSONAL_ID):
`section_item` and `group_item` find them, which is also how a section or a
group is renamed or deleted, since Graph's OneNote API can do neither.
"""
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import msgraph
import provider_io
import ratelimit

# HIGH-RISK WORKAROUND: observed personal-ID shape, not a documented mapping.
# A personal notebook or section ID is "0-" and its OneDrive item ID: the
# drive ID without its leading zeros (drive_of), "!", then the item's number
# or, for items OneDrive created since it changed formats, "s" and a GUID
# (docs/onenote-section-order.md). Keep this restriction; do not infer
# support for other notebook ID formats.
PERSONAL_ID = re.compile(r"0-([0-9A-Fa-f]{1,16}!(?:[0-9]+|s[0-9A-Fa-f]{32}))\Z")

NIL = "00000000-0000-0000-0000-000000000000|0"
# The web client's unknown-root sentinel, resolved by the server on reads.
UNKNOWN_ROOT = "40c4a0be-3ff1-49c7-b169-ba9d74e0724c|1"
ENDPOINT = "https://onenote.officeapps.live.com/o/OneNote.ashx"
EDITOR_ROLES = ("owner", "contributor")
MAX_BODY = 16 * 1024 * 1024
MAX_SECONDS = 120
# The service is not OneNote's Graph API and counts against none of Graph's
# limits. Microsoft publishes none of its own, so it is held to the OneNote
# API's: the same windows as onenote.py's budget, kept apart from it.
RATE_KEY = "onenote-web"
RATE_WINDOWS = [(60, 100), (3600, 350)]


class WebError(msgraph.GraphError):
    """An operation that must settle visibly, without automatic job replay."""


class SectionGone(WebError):
    """The section's file is no longer in OneDrive: it was deleted or moved
    away since the notebook was listed."""


def writable_notebook(notebook):
    """Whether the service can write this notebook's sections.

    Their files live in the owner's personal OneDrive, which the account
    reaches when it owns the notebook or may edit it. Provider.qml's
    sectionFileWritable() offers its writes on the same terms.
    """
    return (str(notebook.get("userRole", "")).lower() in EDITOR_ROLES
            and bool(PERSONAL_ID.fullmatch(str(notebook.get("id", "")))))


def write_granted():
    """Whether the sign-in holds the Files.ReadWrite the service needs. One
    made before the app asked for it does not, and Provider.qml asks to sign
    in again."""
    msgraph.access_token()
    token = msgraph.signed_in(msgraph.config()[0]) or {}
    return "Files.ReadWrite" in token.get("scope", "").split()


def drive_of(item_id):
    """The drive holding a OneDrive item. An item ID writes the drive ID
    without its leading zeros, which the drive ID itself, and the preview
    and file URLs naming it, keep: drive 015CAE1537A887F1 holds item
    15CAE1537A887F1!126."""
    return item_id.split("!", 1)[0].rjust(16, "0")


def personal_item(identifier):
    match = PERSONAL_ID.fullmatch(str(identifier))
    if not match:
        raise WebError("OneNote's revision service reaches only sections of personal notebooks")
    return match[1]


def section_item(section, graph=msgraph.graph):
    """The section's .one file, as a Graph item path, once Graph confirms it
    is that file. It lives in its owner's OneDrive; a notebook shared with
    this account is reached by that drive, not /me/drive."""
    item_id = personal_item(section["id"])
    drive_id = drive_of(item_id)
    path = "/drives/%s/items/%s" % (drive_id, urllib.parse.quote(item_id, safe=""))
    status, metadata = graph("GET", path + "?$select=id,name,file,parentReference")
    if status == 404:
        raise SectionGone("This section is no longer in OneDrive — it was deleted or moved")
    parent = metadata.get("parentReference") if isinstance(metadata, dict) else None
    if (status != 200 or not isinstance(parent, dict)
            or str(metadata.get("id", "")).casefold() != item_id.casefold()
            or str(parent.get("driveId", "")).casefold() != drive_id.casefold()
            or parent.get("driveType") != "personal"
            or "file" not in metadata or not str(metadata.get("name", "")).lower().endswith(".one")):
        raise WebError("The OneNote section could not be verified as a writable OneDrive file")
    return path


def group_item(group, graph=msgraph.graph):
    """The section group's folder, as a Graph item path, once Graph confirms
    it is that folder: named after the group, in the group's holder — the
    notebook's package, or its parent group's folder. A group's ID maps to
    its folder as a section's does to its file (PERSONAL_ID); the name and
    the holder are checked besides, this mapping having been seen live less."""
    item_id = personal_item(group["id"])
    holder_id = personal_item(group.get("parentGroupId") or group.get("notebookId"))
    drive_id = drive_of(item_id)
    path = "/drives/%s/items/%s" % (drive_id, urllib.parse.quote(item_id, safe=""))
    status, metadata = graph("GET", path + "?$select=id,name,folder,parentReference")
    if status == 404:
        raise SectionGone("This section group is no longer in OneDrive — it was deleted or moved")
    parent = metadata.get("parentReference") if isinstance(metadata, dict) else None
    if (status != 200 or not isinstance(parent, dict)
            or str(metadata.get("id", "")).casefold() != item_id.casefold()
            or str(parent.get("driveId", "")).casefold() != drive_id.casefold()
            or parent.get("driveType") != "personal"
            or str(parent.get("id", "")).casefold() != holder_id.casefold()
            or "folder" not in metadata):
        raise WebError("The OneNote section group could not be verified as a writable OneDrive folder")
    # A folder in the right holder under another name is as likely the
    # group renamed in OneNote since the listing was read as a folder that
    # is not the group's: the listing says which once it is read again.
    if str(metadata.get("name", "")).casefold() != str(group.get("name", "")).casefold():
        raise WebError("This section group's folder no longer has the name Note Note last read from OneNote"
                       " — it may have been renamed; refresh the list and try again")
    return path


def preview_url(url):
    try:
        parsed = urllib.parse.urlsplit(url)
        valid = (parsed.scheme == "https" and parsed.hostname == "my.microsoftpersonalcontent.com"
                 and not parsed.username and not parsed.password and parsed.port in (None, 443)
                 and re.fullmatch(
                     r"/personal/[0-9a-fA-F]{16}/_layouts/15/embed\.aspx", parsed.path))
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise WebError("Microsoft returned an unsupported notebook preview URL")
    return urllib.parse.urlunsplit(parsed._replace(fragment=""))


def frame_info(raw, item_id):
    text = raw.decode("utf-8", errors="replace")
    match = re.search(r"\bvar\s+g_fileInfo\s*=\s*", text)
    if not match:
        raise WebError("Microsoft's notebook preview no longer provides revision authorization")
    try:
        info, _ = json.JSONDecoder().raw_decode(text, match.end())
        source = info["wopiSrc"]
        token = info["wopiTokenAppAndUser"]
        ttl = int(info["wopiTokenAppAndUserTtl"])
        parsed = urllib.parse.urlsplit(source)
        expected = "/personal/%s/_vti_bin/wopi.ashx/files/%s" % (drive_of(item_id), item_id)
        valid = (parsed.scheme == "https" and parsed.hostname == "my.microsoftpersonalcontent.com"
                 and not parsed.username and not parsed.password and parsed.port in (None, 443)
                 and not parsed.query and not parsed.fragment
                 and urllib.parse.unquote(parsed.path).casefold() == expected.casefold()
                 and isinstance(token, str) and 0 < len(token) <= 65536
                 and ttl > time.time() * 1000)
    except (KeyError, TypeError, ValueError):
        valid = False
    if not valid:
        raise WebError("Microsoft returned mismatched or expired revision authorization")
    return {"WOPIsrc": source, "access_token": token, "access_token_ttl": ttl}


def common_operation():
    return {"OperationId": 1, "DependentOn": 0, "LocalCobaltSessionId": None,
            "LocalCobaltMachineId": None, "LocalCobaltClusterId": None,
            "LocalCobaltSessionHasBackup": False, "WaciiEnabledRequests": 0,
            "SettingsRoutedToServer": 0, "LineageId": None, "EncryptionSessionString": None,
            "ShouldPinRevisionForAugLoop": False}


class Transport:
    def __init__(self):
        self.opener = urllib.request.build_opener(provider_io.NoRedirect)
        self.deadline = time.monotonic() + MAX_SECONDS

    def request(self, method, url, body=None, headers=None, mutation=False):
        request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)

        def once():
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise WebError("OneNote's revision service timed out; refresh the section to check it")
            try:
                try:
                    response = self.opener.open(request, timeout=min(30, remaining))
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    raw = provider_io.read_bounded(response, MAX_BODY, self.deadline)
                    status, returned = response.status, response.headers
                if status == 429:
                    raise ratelimit.Retry(ratelimit.retry_after_of(returned) or ratelimit.SHORT_RETRY)
                return status, raw, returned
            except (OverflowError, OSError, http.client.HTTPException) as error:
                # Exceptions involving signed URLs or headers can contain
                # credentials. A mutation's outcome may also be uncertain:
                # a malformed or cut-off response (http.client) can follow
                # a revision the server already committed.
                message = ("Microsoft did not confirm the change; refresh the section before trying again"
                           if mutation else "Could not read the section from OneNote's revision service")
                raise WebError(message) from error

        # Only explicit 429 rejections replay. No timeout, 5xx or lost write
        # response can cause the same revision to be submitted again. Every
        # request counts against the service's own budget, and optional work
        # leaves notes their share of it (msgraph.background_requests).
        return ratelimit.attempt_loop(RATE_KEY, RATE_WINDOWS, once,
                                      attempts=2, reserve=msgraph.settings.background_reserve)


class Session(Transport):
    def __init__(self, auth):
        super().__init__()
        self.file_id = urllib.parse.urlencode(auth)
        self.headers = {"Content-Type": "application/json; charset=utf-8",
                        "X-AccessToken": auth["access_token"],
                        "X-AccessTokenTtl": str(auth["access_token_ttl"]),
                        "X-UserSessionId": str(uuid.uuid4()), "X-UserType": "WOPI",
                        "X-Requested-With": "XMLHttpRequest", "X-xhr": "1"}

    @classmethod
    def for_section(cls, section, graph=msgraph.graph):
        item_id = personal_item(section["id"])
        path = section_item(section, graph)
        status, preview = graph("POST", path + "/preview", data={}, retry_policy=msgraph.RetryPolicy.REPLAY)
        if status != 200 or not isinstance(preview, dict):
            raise WebError("Microsoft could not authorize changes to this section (HTTP %s)" % status)
        url = preview_url(preview.get("getUrl"))
        # A signed preview URL is already authorized. Sending a Graph token
        # or following a redirect would cross the credential boundary.
        status, raw, _ = Transport().request("GET", url)
        if status != 200:
            raise WebError("Microsoft could not open the notebook preview (HTTP %s)" % status)
        return cls(frame_info(raw, item_id))

    def operation(self, kind, operation):
        body = json.dumps({"Mode": 1, "srs": [[kind, operation]]}).encode()
        for attempt in range(4):
            status, raw, returned = self.request("POST", ENDPOINT, body, self.headers, mutation=kind == 3)
            if status == 412 and returned.get("X-NewKey"):
                self.headers["X-Key"] = returned["X-NewKey"]
                if returned.get("X-OfficeVersion"):
                    self.headers["X-OfficeVersion"] = returned["X-OfficeVersion"]
                continue
            if (kind != 3 and status == 503 and "X-OfficeVersion" not in self.headers
                    and returned.get("X-OfficeVersion")):
                self.headers["X-OfficeVersion"] = returned["X-OfficeVersion"]
                continue
            if status != 200:
                raise WebError("Microsoft did not confirm the change (HTTP %s); refresh the section" % status)
            try:
                response = json.loads(raw)["Responses"]
                if len(response) != 1 or response[0][0] != kind:
                    raise ValueError("unexpected operation response")
                value = response[0][1]
                code = value["StatusCode"]
                if type(code) is not int:
                    raise ValueError("invalid operation status")
            except (KeyError, TypeError, ValueError, IndexError) as error:
                raise WebError("Microsoft returned an invalid revision response; refresh the section") from error
            if code in (2, 4, 5) or value.get("IsConflict"):
                raise WebError("The section changed in OneNote — refresh it and try again")
            if code == 7:
                raise WebError("Microsoft denied the change; sign in to OneNote again and check notebook access")
            if code != 0:
                raise WebError("OneNote's revision service rejected the change (code %s)" % code)
            return value
        raise WebError("Microsoft's revision authorization challenge did not settle")

    def read_section(self):
        return self.read(UNKNOWN_ROOT)

    def read(self, cell):
        """A cell's revisions: the section root, or one page's content."""
        operation = dict(common_operation(), FileId=self.file_id,
                         RevisionRequest={"CellId": cell, "ContextId": NIL, "ClientKnowledge": None},
                         IsFolderCell=False, IsUserAlone=False, IsBackendAlone=False, IsHidden=False,
                         IsAsleep=False, ExpectedLatestRevisionId=NIL)
        return self.operation(2, operation)

    def write_section(self, state, root):
        """One revision of the section root, conditional on `state`."""
        return self.write(state["RootCellId"], state, [root])

    def write(self, cell, state, objects):
        """One revision of `cell`, conditional on the revision `state` read."""
        identifier = str(uuid.uuid4())
        revision = {"Id": identifier + "|1", "RelativePath": None, "CellId": cell,
                    "ContextId": NIL, "ExpectedLatestId": state["LatestRevisionId"],
                    "BaseId": state["LatestRevisionId"], "RootObjectDescriptors": None,
                    "IsFolderCell": False, "FileId": self.file_id,
                    "ObjectGroups": [{"Id": identifier + "|2", "Objects": list(objects)}]}
        operation = dict(common_operation(), Revision=revision, ClientKnowledge=state["ClientKnowledge"],
                         BaseRevision=None, ExpectedLatestId=state["LatestRevisionId"],
                         ExpectedIncrementalActionId=NIL, IsVersionHistoryEnabled=True,
                         RtcMachineIdHint=None, ShouldSendUpdateNotificationOnSuccess=True,
                         ChangeStateList=None, MergePromptStatus=0)
        self.operation(3, operation)
        return revision["Id"]
