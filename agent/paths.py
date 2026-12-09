"""Path resolution, write-scope sandbox boundary, loose filename matching, confirmation, and audit log."""

import datetime as _dt
import json
import os
import shutil
import sys
from typing import Any, Optional, Tuple

from .config import AUDIT_LOG, USER_FOLDER_NAMES
from .i18n import t
from .runtime import RuntimeConfig
from .session import SessionState


class Workspace:
    """Own path safety, confirmations, audit records, trash, and undo behavior."""

    def __init__(
        self,
        session: SessionState,
        config: RuntimeConfig,
        compatibility_owner: Optional[Any] = None,
    ) -> None:
        self.session = session
        self.config = config
        self._compatibility_owner = compatibility_owner

    def __getattr__(self, name: str) -> Any:
        if hasattr(self.config, name):
            return getattr(self.config, name)
        if hasattr(self.session, name):
            return getattr(self.session, name)
        raise AttributeError(name)

    def _compatibility_override(
        self, name: str, *args: Any, **kwargs: Any
    ) -> Tuple[bool, Any]:
        owner = self._compatibility_owner
        override = getattr(owner, "__dict__", {}).get(name) if owner is not None else None
        if override is not None:
            return True, override(*args, **kwargs)
        return False, None

    _LOOSE_EXT_PREF = [
        "", "txt", "md", "markdown", "log", "csv", "json",
        "pdf", "docx", "doc", "pptx", "ppt", "xlsx", "rtf", "html", "py", "sh", "xml",
    ]

    def _resolve(self, path, must_exist=False, write=False, exts=None):
        if not isinstance(path, str) or not path.strip():
            raise ValueError("Path cannot be empty")
        raw = os.path.expanduser(path.strip())
        parts = raw.split(os.sep, 1)
        if parts[0] in USER_FOLDER_NAMES:
            base = os.path.join(os.path.expanduser("~"), USER_FOLDER_NAMES[parts[0]])
            raw = base if len(parts) == 1 else os.path.join(base, parts[1])
        elif not os.path.isabs(raw):
            raw = os.path.join(self.root, raw)
        real = os.path.realpath(raw)
        if write and not self._allowed(real):
            raise ValueError(
                f"Path is outside allowed write scope (only working dir and ~ are writable; sudo/admin elevation is not supported — refuse directly without asking for 'yes'): {raw}"
            )
        if must_exist and not os.path.exists(real):
            real, cands = self._loose_match(raw, real, exts)
            if not os.path.exists(real):
                msg = f"Path does not exist: {raw}"
                if cands:
                    msg += f". Similar files: {', '.join(cands[:5])} (please specify the extension)"
                raise FileNotFoundError(msg)
        return real

    def _loose_match(self, raw, real, exts=None):
        """When a filename omits its extension, look for an exact-stem or prefix match in the same directory."""
        parent, name = os.path.split(real)
        if not name or "." in name:
            return real, []
        try:
            entries = os.listdir(parent or ".")
        except OSError:
            return real, []
        stem = name.casefold()
        exact, prefix = [], []
        for entry in entries:
            if entry.startswith(".") or not os.path.isfile(os.path.join(parent, entry)):
                continue
            e_stem = os.path.splitext(entry)[0]
            if e_stem.casefold() == stem:
                exact.append(entry)
            elif e_stem.casefold().startswith(stem) and len(e_stem) > len(stem):
                prefix.append(entry)
        if exts is not None:
            exact = [c for c in exact if os.path.splitext(c)[1].lstrip(".").lower() in exts]
            prefix = [c for c in prefix if os.path.splitext(c)[1].lstrip(".").lower() in exts]

        def ordered(cands):
            return sorted(
                cands,
                key=lambda c: self._LOOSE_EXT_PREF.index(
                    os.path.splitext(c)[1].lstrip(".").lower()
                ) if os.path.splitext(c)[1].lstrip(".").lower() in self._LOOSE_EXT_PREF
                else len(self._LOOSE_EXT_PREF),
            )

        for cands in (exact, prefix):
            if len(cands) == 1:
                return os.path.join(parent, cands[0]), []
            if len(cands) > 1:
                return real, [os.path.basename(c) for c in ordered(cands)]
        return real, []

    def _allowed(self, real):
        return any(real == base or real.startswith(base + os.sep) for base in self.allowed_roots)

    def _display(self, real):
        """Format a display path: relative inside root, ~/ inside home, absolute otherwise."""
        rel = os.path.relpath(real, self.root)
        if not rel.startswith(".."):
            return rel
        home = os.path.expanduser("~")
        if real.startswith(home + os.sep):
            return "~" + real[len(home):]
        return real

    def _ask(self, steps):
        has_override, result = self._compatibility_override("_ask", steps)
        if has_override:
            return result
        lang = self.session.active_lang or "en"
        # A piped or otherwise non-interactive invocation cannot answer a
        # confirmation prompt safely. Callers already turn a false answer
        # into a cancelled operation and, where applicable, write an audit
        # record, so return the same result without ever blocking on input().
        if self.session.non_interactive:
            return False
        print(t("plan_header", lang))
        for step in steps:
            print(f"  - {step}")
        print(t("plan_audited", lang))
        answer = input(t("plan_confirm", lang)).strip().lower()
        return answer in ("y", "yes", "はい")

    def _audit(self, tool, args, result, confirmed, undo=None):
        has_override, override_result = self._compatibility_override(
            "_audit", tool, args, result, confirmed, undo=undo
        )
        if has_override:
            return override_result
        try:
            audit_path = self._audit_log_path()
            os.makedirs(os.path.dirname(audit_path), exist_ok=True)
            record = {
                "time": _dt.datetime.now().isoformat(timespec="seconds"),
                "tool": tool,
                "args": args,
                "confirmed": confirmed,
                "result": result,
            }
            if undo:
                record["undo"] = undo
            with open(audit_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as exc:
            print(f"Audit log write failed: {exc}", file=sys.stderr)

    def _audit_log_path(self):
        return getattr(self, "audit_log", None) or AUDIT_LOG

    def _backup_file_for_undo(self, real_path):
        """Copy an existing file into the undo backup directory next to audit.log so /undo can restore it."""
        if not os.path.isfile(real_path):
            return None
        bdir = os.path.join(os.path.dirname(self._audit_log_path()), "undo_backups")
        os.makedirs(bdir, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
        safe_base = os.path.basename(real_path).replace(os.sep, "_")[:80]
        dst = os.path.join(bdir, f"{stamp}-{os.getpid()}-{safe_base}")
        shutil.copy2(real_path, dst)
        return dst

    def _move_to_trash(self, real_path):
        os.makedirs(self.trash_dir, exist_ok=True)
        base = os.path.basename(real_path.rstrip(os.sep))
        trash_path = os.path.join(self.trash_dir, base)
        if os.path.exists(trash_path):
            stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
            trash_path = os.path.join(self.trash_dir, f"{base}.{stamp}")
        shutil.move(real_path, trash_path)
        return trash_path

    def _undo_last(self, confirm=True):
        """Undo the most recent reversible file operation from audit.log (write/move/copy/delete/regex_replace)."""
        audit_path = self._audit_log_path()
        if not os.path.isfile(audit_path):
            return {"error": "No undoable operation history yet"}
        records = []
        with open(audit_path, "r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    rec["_line"] = idx
                    records.append(rec)
                except json.JSONDecodeError:
                    continue

        undone_ids = set()
        for rec in records:
            if rec.get("tool") == "undo":
                target_key = (rec.get("args") or {}).get("target_key")
                if target_key:
                    undone_ids.add(target_key)

        target_rec = None
        target_key = None
        for rec in reversed(records):
            if not rec.get("confirmed") or not isinstance(rec.get("undo"), dict):
                continue
            key = f"{rec.get('time', '')}#{rec['_line']}"
            if key in undone_ids:
                continue
            target_rec = rec
            target_key = key
            break

        if not target_rec:
            return {"error": "No reversible file operation found to undo"}

        undo = target_rec["undo"]
        kind = undo.get("type")

        if kind in ("move", "delete"):
            cur_path = undo.get("to") if kind == "move" else undo.get("trash")
            orig_path = undo.get("from") if kind == "move" else undo.get("original")
            if not cur_path or not orig_path:
                return {"error": "Incomplete audit record; cannot undo"}
            if not os.path.exists(cur_path):
                return {"error": f"Current file not found; cannot restore: {self._display(cur_path)}"}
            if os.path.exists(orig_path):
                return {"error": f"Original path already exists; aborted to avoid overwrite: {self._display(orig_path)}"}
            if confirm and not self._ask([f"Undo {target_rec.get('tool')}: restore {self._display(cur_path)} -> {self._display(orig_path)}"]):
                return {"error": "Cancelled by user", "cancelled": True}
            os.makedirs(os.path.dirname(orig_path) or self.root, exist_ok=True)
            shutil.move(cur_path, orig_path)
            res = {"ok": True, "action": f"Undid {target_rec.get('tool')} and restored {self._display(orig_path)}"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        if kind == "batch_rename":
            pairs = undo.get("pairs") or []
            if not pairs:
                return {"error": "Batch rename undo record is empty"}
            dst_set = {dst for _, dst in pairs}
            for orig_p, cur_p in pairs:
                if not os.path.exists(cur_p):
                    return {"error": f"File missing; cannot roll back completely: {self._display(cur_p)}"}
                if os.path.exists(orig_p) and orig_p not in dst_set:
                    return {"error": f"Conflict at original path; aborted: {self._display(orig_p)}"}
            steps = [f"Undo batch rename (restore {len(pairs)} item(s)):"] + [
                f"  {os.path.basename(cur_p)} -> {os.path.basename(orig_p)}"
                for orig_p, cur_p in pairs[:20]
            ]
            if confirm and not self._ask(steps):
                return {"error": "Cancelled by user", "cancelled": True}
            stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
            tmp_moves = []
            final_moves = []
            try:
                for idx, (orig_p, cur_p) in enumerate(pairs):
                    tmp_p = os.path.join(os.path.dirname(cur_p), f".mac-agent-undo-{stamp}-{idx}")
                    os.rename(cur_p, tmp_p)
                    tmp_moves.append((tmp_p, orig_p, cur_p))
                for tmp_p, orig_p, cur_p in tmp_moves:
                    os.rename(tmp_p, orig_p)
                    final_moves.append((orig_p, cur_p))
            except OSError as exc:
                for orig_p, cur_p in reversed(final_moves):
                    try:
                        if os.path.exists(orig_p) and not os.path.exists(cur_p):
                            os.rename(orig_p, cur_p)
                    except OSError:
                        pass
                for tmp_p, _orig_p, cur_p in reversed(tmp_moves):
                    try:
                        if os.path.exists(tmp_p) and not os.path.exists(cur_p):
                            os.rename(tmp_p, cur_p)
                    except OSError:
                        pass
                return {"error": f"Batch rename undo failed (rolled back all changes): {exc}"}
            res = {"ok": True, "action": f"Undid batch rename and restored {len(pairs)} item(s)"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        if kind == "write_file":
            path = undo.get("path")
            existed = bool(undo.get("existed"))
            backup = undo.get("backup")
            if not path:
                return {"error": "Incomplete audit record; cannot undo"}
            if existed:
                if not backup or not os.path.isfile(backup):
                    return {"error": f"Backup file not found; cannot restore: {self._display(path)}"}
                if confirm and not self._ask([f"Undo write_file: restore {self._display(path)} from backup"]):
                    return {"error": "Cancelled by user", "cancelled": True}
                os.makedirs(os.path.dirname(path) or self.root, exist_ok=True)
                shutil.copy2(backup, path)
                res = {"ok": True, "action": f"Undid write_file and restored {self._display(path)}"}
            else:
                if not os.path.exists(path):
                    return {"error": f"File no longer exists: {self._display(path)}"}
                if confirm and not self._ask([f"Undo write_file: move created file {self._display(path)} to Trash"]):
                    return {"error": "Cancelled by user", "cancelled": True}
                self._move_to_trash(path)
                res = {"ok": True, "action": f"Undid new file creation and moved to Trash: {self._display(path)}"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        if kind == "regex_content":
            backups = undo.get("backups") or []
            if not backups:
                return {"error": "Missing backup records; cannot undo content replacement"}
            for item in backups:
                if not os.path.isfile(item.get("backup") or ""):
                    return {"error": f"Backup file not found; cannot restore: {self._display(item.get('path') or '')}"}
            steps = [f"Undo regex content replacement (restore {len(backups)} file(s)):"] + [
                f"  {self._display(it['path'])}" for it in backups[:20]
            ]
            if confirm and not self._ask(steps):
                return {"error": "Cancelled by user", "cancelled": True}
            for item in backups:
                shutil.copy2(item["backup"], item["path"])
            res = {"ok": True, "action": f"Undid regex content replacement and restored {len(backups)} file(s)"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        if kind == "copy":
            dst = undo.get("dst")
            if not dst or not os.path.exists(dst):
                return {"error": f"Copied target does not exist: {self._display(dst or '')}"}
            if confirm and not self._ask([f"Undo copy_file: move copy {self._display(dst)} to Trash"]):
                return {"error": "Cancelled by user", "cancelled": True}
            self._move_to_trash(dst)
            res = {"ok": True, "action": f"Undid copy_file and moved copy to Trash: {self._display(dst)}"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        return {"error": f"Unsupported undo operation type: {kind}"}


# Backward-compatible import name for callers that used the former mixin directly.
PathMixin = Workspace
