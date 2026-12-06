"""Path resolution, write-scope sandbox boundary, loose filename matching, confirmation, and audit log."""

import datetime as _dt
import json
import os
import sys

from .config import AUDIT_LOG, USER_FOLDER_NAMES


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
            raise ValueError(f"路径不可修改（只允许 root 或主目录内）：{raw}")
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
        print("\nPlan:")
        for step in steps:
            print(f"  - {step}")
        print("(All operations are audited)")
        answer = input("Confirm? [y/N] ").strip().lower()
        return answer in ("y", "yes")

    def _audit(self, tool, args, result, confirmed):
        try:
            os.makedirs(os.path.dirname(AUDIT_LOG), exist_ok=True)
            record = {
                "time": _dt.datetime.now().isoformat(timespec="seconds"),
                "tool": tool,
                "args": args,
                "confirmed": confirmed,
                "result": result,
            }
            with open(AUDIT_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as exc:
            print(f"Audit log write failed: {exc}", file=sys.stderr)
