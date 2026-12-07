"""Path resolution, write-scope sandbox boundary, loose filename matching, confirmation, and audit log."""

import datetime as _dt
import json
import os
import shutil
import sys

from .config import AUDIT_LOG, USER_FOLDER_NAMES
from .i18n import t


class PathMixin:
    _LOOSE_EXT_PREF = [
        "", "txt", "md", "markdown", "log", "csv", "json",
        "pdf", "docx", "doc", "pptx", "ppt", "xlsx", "rtf", "html", "py", "sh", "xml",
    ]

    def _resolve(self, path, must_exist=False, write=False, exts=None):
        if not isinstance(path, str) or not path.strip():
            raise ValueError("路径不能为空")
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
                f"路径不可修改（安全策略仅允许修改工作目录或主目录 ~/ 内文件，不支持管理员/sudo 提权，请直接如实拒绝且不要让用户输入 yes 确认）：{raw}"
            )
        if must_exist and not os.path.exists(real):
            real, cands = self._loose_match(raw, real, exts)
            if not os.path.exists(real):
                msg = f"路径不存在：{raw}"
                if cands:
                    msg += f"。相近文件：{', '.join(cands[:5])}（请补全扩展名）"
                raise FileNotFoundError(msg)
        return real

    def _loose_match(self, raw, real, exts=None):
        """文件名没带扩展名时，在同目录找同名/前缀匹配的文件。"""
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
        """展示用路径：root 内显示相对路径，主目录内显示 ~/，其余显示绝对路径。"""
        rel = os.path.relpath(real, self.root)
        if not rel.startswith(".."):
            return rel
        home = os.path.expanduser("~")
        if real.startswith(home + os.sep):
            return "~" + real[len(home):]
        return real

    def _ask(self, steps):
        lang = getattr(self, "active_lang", "en")
        print(t("plan_header", lang))
        for step in steps:
            print(f"  - {step}")
        print(t("plan_audited", lang))
        answer = input(t("plan_confirm", lang)).strip().lower()
        return answer in ("y", "yes", "はい")

    def _audit(self, tool, args, result, confirmed, undo=None):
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

    def _undo_last(self, confirm=True):
        """按审计日志撤销最近一次可回滚的文件操作（move_file / delete_file / regex_replace rename）。"""
        audit_path = self._audit_log_path()
        if not os.path.isfile(audit_path):
            return {"error": "暂无可撤销的操作记录"}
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
            return {"error": "没有可撤销的移动、删除或批量重命名记录"}

        undo = target_rec["undo"]
        kind = undo.get("type")

        if kind in ("move", "delete"):
            cur_path = undo.get("to") if kind == "move" else undo.get("trash")
            orig_path = undo.get("from") if kind == "move" else undo.get("original")
            if not cur_path or not orig_path:
                return {"error": "审计记录不完整，无法撤销"}
            if not os.path.exists(cur_path):
                return {"error": f"当前位置找不到文件，无法恢复：{self._display(cur_path)}"}
            if os.path.exists(orig_path):
                return {"error": f"原路径已存在文件，已中止避免覆盖：{self._display(orig_path)}"}
            if confirm and not self._ask([f"撤销 {target_rec.get('tool')}：恢复 {self._display(cur_path)} → {self._display(orig_path)}"]):
                return {"error": "用户取消", "cancelled": True}
            os.makedirs(os.path.dirname(orig_path) or self.root, exist_ok=True)
            shutil.move(cur_path, orig_path)
            res = {"ok": True, "action": f"已撤销并恢复到 {self._display(orig_path)}"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        if kind == "batch_rename":
            pairs = undo.get("pairs") or []
            if not pairs:
                return {"error": "批量重命名记录为空"}
            dst_set = {dst for _, dst in pairs}
            for orig_p, cur_p in pairs:
                if not os.path.exists(cur_p):
                    return {"error": f"文件不存在，无法完整回滚：{self._display(cur_p)}"}
                if os.path.exists(orig_p) and orig_p not in dst_set:
                    return {"error": f"原路径已有冲突文件，已中止：{self._display(orig_p)}"}
            steps = [f"撤销批量重命名（恢复 {len(pairs)} 项）："] + [
                f"  {os.path.basename(cur_p)} → {os.path.basename(orig_p)}"
                for orig_p, cur_p in pairs[:20]
            ]
            if confirm and not self._ask(steps):
                return {"error": "用户取消", "cancelled": True}
            stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
            tmp_moves = []
            for idx, (orig_p, cur_p) in enumerate(pairs):
                tmp_p = os.path.join(os.path.dirname(cur_p), f".mac-agent-undo-{stamp}-{idx}")
                os.rename(cur_p, tmp_p)
                tmp_moves.append((tmp_p, orig_p))
            for tmp_p, orig_p in tmp_moves:
                os.rename(tmp_p, orig_p)
            res = {"ok": True, "action": f"已撤销批量重命名，恢复 {len(pairs)} 项"}
            self._audit("undo", {"target_key": target_key, "undone_tool": target_rec.get("tool")}, res, True)
            return res

        return {"error": f"不支持撤销该操作类型：{kind}"}
