"""macOS native productivity integrations: Finder, Apple Notes, Reminders, Calendar, and Shortcuts.

All dynamic user inputs passed into osascript (JXA) are serialized as a JSON argv
payload (never interpolated into source code), eliminating AppleScript/JS injection
and locale-dependent date parsing bugs while keeping zero third-party dependencies.
"""

import calendar as _calendar
import datetime as _dt
import html as _html
import json
import os
import re
import shutil
import subprocess
import tempfile

from ..config import MAX_READ_CHARS
from ..i18n import t
from .browser import has_ascii_control_chars

_NOTES_TRASH_FOLDERS = frozenset({
    "recently deleted",
    "最近删除",
    "最近削除した項目",
})

_PRIORITY_MAP = {
    "none": 0, "无": 0, "なし": 0,
    "high": 1, "高": 1, "urgent": 1, "紧急": 1,
    "medium": 5, "mid": 5, "normal": 5, "中": 5,
    "low": 9, "低": 9,
}

_WEEKDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}

_JXA_DATE_HELPERS = r"""
function pad2(n) { return n < 10 ? "0" + n : "" + n; }
function fmtDate(d) {
  if (!d) return "";
  try {
    const dt = (d instanceof Date) ? d : new Date(d);
    if (isNaN(dt.getTime())) return "";
    return dt.getFullYear() + "-" + pad2(dt.getMonth() + 1) + "-" + pad2(dt.getDate())
      + " " + pad2(dt.getHours()) + ":" + pad2(dt.getMinutes());
  } catch (e) { return ""; }
}
function makeDate(parts) {
  if (!parts || parts.length < 3) return null;
  return new Date(parts[0], parts[1] - 1, parts[2], parts[3] || 0, parts[4] || 0, 0);
}
function safeStr(v) { return (v === null || v === undefined) ? "" : String(v); }
"""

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
        return JSON.stringify({ error: "无效正则表达式：" + e.message });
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
            snippet: locked ? "(已锁定备忘录)" : makeSnippet(bodyText, useRegex ? "" : query),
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
          it.snippet = "(已锁定备忘录)";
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
          error: "匹配到多条备忘录，请指定更准确的标题或 note_id",
          candidates: partials.slice(0, 10).map((p) => ({ id: p.id, title: p.title, folder: p.folder })),
        });
      }
      return JSON.stringify({ error: "找不到匹配的备忘录：" + (targetTitle || targetId) });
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
        return JSON.stringify({ error: "找不到备忘录文件夹：" + folderReq, available_folders: avail });
      }
    } else {
      try { targetFolder = app.defaultAccount().defaultFolder(); } catch (e) {}
      if (!targetFolder && folders.length > 0) targetFolder = folders[0];
    }
    if (!targetFolder) {
      return JSON.stringify({ error: "未找到可用的备忘录文件夹" });
    }
    const note = app.Note({ body: args.html_body });
    targetFolder.notes.push(note);
    let createdId = "";
    try { createdId = safeStr(note.id()); } catch (e) {}
    let folderName = "";
    try { folderName = safeStr(targetFolder.name()); } catch (e) {}
    return JSON.stringify({ ok: true, id: createdId, title: args.title, folder: folderName });
  }

  return JSON.stringify({ error: "不支持的备忘录操作：" + action });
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
        return JSON.stringify({ error: "找不到提醒事项列表：" + listReq, available_lists: avail });
      }
    } else {
      try { targetList = app.defaultList(); } catch (e) {}
      if (!targetList && lists.length > 0) targetList = lists[0];
    }
    if (!targetList) {
      return JSON.stringify({ error: "未找到可用的提醒事项列表" });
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
    return JSON.stringify({ error: "未找到指定提醒事项：" + targetId });
  }

  return JSON.stringify({ error: "不支持的提醒事项操作：" + action });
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
          if (!canWrite) return JSON.stringify({ error: "日历「" + cname + "」为只读，无法新建日程", writable_calendars: writableNames });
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
        error: calReq ? ("找不到可写日历：" + calReq) : "未找到可写日历",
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

  return JSON.stringify({ error: "不支持的日历操作：" + action });
}
"""


def _parse_time_fragment(rest):
    """Parse an EN/ZH/JA time fragment such as '15:30', '3pm', 'at 9:30 am', '下午3点半', '午後3時', '15時30分'."""
    s = (rest or "").strip()
    if not s:
        return None
    pm_hint = bool(re.search(r"下午|晚上|傍晚|午後|夜|\bpm\b|(?<=\d)pm\b", s, re.I))
    am_hint = bool(re.search(r"上午|早上|清晨|午前|朝|\bam\b|(?<=\d)am\b", s, re.I))

    # 1) HH:MM(:SS) or CJK H点/時(半|MM分?)
    tm = re.search(
        r"(\d{1,2})\s*(?:[:：](\d{2})(?:[:：]\d{2})?|[点點時]\s*(半|(\d{1,2})分?)?)",
        s,
    )
    if tm:
        hh = int(tm.group(1))
        if tm.group(2) is not None:
            mm = int(tm.group(2))
        elif tm.group(3) == "半":
            mm = 30
        elif tm.group(4) is not None:
            mm = int(tm.group(4))
        else:
            mm = 0
    else:
        # 2) English bare am/pm like '3pm', 'at 9 am', '12pm'
        am_pm = re.search(r"\b(\d{1,2})\s*(am|pm)\b", s, re.I)
        if not am_pm:
            return None
        hh = int(am_pm.group(1))
        mm = 0
        if am_pm.group(2).lower() == "pm":
            pm_hint = True
        else:
            am_hint = True

    if pm_hint and 1 <= hh <= 11:
        hh += 12
    elif am_hint and hh == 12:
        hh = 0
    return hh, mm


def _parse_datetime_spec(raw, now=None, default_hour=9, default_minute=0):
    """Parse flexible ISO or EN/ZH/JA relative datetime strings into local datetime + metadata.

    Supported examples:
      - '2026-12-08', '2026-12-08 15:30', '2026-12-08T15:30:00', '2026年12月8日 15時30分'
      - 'today 9am', 'tomorrow at 3pm', 'tomorrow 14:00', '明天下午3点半', '明日の午後3時半', '+3d'
      - '15:30' (today at 15:30)
    Returns dict {dt, has_time, parts: [y, m, d, H, M]} or raises ValueError.
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("日期时间不能为空")
    now = now or _dt.datetime.now()
    base_date = now.date()

    # 1) Full ISO / slash / CJK date with optional flexible time tail
    m = re.match(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?(?:[T\s]+(.*))?$", text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        tail = (m.group(4) or "").strip()
        if not tail:
            dt = _dt.datetime(y, mo, d, default_hour, default_minute, 0)
            return {"dt": dt, "has_time": False, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}
        parsed_t = _parse_time_fragment(tail)
        if parsed_t is not None:
            hh, mm = parsed_t
            dt = _dt.datetime(y, mo, d, hh, mm, 0)
            return {"dt": dt, "has_time": True, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}

    # 2) Bare time today: '15:30', '9:00', '3pm'
    if re.match(r"^(?:\d{1,2}[:：]\d{2}|\d{1,2}\s*(?:am|pm))$", text, re.I):
        parsed_t = _parse_time_fragment(text)
        if parsed_t is not None:
            hh, mm = parsed_t
            dt = _dt.datetime(base_date.year, base_date.month, base_date.day, hh, mm, 0)
            return {"dt": dt, "has_time": True, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}

    # 3) Relative date prefix + optional time expression (EN / ZH / JA)
    day_offset = None
    rest = text
    rel_patterns = [
        (r"^(?:day\s+after\s+tomorrow|后天|後天|明後日|あさって)\s*(?:at\s+|的|の)?", 2),
        (r"^(?:tomorrow|明天|明日|あした)\s*(?:at\s+|的|の)?", 1),
        (r"^(?:today|今天|今日|きょう)\s*(?:at\s+|的|の)?", 0),
        (r"^(?:yesterday|昨天|昨日|きのう)\s*(?:at\s+|的|の)?", -1),
        (r"^\+(\d+)\s*(?:d|days?|天|日)\s*(?:at\s+|的|の)?", None),
    ]
    for pat, off in rel_patterns:
        rm = re.match(pat, text, re.I)
        if rm:
            day_offset = int(rm.group(1)) if off is None else off
            rest = text[rm.end():].strip()
            break

    if day_offset is not None:
        target_date = base_date + _dt.timedelta(days=day_offset)
        if not rest:
            dt = _dt.datetime(target_date.year, target_date.month, target_date.day, default_hour, default_minute, 0)
            return {"dt": dt, "has_time": False, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}
        parsed_t = _parse_time_fragment(rest)
        if parsed_t is not None:
            hh, mm = parsed_t
            dt = _dt.datetime(target_date.year, target_date.month, target_date.day, hh, mm, 0)
            return {"dt": dt, "has_time": True, "parts": [dt.year, dt.month, dt.day, dt.hour, dt.minute]}

    raise ValueError(
        f"无法解析日期时间：{raw}（推荐格式如 '2026-12-08 15:00'、'tomorrow at 3pm'、'明天下午3点'、'明日の午後3時'）"
    )


def _format_notes_html(title, body):
    """Build clean, escaped HTML body for Apple Notes (first <h1> becomes the note title)."""
    safe_title = _html.escape((title or "").strip())
    body_lines = (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    parts = []
    if safe_title:
        parts.append(f"<h1>{safe_title}</h1>")
    for line in body_lines:
        if line.strip():
            parts.append(f"<div>{_html.escape(line)}</div>")
        elif parts:
            parts.append("<div><br></div>")
    return "".join(parts) or "<div></div>"


def _add_months(dt, months):
    total_m = (dt.month - 1) + months
    year = dt.year + total_m // 12
    month = total_m % 12 + 1
    last_day = _calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, last_day))


def _expand_rrule_occurrences(ev, range_start, range_end, max_instances=64):
    """Expand common RFC 5545 RRULEs (DAILY/WEEKLY/MONTHLY/YEARLY) within [range_start, range_end).

    Non-recurring events simply pass through when overlapping [range_start, range_end).
    """
    try:
        ev_start = _dt.datetime.strptime(ev["start"], "%Y-%m-%d %H:%M")
        ev_end = _dt.datetime.strptime(ev["end"], "%Y-%m-%d %H:%M") if ev.get("end") else ev_start
    except (ValueError, KeyError, TypeError):
        return []
    duration = max(ev_end - ev_start, _dt.timedelta(0))
    rrule = (ev.get("recurrence") or "").strip()

    if not rrule or "FREQ=" not in rrule.upper():
        if ev_start < range_end and ev_end > range_start:
            return [{
                "uid": ev.get("uid", ""),
                "title": ev.get("title", ""),
                "calendar": ev.get("calendar", ""),
                "start": ev_start.strftime("%Y-%m-%d %H:%M"),
                "end": ev_end.strftime("%Y-%m-%d %H:%M"),
                "all_day": bool(ev.get("all_day")),
                "location": ev.get("location", ""),
                "notes": ev.get("notes", ""),
                "recurring": False,
            }]
        return []

    rule_parts = {}
    for seg in rrule.split(";"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            rule_parts[k.strip().upper()] = v.strip().upper()

    freq = rule_parts.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return []
    try:
        interval = max(1, int(rule_parts.get("INTERVAL", "1")))
    except ValueError:
        interval = 1
    count_limit = None
    if "COUNT" in rule_parts:
        try:
            count_limit = max(1, int(rule_parts["COUNT"]))
        except ValueError:
            count_limit = None
    until_dt = None
    if "UNTIL" in rule_parts:
        u = rule_parts["UNTIL"].rstrip("Z")
        for fmt in ("%Y%m%dT%H%M%S", "%Y%m%d"):
            try:
                until_dt = _dt.datetime.strptime(u, fmt)
                if fmt == "%Y%m%d":
                    until_dt = until_dt.replace(hour=23, minute=59, second=59)
                break
            except ValueError:
                continue

    excluded = set()
    for ex in (ev.get("excluded_dates") or ()):
        if isinstance(ex, str) and len(ex) >= 10:
            excluded.add(ex[:10])

    byday_nums = []
    if "BYDAY" in rule_parts:
        for tok in rule_parts["BYDAY"].split(","):
            code = tok[-2:]
            if code in _WEEKDAY_MAP:
                byday_nums.append(_WEEKDAY_MAP[code])
        byday_nums = sorted(set(byday_nums))

    effective_end = min(range_end, until_dt + _dt.timedelta(seconds=1)) if until_dt else range_end
    if ev_start >= effective_end:
        return []

    out = []
    produced_total = 0

    def _emit(occ_start):
        nonlocal produced_total
        if until_dt and occ_start > until_dt:
            return False
        produced_total += 1
        if count_limit is not None and produced_total > count_limit:
            return False
        occ_end = occ_start + duration
        if occ_start < range_end and occ_end > range_start:
            if occ_start.strftime("%Y-%m-%d") not in excluded:
                out.append({
                    "uid": ev.get("uid", ""),
                    "title": ev.get("title", ""),
                    "calendar": ev.get("calendar", ""),
                    "start": occ_start.strftime("%Y-%m-%d %H:%M"),
                    "end": occ_end.strftime("%Y-%m-%d %H:%M"),
                    "all_day": bool(ev.get("all_day")),
                    "location": ev.get("location", ""),
                    "notes": ev.get("notes", ""),
                    "recurring": True,
                })
        return occ_start < effective_end and len(out) < max_instances

    if freq == "WEEKLY" and byday_nums:
        week_monday = ev_start - _dt.timedelta(days=ev_start.weekday())
        step = 0
        # Fast-forward when no COUNT constraint
        if count_limit is None and range_start > ev_start:
            gap_weeks = (range_start - week_monday).days // 7
            step = max(0, (gap_weeks // interval - 1) * interval)
        for _ in range(5000):
            cur_monday = week_monday + _dt.timedelta(weeks=step)
            if cur_monday >= effective_end:
                break
            stop = False
            for wd in byday_nums:
                occ = cur_monday + _dt.timedelta(days=wd)
                if occ < ev_start:
                    continue
                if not _emit(occ):
                    stop = True
                    break
            if stop:
                break
            step += interval
    else:
        cur = ev_start
        if count_limit is None and range_start > ev_start:
            if freq == "DAILY":
                gap_days = (range_start - ev_start).days
                jumps = max(0, gap_days // interval - 1)
                cur = ev_start + _dt.timedelta(days=jumps * interval)
            elif freq == "WEEKLY":
                gap_weeks = (range_start - ev_start).days // 7
                jumps = max(0, gap_weeks // interval - 1)
                cur = ev_start + _dt.timedelta(weeks=jumps * interval)
        for _ in range(5000):
            if not _emit(cur):
                break
            if freq == "DAILY":
                cur = cur + _dt.timedelta(days=interval)
            elif freq == "WEEKLY":
                cur = cur + _dt.timedelta(weeks=interval)
            elif freq == "MONTHLY":
                cur = _add_months(cur, interval)
            elif freq == "YEARLY":
                cur = _add_months(cur, 12 * interval)

    return out


class AppleProductivityMixin:
    def _run_jxa(self, app_name, script, payload=None, timeout=15):
        """Execute a static JXA script with JSON-encoded argv[0] (zero code interpolation)."""
        lang = getattr(self, "active_lang", "en")
        cmd = ["osascript", "-l", "JavaScript", "-e", script]
        if payload is not None:
            cmd.extend(["--", json.dumps(payload, ensure_ascii=False)])
        try:
            proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return None, f"连接 {app_name} 超时（请检查系统是否弹出自动化授权提示）"
        except Exception as exc:
            return None, f"调用 {app_name} 失败：{exc}"
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            if "-1743" in err or "not authorized" in err.lower() or "未经授权" in err or "許可されていません" in err:
                return None, t("err_tcc_automation", lang, app=app_name)
            return None, f"{app_name} 执行失败：{err[:240]}"
        raw = (proc.stdout or "").strip()
        if not raw:
            return {}, ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None, f"{app_name} 返回了非预期数据：{raw[:200]}"
        if isinstance(data, dict) and data.get("error"):
            return data, ""
        return data, ""

    # ---- 1) Finder Integration ----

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
                "display_path": self._display(real),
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
            "current_folder": self._display(cur_folder) if cur_folder else "",
            "current_folder_path": cur_folder,
        }

    def _tool_reveal_in_finder(self, args):
        raw_path = (args.get("path") or "").strip()
        if not raw_path:
            return {"error": "path 不能为空"}
        real = self._resolve(raw_path, must_exist=True)
        try:
            proc = subprocess.run(["open", "-R", real], timeout=10, capture_output=True, text=True)
        except Exception as exc:
            return {"error": f"在访达中定位失败：{exc}"}
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:200]
            return {"error": f"在访达中定位失败：{err or real}"}
        disp = self._display(real)
        result = {"ok": True, "path": real, "display_path": disp, "action": f"已在访达中定位：{disp}"}
        self._audit("reveal_in_finder", args, result, True)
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
                return {"error": "请提供要读取的备忘录 title 或 note_id"}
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
                return {"error": "新建备忘录时 title 和 body 不能同时为空"}
            if not title:
                title = body.strip().splitlines()[0][:60]
            lang = getattr(self, "active_lang", "en")
            preview = body.strip().replace("\n", " ")[:120]
            folder_part = f" ({folder})" if folder else ""
            steps = [t("ask_note_create", lang, title=title, folder_part=folder_part)]
            if preview:
                steps.append(t("ask_note_preview", lang, preview=preview))
            if not self._ask(steps):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("apple_notes", args, res, False)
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
                data["action"] = f"已新建备忘录「{data.get('title') or title}」（{data.get('folder') or '默认文件夹'}）"
                self._audit("apple_notes", args, data, True)
            return data

        return {"error": f"不支持的备忘录操作：{action}（可选 list / search / read / create）"}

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
                "query": (args.get("query") or "").strip(),
                "include_completed": bool(args.get("include_completed")),
                "due_before_parts": due_before_parts,
                "limit": int(args.get("limit") or 30),
            }
            data, err = self._run_jxa("Reminders", _JXA_REMINDERS, payload=payload, timeout=20)
            return {"error": err} if err else data

        if action == "create":
            title = (args.get("title") or "").strip()
            if not title:
                return {"error": "提醒事项 title 不能为空"}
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

            lang = getattr(self, "active_lang", "en")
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
            if not self._ask(steps):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("apple_reminders", args, res, False)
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
                data["action"] = f"已新建提醒事项「{title}」（{data.get('list') or '默认列表'}）"
                self._audit("apple_reminders", args, data, True)
            return data

        if action == "complete":
            rem_id = (args.get("reminder_id") or "").strip()
            title = (args.get("title") or args.get("query") or "").strip()
            list_name = (args.get("list_name") or "").strip()
            if not rem_id and not title:
                return {"error": "请提供要标记完成的提醒事项 title 或 reminder_id"}

            # 先查出精确目标，确保确认弹窗展示真实条目，且不误操作多条同名待办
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
                    return {"error": "匹配到多条同名提醒事项，请指定 list_name 或 reminder_id", "candidates": exact[:10]}
                elif len(cands) == 1:
                    picked = cands[0]
                elif len(cands) > 1:
                    return {"error": "匹配到多条未完成提醒事项，请提供更准确的标题或 reminder_id", "candidates": cands[:10]}

            if not picked:
                return {"error": f"找不到未完成的提醒事项：{title or rem_id}"}

            lang = getattr(self, "active_lang", "en")
            due_part = f" ({picked['due']})" if picked.get("due") else ""
            if not self._ask([t("ask_rem_complete", lang, list_name=picked.get("list", ""), title=picked.get("title", ""), due_part=due_part)]):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("apple_reminders", args, res, False)
                return res

            data, err = self._run_jxa(
                "Reminders", _JXA_REMINDERS,
                payload={"action": "complete_by_id", "reminder_id": picked["id"]},
                timeout=15,
            )
            if err:
                return {"error": err}
            if data.get("ok"):
                data["action"] = f"已完成提醒事项「{data.get('title') or picked.get('title')}」"
                self._audit("apple_reminders", args, data, True)
            return data

        return {"error": f"不支持的提醒事项操作：{action}（可选 lists / list / create / complete）"}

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

            query = (args.get("query") or "").strip().casefold()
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
                return {"error": "日程 title 不能为空"}
            if not start_raw:
                return {"error": "日程 start 开始时间不能为空"}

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
                return {"error": "日程结束时间必须晚于开始时间"}

            cal_name = (args.get("calendar") or "").strip()
            location = (args.get("location") or "").strip()
            notes = (args.get("notes") or "").strip()

            lang = getattr(self, "active_lang", "en")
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
            if not self._ask(steps):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("apple_calendar", args, res, False)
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
                data["action"] = f"已创建日程「{title}」（{data.get('calendar') or '默认日历'}，{span}）"
                self._audit("apple_calendar", args, data, True)
            return data

        return {"error": f"不支持的日历操作：{action}（可选 calendars / events / create）"}

    # ---- 5) Apple Shortcuts ----

    @staticmethod
    def _shortcuts_bin():
        return shutil.which("shortcuts") or ("/usr/bin/shortcuts" if os.path.exists("/usr/bin/shortcuts") else "")

    def _list_shortcuts_raw(self, folder=""):
        exe = self._shortcuts_bin()
        if not exe:
            return None, "当前系统不支持 Apple 快捷指令 CLI（需要 macOS 12+ 自带的 /usr/bin/shortcuts）"
        cmd = [exe, "list"]
        if folder:
            if has_ascii_control_chars(folder):
                return None, "文件夹名称包含非法控制字符"
            cmd.extend(["--folder-name", folder])
        try:
            proc = subprocess.run(cmd, timeout=15, capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return None, "获取快捷指令列表超时"
        except Exception as exc:
            return None, f"调用 shortcuts 失败：{exc}"
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:200]
            return None, f"读取快捷指令列表失败：{err}"
        names = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        return names, ""

    def _tool_apple_shortcuts(self, args):
        action = (args.get("action") or "list").strip().lower()
        exe = self._shortcuts_bin()
        if not exe:
            return {"error": "当前系统不支持 Apple 快捷指令 CLI（需要 macOS 12+ 自带的 /usr/bin/shortcuts）"}

        if action == "folders":
            try:
                proc = subprocess.run([exe, "list", "--folders"], timeout=15, capture_output=True, text=True)
            except Exception as exc:
                return {"error": f"读取快捷指令文件夹失败：{exc}"}
            if proc.returncode != 0:
                return {"error": f"读取快捷指令文件夹失败：{(proc.stderr or proc.stdout or '').strip()[:200]}"}
            folders = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            return {"ok": True, "count": len(folders), "folders": folders}

        if action == "list":
            folder = (args.get("folder") or "").strip()
            names, err = self._list_shortcuts_raw(folder=folder)
            if err:
                return {"error": err}
            query = (args.get("query") or "").strip().casefold()
            if query:
                names = [n for n in names if query in n.casefold()]
            return {"ok": True, "count": len(names), "shortcuts": names}

        if action == "run":
            raw_name = (args.get("name") or "").strip()
            if not raw_name:
                return {"error": "请提供要运行的快捷指令名称 name"}
            if has_ascii_control_chars(raw_name):
                return {"error": "快捷指令名称包含非法控制字符，已拒绝执行"}

            # 校验快捷指令是否存在（支持大小写不敏感精确匹配，避免运行不存在的名称）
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
                out = {"error": f"找不到名为「{raw_name}」的快捷指令"}
                if cands:
                    out["candidates"] = cands
                return out

            input_text = args.get("input_text")
            if input_text is not None and not isinstance(input_text, str):
                input_text = str(input_text)
            raw_files = args.get("input_files") or []
            if isinstance(raw_files, str):
                raw_files = [raw_files]
            resolved_files = [self._resolve(p, must_exist=True) for p in raw_files if (p or "").strip()]

            lang = getattr(self, "active_lang", "en")
            steps = [t("ask_sc_run", lang, name=exact)]
            if input_text:
                steps.append(t("ask_sc_input_text", lang, text=input_text[:120]))
            if resolved_files:
                steps.append(t("ask_sc_input_files", lang, n=len(resolved_files), files=", ".join(self._display(f) for f in resolved_files[:5])))
            if not self._ask(steps):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("apple_shortcuts", args, res, False)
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
                os.unlink(tmp_out)  # shortcuts run 会按需创建输出文件
                cmd.extend(["-o", tmp_out, "--output-type", "public.plain-text"])

                proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
                if proc.returncode != 0:
                    err_msg = (proc.stderr or proc.stdout or "").strip()[:240]
                    res = {"error": f"运行快捷指令「{exact}」失败：{err_msg}"}
                    self._audit("apple_shortcuts", args, res, True)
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
                    "action": f"已运行快捷指令「{exact}」",
                }
                self._audit("apple_shortcuts", args, res, True)
                return res
            except subprocess.TimeoutExpired:
                return {"error": f"运行快捷指令「{exact}」超时（超过 60 秒）"}
            finally:
                for tmp in (tmp_in, tmp_out):
                    if tmp and os.path.exists(tmp):
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass

        return {"error": f"不支持的快捷指令操作：{action}（可选 list / folders / run）"}
