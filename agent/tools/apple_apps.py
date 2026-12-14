"""macOS native productivity integrations: Finder, Apple Notes, Reminders, Calendar, and Shortcuts.

All dynamic user inputs passed into osascript (JXA) are serialized as a JSON argv
payload (never interpolated into source code), eliminating AppleScript/JS injection
and locale-dependent date parsing bugs while keeping zero third-party dependencies.
"""

import datetime as _dt
import os
import re
import shutil
import subprocess
import tempfile

from ..config import MAX_READ_CHARS
from ..i18n import t
from .apple_parsing import (  # noqa: F401 (re-exported for convenience)
    _expand_rrule_occurrences,
    _format_notes_html,
    _parse_datetime_spec,
)
from .osascript_util import (
    JXA_DATE_HELPERS as _JXA_DATE_HELPERS,
    has_ascii_control_chars,
    register_jxa_script,
    run_jxa,
)

_PRIORITY_MAP = {
    "none": 0, "无": 0, "なし": 0,
    "high": 1, "高": 1, "urgent": 1, "紧急": 1,
    "medium": 5, "mid": 5, "normal": 5, "中": 5,
    "low": 9, "低": 9,
}

# Small models often pass "today"/"今天" as a title filter when asked for today's reminders/events; ignore pure time/generic words.
_PURE_TIME_QUERY_RE = re.compile(
    r"^(?:今天|今日|明天|明日|后天|昨天|昨日|本周|这周|下周|本月|近期|最近(?:\d+天)?|"
    r"全部|所有|全部日程|所有日程|全部提醒|所有提醒|"
    r"きょう|あした|あさって|きのう|今週|来週|今月|すべて|全部|"
    r"today|tomorrow|yesterday|this\s+week|next\s+week|this\s+month|upcoming|recent|all)$",
    re.I,
)


def _sanitize_title_query(raw):
    q = (raw or "").strip()
    if not q or _PURE_TIME_QUERY_RE.match(q):
        return ""
    return q

_JXA_FINDER_SELECTION = r"""
ObjC.import("Foundation");
function urlToPath(u) {
  if (!u) return "";
  try {
    const ns = $.NSURL.URLWithString(u);
    return ns ? ObjC.unwrap(ns.path) : "";
  } catch (e) {
    return "";
  }
}
function run(argv) {
  const finder = Application("Finder");
  const paths = [];
  try {
    const sel = finder.selection();
    for (let i = 0; i < sel.length; i++) {
      try {
        const p = urlToPath(sel[i].url());
        if (p) paths.push(p);
      } catch (e) {}
    }
  } catch (e) {}
  let currentFolder = "";
  try {
    const wins = finder.finderWindows();
    if (wins.length > 0) {
      currentFolder = urlToPath(wins[0].target().url());
    }
  } catch (e) {}
  if (!currentFolder) {
    try {
      currentFolder = urlToPath(finder.insertionLocation().url());
    } catch (e) {}
  }
  return JSON.stringify({ ok: true, paths: paths, current_folder: currentFolder });
}
"""

_JXA_NOTES = _JXA_DATE_HELPERS + r"""
function isTrashFolder(name) {
  const low = safeStr(name).trim().toLowerCase();
  return low === "recently deleted" || low === "最近删除" || low === "最近削除した項目";
}

function makeSnippet(text, query) {
  const clean = safeStr(text).replace(/\r\n?/g, "\n").trim();
  if (!clean) return "";
  if (query) {
    const idx = clean.toLowerCase().indexOf(query.toLowerCase());
    if (idx >= 0) {
      const start = Math.max(0, idx - 60);
      const end = Math.min(clean.length, idx + query.length + 140);
      return (start > 0 ? "..." : "") + clean.slice(start, end).replace(/\n+/g, " ") + (end < clean.length ? "..." : "");
    }
  }
  const oneLine = clean.replace(/\n+/g, " ");
  return oneLine.length > 180 ? oneLine.slice(0, 180) + "..." : oneLine;
}

function run(argv) {
  const args = JSON.parse(argv[0]);
  const app = Application("Notes");
  const action = args.action;

  if (action === "list" || action === "search") {
    const folderFilter = safeStr(args.folder).trim().toLowerCase();
    const query = safeStr(args.query).trim();
    const qLow = query.toLowerCase();
    const useRegex = Boolean(args.regex && query);
    let rx = null;
    if (useRegex) {
      try { rx = new RegExp(query, "i"); } catch (e) {
        return JSON.stringify({ error: "Invalid regular expression: " + e.message });
      }
    }
    const limit = Math.max(1, Math.min(50, args.limit || 20));
    const folders = app.folders();
    const seen = new Set();
    const items = [];

    for (let fi = 0; fi < folders.length; fi++) {
      const f = folders[fi];
      let fname = "";
      try { fname = safeStr(f.name()); } catch (e) { continue; }
      if (!folderFilter && isTrashFolder(fname)) continue;
      if (folderFilter && fname.toLowerCase() !== folderFilter && fname.toLowerCase().indexOf(folderFilter) < 0) continue;

      let ids = [], names = [], mods = [], locks = [], texts = null;
      try {
        ids = f.notes.id();
        names = f.notes.name();
        mods = f.notes.modificationDate();
        locks = f.notes.passwordProtected();
        if (query) {
          texts = f.notes.plaintext();
        }
      } catch (e) {
        continue;
      }

      for (let i = 0; i < ids.length; i++) {
        const nid = safeStr(ids[i]);
        if (!nid || seen.has(nid)) continue;
        seen.add(nid);
        const title = safeStr(names[i]);
        const locked = Boolean(locks[i]);
        const modDate = mods[i];
        const modTs = (modDate instanceof Date && !isNaN(modDate.getTime())) ? modDate.getTime() : 0;

        if (query) {
          const bodyText = locked ? "" : safeStr(texts ? texts[i] : "");
          const matched = useRegex
            ? (rx.test(title) || rx.test(bodyText))
            : (title.toLowerCase().indexOf(qLow) >= 0 || bodyText.toLowerCase().indexOf(qLow) >= 0);
          if (!matched) continue;
          items.push({
            id: nid,
            title: title,
            folder: fname,
            modified: fmtDate(modDate),
            locked: locked,
            snippet: locked ? "(locked note)" : makeSnippet(bodyText, useRegex ? "" : query),
            _ts: modTs,
          });
        } else {
          items.push({
            id: nid,
            title: title,
            folder: fname,
            modified: fmtDate(modDate),
            locked: locked,
            snippet: "",
            _ts: modTs,
            _fi: fi,
            _idx: i,
          });
        }
      }
    }

    items.sort((a, b) => b._ts - a._ts);
    const total = items.length;
    const sliced = items.slice(0, limit);
    if (!query) {
      for (let k = 0; k < sliced.length; k++) {
        const it = sliced[k];
        if (!it.locked) {
          try {
            const noteRef = folders[it._fi].notes[it._idx];
            it.snippet = makeSnippet(noteRef.plaintext(), "");
          } catch (e) {}
        } else {
          it.snippet = "(locked note)";
        }
      }
    }
    const out = sliced.map((it) => ({
      id: it.id,
      title: it.title,
      folder: it.folder,
      modified: it.modified,
      locked: it.locked,
      snippet: it.snippet,
    }));
    return JSON.stringify({ ok: true, total: total, count: out.length, notes: out });
  }

  if (action === "read") {
    const targetId = safeStr(args.note_id).trim();
    const targetTitle = safeStr(args.title).trim();
    const tLow = targetTitle.toLowerCase();
    const folders = app.folders();
    let exact = null;
    const partials = [];

    for (let fi = 0; fi < folders.length; fi++) {
      const f = folders[fi];
      let fname = "";
      try { fname = safeStr(f.name()); } catch (e) { continue; }
      if (isTrashFolder(fname)) continue;
      let ids = [], names = [];
      try {
        ids = f.notes.id();
        names = f.notes.name();
      } catch (e) { continue; }

      for (let i = 0; i < ids.length; i++) {
        const nid = safeStr(ids[i]);
        const name = safeStr(names[i]);
        if (targetId && nid === targetId) {
          exact = { f: f, idx: i, folder: fname };
          break;
        }
        if (targetTitle) {
          const nLow = name.toLowerCase();
          if (nLow === tLow && !exact) {
            exact = { f: f, idx: i, folder: fname };
          } else if (nLow.indexOf(tLow) >= 0) {
            partials.push({ f: f, idx: i, folder: fname, id: nid, title: name });
          }
        }
      }
      if (exact && targetId) break;
    }

    const picked = exact || (partials.length === 1 ? partials[0] : null);
    if (!picked) {
      if (partials.length > 1) {
        return JSON.stringify({
          error: "Multiple notes matched; please specify a more exact title or note_id",
          candidates: partials.slice(0, 10).map((p) => ({ id: p.id, title: p.title, folder: p.folder })),
        });
      }
      return JSON.stringify({ error: "No matching note found: " + (targetTitle || targetId) });
    }

    const noteObj = picked.f.notes[picked.idx];
    const locked = Boolean(noteObj.passwordProtected());
    return JSON.stringify({
      ok: true,
      id: safeStr(noteObj.id()),
      title: safeStr(noteObj.name()),
      folder: picked.folder,
      created: fmtDate(noteObj.creationDate()),
      modified: fmtDate(noteObj.modificationDate()),
      locked: locked,
      content: locked ? "" : safeStr(noteObj.plaintext()),
    });
  }

  if (action === "create") {
    const folderReq = safeStr(args.folder).trim();
    let targetFolder = null;
    const folders = app.folders();
    if (folderReq) {
      const fLow = folderReq.toLowerCase();
      const avail = [];
      for (let i = 0; i < folders.length; i++) {
        let fn = "";
        try { fn = safeStr(folders[i].name()); } catch (e) { continue; }
        if (isTrashFolder(fn)) continue;
        avail.push(fn);
        if (fn.toLowerCase() === fLow) { targetFolder = folders[i]; break; }
      }
      if (!targetFolder) {
        for (let i = 0; i < folders.length; i++) {
          let fn = "";
          try { fn = safeStr(folders[i].name()); } catch (e) { continue; }
          if (!isTrashFolder(fn) && fn.toLowerCase().indexOf(fLow) >= 0) {
            targetFolder = folders[i];
            break;
          }
        }
      }
      if (!targetFolder) {
        return JSON.stringify({ error: "Notes folder not found: " + folderReq, available_folders: avail });
      }
    } else {
      try { targetFolder = app.defaultAccount().defaultFolder(); } catch (e) {}
      if (!targetFolder && folders.length > 0) targetFolder = folders[0];
    }
    if (!targetFolder) {
      return JSON.stringify({ error: "No usable Notes folder found" });
    }
    const note = app.Note({ body: args.html_body });
    targetFolder.notes.push(note);
    let createdId = "";
    try { createdId = safeStr(note.id()); } catch (e) {}
    let folderName = "";
    try { folderName = safeStr(targetFolder.name()); } catch (e) {}
    return JSON.stringify({ ok: true, id: createdId, title: args.title, folder: folderName });
  }

  return JSON.stringify({ error: "Unsupported Notes action: " + action });
}
"""

_JXA_REMINDERS = _JXA_DATE_HELPERS + r"""
function run(argv) {
  const args = JSON.parse(argv[0]);
  const app = Application("Reminders");
  const action = args.action;

  if (action === "lists") {
    const lists = app.lists();
    const out = [];
    for (let i = 0; i < lists.length; i++) {
      const lst = lists[i];
      let lname = "", lid = "", inc = 0;
      try { lname = safeStr(lst.name()); lid = safeStr(lst.id()); } catch (e) { continue; }
      try { inc = lst.reminders.whose({ completed: false }).length; } catch (e) {}
      out.push({ id: lid, name: lname, incomplete_count: inc });
    }
    return JSON.stringify({ ok: true, count: out.length, lists: out });
  }

  if (action === "list" || action === "find_incomplete") {
    const listFilter = safeStr(args.list_name).trim().toLowerCase();
    const query = safeStr(args.query).trim().toLowerCase();
    const includeCompleted = Boolean(args.include_completed) && action !== "find_incomplete";
    const dueBeforeDt = args.due_before_parts ? makeDate(args.due_before_parts) : null;
    const dueBeforeTs = dueBeforeDt ? dueBeforeDt.getTime() : null;
    const limit = Math.max(1, Math.min(100, args.limit || 30));
    const lists = app.lists();
    const items = [];

    for (let li = 0; li < lists.length; li++) {
      const lst = lists[li];
      let lname = "";
      try { lname = safeStr(lst.name()); } catch (e) { continue; }
      if (listFilter && lname.toLowerCase() !== listFilter && lname.toLowerCase().indexOf(listFilter) < 0) continue;

      let rems = null;
      try {
        rems = includeCompleted ? lst.reminders : lst.reminders.whose({ completed: false });
      } catch (e) { continue; }

      let ids = [], names = [], bodies = [], dues = [], alldays = [], comps = [], prios = [], flags = [];
      try {
        ids = rems.id();
        names = rems.name();
        bodies = rems.body();
        dues = rems.dueDate();
        try { alldays = rems.alldayDueDate(); } catch (e) { alldays = []; }
        comps = rems.completed();
        prios = rems.priority();
        flags = rems.flagged();
      } catch (e) { continue; }

      for (let i = 0; i < ids.length; i++) {
        const title = safeStr(names[i]);
        const body = safeStr(bodies[i]);
        const rawDue = dues[i] || alldays[i] || null;
        const isAllDay = Boolean(!dues[i] && alldays[i]);
        const dueTs = (rawDue instanceof Date && !isNaN(rawDue.getTime())) ? rawDue.getTime() : null;

        if (query && title.toLowerCase().indexOf(query) < 0 && body.toLowerCase().indexOf(query) < 0) continue;
        if (dueBeforeTs !== null && (dueTs === null || dueTs > dueBeforeTs)) continue;

        items.push({
          id: safeStr(ids[i]),
          title: title,
          list: lname,
          due: fmtDate(rawDue),
          all_day: isAllDay,
          completed: Boolean(comps[i]),
          priority: Number(prios[i] || 0),
          flagged: Boolean(flags[i]),
          notes: body.length > 300 ? body.slice(0, 300) + "..." : body,
          _dueTs: dueTs === null ? 9e15 : dueTs,
        });
      }
    }

    items.sort((a, b) => {
      if (a.completed !== b.completed) return a.completed ? 1 : -1;
      return a._dueTs - b._dueTs;
    });
    const total = items.length;
    const out = items.slice(0, limit).map((it) => ({
      id: it.id,
      title: it.title,
      list: it.list,
      due: it.due,
      all_day: it.all_day,
      completed: it.completed,
      priority: it.priority,
      flagged: it.flagged,
      notes: it.notes,
    }));
    return JSON.stringify({ ok: true, total: total, count: out.length, reminders: out });
  }

  if (action === "create") {
    const listReq = safeStr(args.list_name).trim();
    const lists = app.lists();
    let targetList = null;
    if (listReq) {
      const lLow = listReq.toLowerCase();
      const avail = [];
      for (let i = 0; i < lists.length; i++) {
        let ln = "";
        try { ln = safeStr(lists[i].name()); } catch (e) { continue; }
        avail.push(ln);
        if (ln.toLowerCase() === lLow) { targetList = lists[i]; break; }
      }
      if (!targetList) {
        for (let i = 0; i < lists.length; i++) {
          let ln = "";
          try { ln = safeStr(lists[i].name()); } catch (e) { continue; }
          if (ln.toLowerCase().indexOf(lLow) >= 0) { targetList = lists[i]; break; }
        }
      }
      if (!targetList) {
        return JSON.stringify({ error: "Reminders list not found: " + listReq, available_lists: avail });
      }
    } else {
      try { targetList = app.defaultList(); } catch (e) {}
      if (!targetList && lists.length > 0) targetList = lists[0];
    }
    if (!targetList) {
      return JSON.stringify({ error: "No usable Reminders list found" });
    }

    const props = { name: args.title };
    if (args.notes) props.body = args.notes;
    if (args.priority) props.priority = Number(args.priority);
    if (args.flagged) props.flagged = true;
    const dueDt = args.due_parts ? makeDate(args.due_parts) : null;
    if (dueDt) {
      if (args.has_time) {
        props.dueDate = dueDt;
        props.remindMeDate = dueDt;
      } else {
        props.alldayDueDate = dueDt;
      }
    }

    let rem = null;
    try {
      rem = app.Reminder(props);
      targetList.reminders.push(rem);
    } catch (e) {
      if (dueDt && !args.has_time && props.alldayDueDate) {
        delete props.alldayDueDate;
        props.dueDate = dueDt;
        rem = app.Reminder(props);
        targetList.reminders.push(rem);
      } else {
        throw e;
      }
    }
    let rid = "";
    try { rid = safeStr(rem.id()); } catch (e) {}
    return JSON.stringify({
      ok: true,
      id: rid,
      title: args.title,
      list: safeStr(targetList.name()),
      due: dueDt ? fmtDate(dueDt) : "",
    });
  }

  if (action === "complete_by_id") {
    const targetId = safeStr(args.reminder_id).trim();
    const lists = app.lists();
    for (let li = 0; li < lists.length; li++) {
      const lst = lists[li];
      let ids = [];
      try { ids = lst.reminders.id(); } catch (e) { continue; }
      for (let i = 0; i < ids.length; i++) {
        if (safeStr(ids[i]) === targetId) {
          const r = lst.reminders[i];
          const title = safeStr(r.name());
          r.completed = true;
          return JSON.stringify({ ok: true, id: targetId, title: title, list: safeStr(lst.name()) });
        }
      }
    }
    return JSON.stringify({ error: "Reminder not found: " + targetId });
  }

  return JSON.stringify({ error: "Unsupported Reminders action: " + action });
}
"""

_JXA_CALENDAR = _JXA_DATE_HELPERS + r"""
function run(argv) {
  const args = JSON.parse(argv[0]);
  const app = Application("Calendar");
  const action = args.action;

  if (action === "calendars") {
    const cals = app.calendars();
    const out = [];
    for (let i = 0; i < cals.length; i++) {
      try {
        out.push({
          name: safeStr(cals[i].name()),
          writable: Boolean(cals[i].writable()),
        });
      } catch (e) {}
    }
    return JSON.stringify({ ok: true, count: out.length, calendars: out });
  }

  if (action === "events") {
    const startDt = makeDate(args.start_parts);
    const endDt = makeDate(args.end_parts);
    const calFilter = safeStr(args.calendar).trim().toLowerCase();
    const cals = app.calendars();
    const events = [];
    const seen = new Set();

    function collectFrom(evSet, calName) {
      let uids = [], sums = [], starts = [], ends = [], alldays = [], locs = [], descs = [], recs = [], excls = [];
      try {
        uids = evSet.uid();
        sums = evSet.summary();
        starts = evSet.startDate();
        ends = evSet.endDate();
        alldays = evSet.alldayEvent();
        locs = evSet.location();
        descs = evSet.description();
        recs = evSet.recurrence();
        try { excls = evSet.excludedDates(); } catch (e) { excls = []; }
      } catch (e) { return; }

      for (let i = 0; i < uids.length; i++) {
        const uid = safeStr(uids[i]);
        const sStr = fmtDate(starts[i]);
        const key = calName + "::" + uid + "::" + sStr;
        if (seen.has(key)) continue;
        seen.add(key);
        const exRaw = excls[i] || [];
        const exList = [];
        if (Array.isArray(exRaw)) {
          for (let j = 0; j < exRaw.length; j++) {
            const fd = fmtDate(exRaw[j]);
            if (fd) exList.push(fd);
          }
        }
        events.push({
          uid: uid,
          title: safeStr(sums[i]),
          calendar: calName,
          start: sStr,
          end: fmtDate(ends[i]),
          all_day: Boolean(alldays[i]),
          location: safeStr(locs[i]),
          notes: safeStr(descs[i]).slice(0, 400),
          recurrence: safeStr(recs[i]),
          excluded_dates: exList,
        });
      }
    }

    for (let ci = 0; ci < cals.length; ci++) {
      const cal = cals[ci];
      let cname = "";
      try { cname = safeStr(cal.name()); } catch (e) { continue; }
      if (calFilter && cname.toLowerCase() !== calFilter && cname.toLowerCase().indexOf(calFilter) < 0) continue;

      try {
        const direct = cal.events.whose({
          _and: [
            { startDate: { _lessThan: endDt } },
            { endDate: { _greaterThan: startDt } },
          ],
        });
        collectFrom(direct, cname);
      } catch (e) {}

      try {
        const recurring = cal.events.whose({
          _and: [
            { startDate: { _lessThan: startDt } },
            { recurrence: { _contains: "FREQ=" } },
          ],
        });
        collectFrom(recurring, cname);
      } catch (e) {}
    }
    return JSON.stringify({ ok: true, events: events });
  }

  if (action === "create") {
    const calReq = safeStr(args.calendar).trim();
    const cals = app.calendars();
    let targetCal = null;
    const writableNames = [];

    for (let i = 0; i < cals.length; i++) {
      let cname = "", canWrite = false;
      try { cname = safeStr(cals[i].name()); canWrite = Boolean(cals[i].writable()); } catch (e) { continue; }
      if (canWrite) writableNames.push(cname);
      if (calReq) {
        if (cname.toLowerCase() === calReq.toLowerCase()) {
          if (!canWrite) return JSON.stringify({ error: "Calendar '" + cname + "' is read-only and cannot create events", writable_calendars: writableNames });
          targetCal = cals[i];
          break;
        }
      } else if (canWrite && !targetCal) {
        const low = cname.toLowerCase();
        if (
          low.indexOf("birthday") < 0 && low.indexOf("生日") < 0 && low.indexOf("誕生日") < 0
          && low.indexOf("holiday") < 0 && low.indexOf("祝日") < 0 && low.indexOf("节假日") < 0
          && low.indexOf("siri") < 0
        ) {
          targetCal = cals[i];
        }
      }
    }
    if (!targetCal && calReq) {
      for (let i = 0; i < cals.length; i++) {
        let cname = "", canWrite = false;
        try { cname = safeStr(cals[i].name()); canWrite = Boolean(cals[i].writable()); } catch (e) { continue; }
        if (canWrite && cname.toLowerCase().indexOf(calReq.toLowerCase()) >= 0) {
          targetCal = cals[i];
          break;
        }
      }
    }
    if (!targetCal && !calReq) {
      for (let i = 0; i < cals.length; i++) {
        try { if (cals[i].writable()) { targetCal = cals[i]; break; } } catch (e) {}
      }
    }
    if (!targetCal) {
      return JSON.stringify({
        error: calReq ? ("Writable calendar not found: " + calReq) : "No writable calendar found",
        writable_calendars: writableNames,
      });
    }

    const props = {
      summary: args.title,
      startDate: makeDate(args.start_parts),
      endDate: makeDate(args.end_parts),
      alldayEvent: Boolean(args.all_day),
    };
    if (args.location) props.location = args.location;
    if (args.notes) props.description = args.notes;

    const ev = app.Event(props);
    targetCal.events.push(ev);
    let uid = "";
    try { uid = safeStr(ev.uid()); } catch (e) {}
    return JSON.stringify({
      ok: true,
      uid: uid,
      title: args.title,
      calendar: safeStr(targetCal.name()),
      start: fmtDate(props.startDate),
      end: fmtDate(props.endDate),
      all_day: Boolean(args.all_day),
    });
  }

  return JSON.stringify({ error: "Unsupported Calendar action: " + action });
}
"""

register_jxa_script("finder_selection", _JXA_FINDER_SELECTION)
register_jxa_script("apple_notes", _JXA_NOTES)
register_jxa_script("apple_reminders", _JXA_REMINDERS)
register_jxa_script("apple_calendar", _JXA_CALENDAR)


class AppleProductivityMixin:
    def _run_jxa(self, app_name, script, payload=None, timeout=15):
        """Execute a static JXA script with JSON-encoded argv[0] via shared osascript_util."""
        return run_jxa(
            script,
            payload=payload,
            app_name=app_name,
            lang=self.context.session.active_lang,
            timeout=timeout,
        )

    # ---- 1) Unified Finder Tool (selection / reveal) ----

    def _tool_finder(self, args):
        action = (args.get("action") or ("reveal" if args.get("path") else "selection")).strip().lower()
        if action in ("selection", "selected", "list"):
            return self._tool_finder_selection(args)
        if action in ("reveal", "locate", "show"):
            return self._tool_reveal_in_finder(args)
        return {"error": f"Unsupported Finder action: {action} (valid: selection / reveal)"}

    def _tool_finder_selection(self, args):
        data, err = self._run_jxa("Finder", _JXA_FINDER_SELECTION, timeout=10)
        if err:
            return {"error": err}
        raw_paths = data.get("paths") or []
        selected = []
        paths = []
        for p in raw_paths:
            if not isinstance(p, str) or not p:
                continue
            real = os.path.realpath(p) if os.path.exists(p) else p
            is_dir = os.path.isdir(real)
            size = 0
            if not is_dir and os.path.exists(real):
                try:
                    size = os.path.getsize(real)
                except OSError:
                    size = 0
            ext = "" if is_dir else os.path.splitext(real)[1].lstrip(".").lower()
            paths.append(real)
            selected.append({
                "name": os.path.basename(real) or real,
                "path": real,
                "display_path": self.context.workspace._display(real),
                "is_dir": is_dir,
                "size": size,
                "ext": ext,
            })
        cur_folder = data.get("current_folder") or ""
        return {
            "ok": True,
            "count": len(selected),
            "selected": selected,
            "paths": paths,
            "current_folder": self.context.workspace._display(cur_folder) if cur_folder else "",
            "current_folder_path": cur_folder,
        }

    def _tool_reveal_in_finder(self, args):
        raw_path = (args.get("path") or "").strip()
        if not raw_path:
            return {"error": "path cannot be empty"}
        real = self.context.workspace._resolve(raw_path, must_exist=True)
        try:
            proc = subprocess.run(["open", "-R", real], timeout=10, capture_output=True, text=True)
        except Exception as exc:
            return {"error": f"Failed to reveal in Finder: {exc}"}
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:200]
            return {"error": f"Failed to reveal in Finder: {err or real}"}
        disp = self.context.workspace._display(real)
        result = {"ok": True, "path": real, "display_path": disp, "action": f"Revealed in Finder: {disp}"}
        self.context.workspace._audit("reveal_in_finder", args, result, True)
        return result

    # ---- 2) Apple Notes ----

    def _tool_apple_notes(self, args):
        action = (args.get("action") or "list").strip().lower()
        if action in ("list", "search"):
            payload = {
                "action": action,
                "query": (args.get("query") or "").strip(),
                "folder": (args.get("folder") or "").strip(),
                "regex": bool(args.get("regex")),
                "limit": int(args.get("limit") or 20),
            }
            data, err = self._run_jxa("Notes", _JXA_NOTES, payload=payload, timeout=20)
            return {"error": err} if err else data

        if action == "read":
            note_id = (args.get("note_id") or "").strip()
            title = (args.get("title") or args.get("query") or "").strip()
            if not note_id and not title:
                return {"error": "Please provide note title or note_id to read"}
            data, err = self._run_jxa(
                "Notes", _JXA_NOTES,
                payload={"action": "read", "note_id": note_id, "title": title},
                timeout=20,
            )
            if err:
                return {"error": err}
            if data.get("content") and len(data["content"]) > MAX_READ_CHARS:
                data["content"] = data["content"][:MAX_READ_CHARS]
                data["truncated"] = True
            return data

        if action == "create":
            title = (args.get("title") or "").strip()
            body = args.get("body") if isinstance(args.get("body"), str) else ""
            folder = (args.get("folder") or "").strip()
            if not title and not body.strip():
                return {"error": "Both title and body cannot be empty when creating a note"}
            if not title:
                title = body.strip().splitlines()[0][:60]
            lang = self.context.session.active_lang
            preview = body.strip().replace("\n", " ")[:120]
            folder_part = f" ({folder})" if folder else ""
            steps = [t("ask_note_create", lang, title=title, folder_part=folder_part)]
            if preview:
                steps.append(t("ask_note_preview", lang, preview=preview))
            if not self.context.workspace._ask(steps):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("apple_notes", args, res, False)
                return res
            html_body = _format_notes_html(title, body)
            data, err = self._run_jxa(
                "Notes", _JXA_NOTES,
                payload={"action": "create", "title": title, "html_body": html_body, "folder": folder},
                timeout=15,
            )
            if err:
                return {"error": err}
            if data.get("ok"):
                data["action"] = f"Created note '{data.get('title') or title}' ({data.get('folder') or 'default folder'})"
                self.context.workspace._audit("apple_notes", args, data, True)
            return data

        return {"error": f"Unsupported Notes action: {action} (valid: list / search / read / create)"}

    # ---- 3) Apple Reminders ----

    @staticmethod
    def _parse_priority(raw):
        if isinstance(raw, int):
            return raw if raw in (0, 1, 5, 9) else (1 if raw <= 3 else (5 if raw <= 6 else 9))
        key = str(raw or "").strip().lower()
        if key.isdigit():
            return AppleProductivityMixin._parse_priority(int(key))
        return _PRIORITY_MAP.get(key, 0)

    def _tool_apple_reminders(self, args):
        action = (args.get("action") or "list").strip().lower()
        if action == "lists":
            data, err = self._run_jxa("Reminders", _JXA_REMINDERS, payload={"action": "lists"}, timeout=15)
            return {"error": err} if err else data

        if action == "list":
            due_before_parts = None
            due_before = (args.get("due_before") or "").strip()
            if due_before:
                parsed = _parse_datetime_spec(due_before, default_hour=23, default_minute=59)
                due_before_parts = parsed["parts"]
            payload = {
                "action": "list",
                "list_name": (args.get("list_name") or "").strip(),
                "query": _sanitize_title_query(args.get("query")),
                "include_completed": bool(args.get("include_completed")),
                "due_before_parts": due_before_parts,
                "limit": int(args.get("limit") or 30),
            }
            data, err = self._run_jxa("Reminders", _JXA_REMINDERS, payload=payload, timeout=20)
            return {"error": err} if err else data

        if action == "create":
            title = (args.get("title") or "").strip()
            if not title:
                return {"error": "Reminder title cannot be empty"}
            list_name = (args.get("list_name") or "").strip()
            notes = (args.get("notes") or "").strip()
            due_raw = (args.get("due") or "").strip()
            due_parts = None
            has_time = False
            due_disp = ""
            if due_raw:
                parsed = _parse_datetime_spec(due_raw, default_hour=9, default_minute=0)
                due_parts = parsed["parts"]
                has_time = parsed["has_time"]
                due_disp = parsed["dt"].strftime("%Y-%m-%d %H:%M" if has_time else "%Y-%m-%d")
            priority = self._parse_priority(args.get("priority"))
            flagged = bool(args.get("flagged"))

            lang = self.context.session.active_lang
            extras = []
            if list_name:
                extras.append(list_name)
            if due_disp:
                extras.append(due_disp)
            if priority:
                extras.append(f"P{priority}")
            meta = f" ({', '.join(extras)})" if extras else ""
            steps = [t("ask_rem_create", lang, title=title, meta=meta)]
            if notes:
                steps.append(t("ask_rem_notes", lang, notes=notes[:120]))
            if not self.context.workspace._ask(steps):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("apple_reminders", args, res, False)
                return res

            data, err = self._run_jxa(
                "Reminders", _JXA_REMINDERS,
                payload={
                    "action": "create",
                    "title": title,
                    "list_name": list_name,
                    "notes": notes,
                    "due_parts": due_parts,
                    "has_time": has_time,
                    "priority": priority,
                    "flagged": flagged,
                },
                timeout=15,
            )
            if err:
                return {"error": err}
            if data.get("ok"):
                data["action"] = f"Created reminder '{title}' ({data.get('list') or 'default list'})"
                self.context.workspace._audit("apple_reminders", args, data, True)
            return data

        if action == "complete":
            rem_id = (args.get("reminder_id") or "").strip()
            title = (args.get("title") or args.get("query") or "").strip()
            list_name = (args.get("list_name") or "").strip()
            if not rem_id and not title:
                return {"error": "Please provide reminder title or reminder_id to complete"}

            # Look up exact target first so confirmation displays the real item and avoids ambiguous duplicates.
            lookup, err = self._run_jxa(
                "Reminders", _JXA_REMINDERS,
                payload={"action": "find_incomplete", "list_name": list_name, "query": "" if rem_id else title, "limit": 50},
                timeout=15,
            )
            if err:
                return {"error": err}
            cands = lookup.get("reminders") or []
            picked = None
            if rem_id:
                for c in cands:
                    if c.get("id") == rem_id:
                        picked = c
                        break
            else:
                exact = [c for c in cands if (c.get("title") or "").strip().casefold() == title.casefold()]
                if len(exact) == 1:
                    picked = exact[0]
                elif len(exact) > 1:
                    return {"error": "Multiple reminders matched the same title; specify list_name or reminder_id", "candidates": exact[:10]}
                elif len(cands) == 1:
                    picked = cands[0]
                elif len(cands) > 1:
                    return {"error": "Multiple incomplete reminders matched; provide a more exact title or reminder_id", "candidates": cands[:10]}

            if not picked:
                return {"error": f"Incomplete reminder not found: {title or rem_id}"}

            lang = self.context.session.active_lang
            due_part = f" ({picked['due']})" if picked.get("due") else ""
            if not self.context.workspace._ask([t("ask_rem_complete", lang, list_name=picked.get("list", ""), title=picked.get("title", ""), due_part=due_part)]):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("apple_reminders", args, res, False)
                return res

            data, err = self._run_jxa(
                "Reminders", _JXA_REMINDERS,
                payload={"action": "complete_by_id", "reminder_id": picked["id"]},
                timeout=15,
            )
            if err:
                return {"error": err}
            if data.get("ok"):
                data["action"] = f"Completed reminder '{data.get('title') or picked.get('title')}'"
                self.context.workspace._audit("apple_reminders", args, data, True)
            return data

        return {"error": f"Unsupported Reminders action: {action} (valid: lists / list / create / complete)"}

    # ---- 4) Apple Calendar ----

    def _tool_apple_calendar(self, args):
        action = (args.get("action") or "events").strip().lower()
        if action == "calendars":
            data, err = self._run_jxa("Calendar", _JXA_CALENDAR, payload={"action": "calendars"}, timeout=15)
            return {"error": err} if err else data

        if action == "events":
            now = _dt.datetime.now()
            start_raw = (args.get("start") or "").strip()
            end_raw = (args.get("end") or "").strip()
            days = int(args.get("days") or 2)
            days = max(1, min(90, days))

            if start_raw:
                s_parsed = _parse_datetime_spec(start_raw, now=now, default_hour=0, default_minute=0)
                range_start = s_parsed["dt"]
            else:
                range_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

            if end_raw:
                e_parsed = _parse_datetime_spec(end_raw, now=now, default_hour=23, default_minute=59)
                range_end = e_parsed["dt"] + (_dt.timedelta(minutes=1) if not e_parsed["has_time"] else _dt.timedelta(0))
            else:
                range_end = range_start + _dt.timedelta(days=days)
            if range_end <= range_start:
                range_end = range_start + _dt.timedelta(days=1)

            data, err = self._run_jxa(
                "Calendar", _JXA_CALENDAR,
                payload={
                    "action": "events",
                    "start_parts": [range_start.year, range_start.month, range_start.day, range_start.hour, range_start.minute],
                    "end_parts": [range_end.year, range_end.month, range_end.day, range_end.hour, range_end.minute],
                    "calendar": (args.get("calendar") or "").strip(),
                },
                timeout=20,
            )
            if err:
                return {"error": err}

            query = _sanitize_title_query(args.get("query")).casefold()
            expanded = []
            seen_inst = set()
            for raw_ev in (data.get("events") or []):
                for occ in _expand_rrule_occurrences(raw_ev, range_start, range_end):
                    if query:
                        hay = " ".join([occ.get("title", ""), occ.get("location", ""), occ.get("notes", "")]).casefold()
                        if query not in hay:
                            continue
                    key = (occ.get("calendar"), occ.get("uid"), occ.get("start"))
                    if key in seen_inst:
                        continue
                    seen_inst.add(key)
                    expanded.append(occ)
            expanded.sort(key=lambda e: (e.get("start", ""), e.get("title", "")))
            return {
                "ok": True,
                "range_start": range_start.strftime("%Y-%m-%d %H:%M"),
                "range_end": range_end.strftime("%Y-%m-%d %H:%M"),
                "count": len(expanded),
                "events": expanded[:100],
            }

        if action == "create":
            title = (args.get("title") or "").strip()
            start_raw = (args.get("start") or "").strip()
            if not title:
                return {"error": "Event title cannot be empty"}
            if not start_raw:
                return {"error": "Event start time cannot be empty"}

            now = _dt.datetime.now()
            s_parsed = _parse_datetime_spec(start_raw, now=now, default_hour=9, default_minute=0)
            start_dt = s_parsed["dt"]
            all_day = bool(args.get("all_day")) or (not s_parsed["has_time"] and not (args.get("end") or "").strip())
            end_raw = (args.get("end") or "").strip()
            if end_raw:
                e_parsed = _parse_datetime_spec(end_raw, now=now, default_hour=start_dt.hour + 1 if start_dt.hour < 23 else 23, default_minute=start_dt.minute)
                end_dt = e_parsed["dt"]
            elif all_day:
                start_dt = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
                end_dt = start_dt + _dt.timedelta(days=1)
            else:
                end_dt = start_dt + _dt.timedelta(hours=1)
            if end_dt <= start_dt:
                return {"error": "Event end time must be after start time"}

            cal_name = (args.get("calendar") or "").strip()
            location = (args.get("location") or "").strip()
            notes = (args.get("notes") or "").strip()

            lang = self.context.session.active_lang
            span = (
                f"{start_dt.strftime('%Y-%m-%d')} (all-day)"
                if all_day
                else f"{start_dt.strftime('%Y-%m-%d %H:%M')} ~ {end_dt.strftime('%Y-%m-%d %H:%M')}"
            )
            cal_part = f" | {cal_name}" if cal_name else ""
            steps = [t("ask_cal_create", lang, title=title, span=span, cal_part=cal_part)]
            if location:
                steps.append(t("ask_cal_location", lang, location=location))
            if notes:
                steps.append(t("ask_rem_notes", lang, notes=notes[:120]))
            if not self.context.workspace._ask(steps):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("apple_calendar", args, res, False)
                return res

            data, err = self._run_jxa(
                "Calendar", _JXA_CALENDAR,
                payload={
                    "action": "create",
                    "title": title,
                    "start_parts": [start_dt.year, start_dt.month, start_dt.day, start_dt.hour, start_dt.minute],
                    "end_parts": [end_dt.year, end_dt.month, end_dt.day, end_dt.hour, end_dt.minute],
                    "all_day": all_day,
                    "calendar": cal_name,
                    "location": location,
                    "notes": notes,
                },
                timeout=15,
            )
            if err:
                return {"error": err}
            if data.get("ok"):
                data["action"] = f"Created event '{title}' ({data.get('calendar') or 'default calendar'}, {span})"
                self.context.workspace._audit("apple_calendar", args, data, True)
            return data

        return {"error": f"Unsupported Calendar action: {action} (valid: calendars / events / create)"}

    # ---- 5) Apple Shortcuts ----

    @staticmethod
    def _shortcuts_bin():
        return shutil.which("shortcuts") or ("/usr/bin/shortcuts" if os.path.exists("/usr/bin/shortcuts") else "")

    def _list_shortcuts_raw(self, folder=""):
        exe = self._shortcuts_bin()
        if not exe:
            return None, "Apple Shortcuts CLI is unavailable on this system (requires /usr/bin/shortcuts on macOS 12+)"
        cmd = [exe, "list"]
        if folder:
            if has_ascii_control_chars(folder):
                return None, "Folder name contains invalid control characters"
            cmd.extend(["--folder-name", folder])
        try:
            proc = subprocess.run(cmd, timeout=15, capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return None, "Timed out listing Apple Shortcuts"
        except Exception as exc:
            return None, f"Failed to invoke shortcuts CLI: {exc}"
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:200]
            return None, f"Failed to list shortcuts: {err}"
        names = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        return names, ""

    def _tool_apple_shortcuts(self, args):
        action = (args.get("action") or "list").strip().lower()
        exe = self._shortcuts_bin()
        if not exe:
            return {"error": "Apple Shortcuts CLI is unavailable on this system (requires /usr/bin/shortcuts on macOS 12+)"}

        if action == "folders":
            try:
                proc = subprocess.run([exe, "list", "--folders"], timeout=15, capture_output=True, text=True)
            except Exception as exc:
                return {"error": f"Failed to list shortcut folders: {exc}"}
            if proc.returncode != 0:
                return {"error": f"Failed to list shortcut folders: {(proc.stderr or proc.stdout or '').strip()[:200]}"}
            folders = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            return {"ok": True, "count": len(folders), "folders": folders}

        if action == "list":
            folder = (args.get("folder") or "").strip()
            names, err = self._list_shortcuts_raw(folder=folder)
            if err:
                return {"error": err}
            query = _sanitize_title_query(args.get("query")).casefold()
            if query:
                names = [n for n in names if query in n.casefold()]
            return {"ok": True, "count": len(names), "shortcuts": names}

        if action == "run":
            raw_name = (args.get("name") or "").strip()
            if not raw_name:
                return {"error": "Please provide the shortcut name to run"}
            if has_ascii_control_chars(raw_name):
                return {"error": "Shortcut name contains invalid control characters; execution rejected"}

            # Verify the shortcut exists (case-insensitive exact match) before running
            all_names, err = self._list_shortcuts_raw()
            if err:
                return {"error": err}
            exact = None
            for n in all_names:
                if n.casefold() == raw_name.casefold():
                    exact = n
                    break
            if exact is None:
                cands = [n for n in all_names if raw_name.casefold() in n.casefold()][:10]
                out = {"error": f"Shortcut not found: '{raw_name}'"}
                if cands:
                    out["candidates"] = cands
                return out

            input_text = args.get("input_text")
            if input_text is not None and not isinstance(input_text, str):
                input_text = str(input_text)
            raw_files = args.get("input_files") or []
            if isinstance(raw_files, str):
                raw_files = [raw_files]
            resolved_files = [self.context.workspace._resolve(p, must_exist=True) for p in raw_files if (p or "").strip()]

            lang = self.context.session.active_lang
            steps = [t("ask_sc_run", lang, name=exact)]
            if input_text:
                steps.append(t("ask_sc_input_text", lang, text=input_text[:120]))
            if resolved_files:
                steps.append(t("ask_sc_input_files", lang, n=len(resolved_files), files=", ".join(self.context.workspace._display(f) for f in resolved_files[:5])))
            if not self.context.workspace._ask(steps):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("apple_shortcuts", args, res, False)
                return res

            tmp_in = None
            tmp_out = None
            try:
                cmd = [exe, "run", exact]
                if input_text:
                    fd, tmp_in = tempfile.mkstemp(prefix="mac-agent-sc-in-", suffix=".txt")
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(input_text)
                    cmd.extend(["-i", tmp_in])
                for rf in resolved_files:
                    cmd.extend(["-i", rf])
                fd_out, tmp_out = tempfile.mkstemp(prefix="mac-agent-sc-out-", suffix=".txt")
                os.close(fd_out)
                os.unlink(tmp_out)  # shortcuts run creates the output file on demand
                cmd.extend(["-o", tmp_out, "--output-type", "public.plain-text"])

                proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
                if proc.returncode != 0:
                    err_msg = (proc.stderr or proc.stdout or "").strip()[:240]
                    res = {"error": f"Failed to run shortcut '{exact}': {err_msg}"}
                    self.context.workspace._audit("apple_shortcuts", args, res, True)
                    return res

                output_text = ""
                if os.path.isfile(tmp_out):
                    try:
                        with open(tmp_out, "r", encoding="utf-8", errors="replace") as fh:
                            output_text = fh.read()
                    except OSError:
                        output_text = ""
                if not output_text and proc.stdout:
                    output_text = proc.stdout
                truncated = len(output_text) > MAX_READ_CHARS
                res = {
                    "ok": True,
                    "name": exact,
                    "output": output_text[:MAX_READ_CHARS].strip(),
                    "truncated": truncated,
                    "action": f"Ran shortcut '{exact}'",
                }
                self.context.workspace._audit("apple_shortcuts", args, res, True)
                return res
            except subprocess.TimeoutExpired:
                return {"error": f"Shortcut '{exact}' timed out (exceeded 60s)"}
            finally:
                for tmp in (tmp_in, tmp_out):
                    if tmp and os.path.exists(tmp):
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass

        return {"error": f"Unsupported Shortcuts action: {action} (valid: list / folders / run)"}
