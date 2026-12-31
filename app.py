#!/usr/bin/env python3
"""CATIA Design Rule Checker — Full Standalone Always-On-Top Panel.

Features (Steps 1–4):
  - Pure `catia_caa` SWIG Pipe + CGM B-Rep topology (zero COM, zero AI at runtime).
  - Strictly READ-ONLY: never modifies, updates, saves, or recolors the model.
  - Automatic re-checking (1.5 s lightweight read-only fingerprint polling) —
    re-checks only when the active part actually changes.
  - Full JSON-backed Rule Editor (Add / Edit / Enable-Disable / Delete) with
    pluggable `DesignRule` modules in `rules/`.
  - Click-to-highlight binding on violation rows.
  - Graceful handling of CATIA busy, disconnected, document switched/closed,
    and failed/empty updates.

Run:
  python D:\\GitHub\\CAD\\design_rule_checker\\app.py
"""

from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

PKG_DIR = Path(__file__).resolve().parent
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

from cgm_adapter import CgmSwigAdapter
from rules import RULE_REGISTRY, RuleConfig, RuleResult
from rules_store import DEFAULT_RULES_PATH, load_rules, save_rules

POLL_INTERVAL_MS = 1500


class RuleEditorDialog(tk.Toplevel):
    """Modal dialog to create or edit a RuleConfig without writing code."""

    def __init__(self, parent: tk.Widget, rule: RuleConfig | None = None) -> None:
        super().__init__(parent)
        self.title("Edit Rule" if rule else "Add Rule")
        self.geometry("460x420")
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.result: RuleConfig | None = None

        rule_types = sorted(RULE_REGISTRY.keys())
        init_name = rule.name if rule else ""
        init_type = rule.type if rule else rule_types[0]
        init_params = json.dumps(rule.parameters if rule else {"k": 2.0}, indent=2)
        init_filter = rule.feature_filter if rule else "*"
        init_sev = rule.severity if rule else "ERROR"
        init_msg = rule.message if rule else ""
        init_en = rule.enabled if rule else True

        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Rule Name:").grid(row=0, column=0, sticky="w", pady=3)
        self.name_var = tk.StringVar(value=init_name)
        ttk.Entry(frm, textvariable=self.name_var, width=38).grid(row=0, column=1, sticky="ew", pady=3)

        ttk.Label(frm, text="Rule Type:").grid(row=1, column=0, sticky="w", pady=3)
        self.type_var = tk.StringVar(value=init_type)
        ttk.Combobox(frm, textvariable=self.type_var, values=rule_types, state="readonly").grid(
            row=1, column=1, sticky="ew", pady=3
        )

        ttk.Label(frm, text="Feature Filter:").grid(row=2, column=0, sticky="w", pady=3)
        self.filter_var = tk.StringVar(value=init_filter)
        ttk.Entry(frm, textvariable=self.filter_var).grid(row=2, column=1, sticky="ew", pady=3)

        ttk.Label(frm, text="Severity:").grid(row=3, column=0, sticky="w", pady=3)
        self.sev_var = tk.StringVar(value=init_sev)
        ttk.Combobox(frm, textvariable=self.sev_var, values=["ERROR", "WARNING", "INFO"], state="readonly").grid(
            row=3, column=1, sticky="ew", pady=3
        )

        ttk.Label(frm, text="Message:").grid(row=4, column=0, sticky="w", pady=3)
        self.msg_var = tk.StringVar(value=init_msg)
        ttk.Entry(frm, textvariable=self.msg_var).grid(row=4, column=1, sticky="ew", pady=3)

        self.enabled_var = tk.BooleanVar(value=init_en)
        ttk.Checkbutton(frm, text="Enabled", variable=self.enabled_var).grid(row=5, column=1, sticky="w", pady=3)

        ttk.Label(frm, text="Parameters (JSON):").grid(row=6, column=0, sticky="nw", pady=3)
        self.params_txt = tk.Text(frm, height=8, width=36, font=("Consolas", 9))
        self.params_txt.insert("1.0", init_params)
        self.params_txt.grid(row=6, column=1, sticky="nsew", pady=3)

        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Save", command=self._on_save).pack(side="right")

        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(6, weight=1)

    def _on_save(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Validation Error", "Rule name cannot be empty.", parent=self)
            return
        try:
            params = json.loads(self.params_txt.get("1.0", "end").strip() or "{}")
            if not isinstance(params, dict):
                raise ValueError("Parameters must be a JSON object.")
        except Exception as exc:
            messagebox.showerror("Invalid Parameters JSON", str(exc), parent=self)
            return

        self.result = RuleConfig(
            name=name,
            type=self.type_var.get(),
            parameters=params,
            feature_filter=self.filter_var.get().strip() or "*",
            severity=self.sev_var.get(),  # type: ignore[arg-type]
            message=self.msg_var.get().strip(),
            enabled=bool(self.enabled_var.get()),
        )
        self.destroy()


class DesignRuleCheckerApp:
    def __init__(self, root: tk.Tk, rules_path: Path = DEFAULT_RULES_PATH) -> None:
        self.root = root
        self.rules_path = rules_path
        self.root.title("CATIA Design Rule Checker (SWIG + CGM)")
        self.root.geometry("880x500")
        self.root.attributes("-topmost", True)

        self.adapter = CgmSwigAdapter()
        self.rules: list[RuleConfig] = load_rules(self.rules_path)
        self.results: list[RuleResult] = []
        self._last_fp: Any = None
        self._last_doc: str = ""
        self._poll_job: str | None = None

        self._build_ui()
        self._refresh_rules_tree()
        self._schedule_poll()

    def _build_ui(self) -> None:
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=6, pady=6)

        # ---- Tab 1: Results ----
        tab_res = ttk.Frame(nb, padding=8)
        nb.add(tab_res, text="Results")

        bar = ttk.Frame(tab_res)
        bar.pack(fill="x", pady=(0, 6))

        ttk.Button(bar, text="Run Check", command=lambda: self.run_check(force=True)).pack(side="left")

        self.auto_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Auto-check (1.5 s)", variable=self.auto_var).pack(side="left", padx=(12, 0))

        self.show_pass_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            bar, text="Show PASS", variable=self.show_pass_var, command=self._render_results
        ).pack(side="left", padx=(12, 0))

        self.doc_var = tk.StringVar(value="Active part: —")
        ttk.Label(bar, textvariable=self.doc_var, font=("Segoe UI", 9, "bold")).pack(side="right")

        cols = ("rule", "feature", "status", "measured", "required", "reason")
        self.tree = ttk.Treeview(tab_res, columns=cols, show="headings", height=14)
        for cid, heading, width, anchor in [
            ("rule", "Rule", 180, "w"),
            ("feature", "Feature", 200, "w"),
            ("status", "Status", 95, "center"),
            ("measured", "Measured (mm)", 95, "e"),
            ("required", "Required (mm)", 95, "e"),
            ("reason", "Notes / Reason", 190, "w"),
        ]:
            self.tree.heading(cid, text=heading)
            self.tree.column(cid, width=width, anchor=anchor)

        self.tree.tag_configure("PASS", background="#E8F5E9", foreground="#1B5E20")
        self.tree.tag_configure("FAIL", background="#FFEBEE", foreground="#B71C1C")
        self.tree.tag_configure("NOT CHECKED", background="#FFF8E1", foreground="#E65100")
        self.tree.bind("<<TreeviewSelect>>", self._on_violation_selected)
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.pack(fill="both", expand=True)

        # Right-click context menu on Results table
        self.ctx_menu = tk.Menu(self.root, tearoff=0)
        self.ctx_menu.add_command(label="Highlight in CATIA", command=self._ctx_highlight)
        self.ctx_menu.add_command(label="Reframe on Feature", command=self._ctx_reframe)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Copy Details", command=self._ctx_copy)

        foot = ttk.Frame(tab_res)
        foot.pack(fill="x", pady=(6, 0))
        self.summary_var = tk.StringVar(value="PASS: 0   |   FAIL: 0   |   NOT CHECKED: 0")
        ttk.Label(foot, textvariable=self.summary_var, font=("Segoe UI", 9, "bold")).pack(side="left")

        self.status_var = tk.StringVar(value="Ready — read-only SWIG + CGM checker.")
        ttk.Label(foot, textvariable=self.status_var).pack(side="right")

        # ---- Tab 2: Rules Editor ----
        tab_rules = ttk.Frame(nb, padding=8)
        nb.add(tab_rules, text="Rules Editor")

        rbar = ttk.Frame(tab_rules)
        rbar.pack(fill="x", pady=(0, 6))
        ttk.Button(rbar, text="Add Rule", command=self._add_rule).pack(side="left")
        ttk.Button(rbar, text="Edit", command=self._edit_rule).pack(side="left", padx=(6, 0))
        ttk.Button(rbar, text="Enable / Disable", command=self._toggle_rule).pack(side="left", padx=(6, 0))
        ttk.Button(rbar, text="Delete", command=self._delete_rule).pack(side="left", padx=(6, 0))
        ttk.Button(rbar, text="Reload JSON", command=self._reload_rules).pack(side="right")

        rcols = ("enabled", "name", "type", "params", "filter", "severity", "message")
        self.rtree = ttk.Treeview(tab_rules, columns=rcols, show="headings", height=14)
        for cid, heading, width, anchor in [
            ("enabled", "On", 42, "center"),
            ("name", "Name", 190, "w"),
            ("type", "Type", 145, "w"),
            ("params", "Parameters", 150, "w"),
            ("filter", "Filter", 60, "center"),
            ("severity", "Severity", 75, "center"),
            ("message", "Message", 180, "w"),
        ]:
            self.rtree.heading(cid, text=heading)
            self.rtree.column(cid, width=width, anchor=anchor)
        self.rtree.pack(fill="both", expand=True)

        ttk.Label(tab_rules, text=f"Rule store: {self.rules_path}", foreground="#555555").pack(anchor="w", pady=(6, 0))

    # ---- Results & Highlight ----
    def _render_results(self) -> None:
        self.tree.delete(*self.tree.get_children())
        show_pass = self.show_pass_var.get()
        n_pass = n_fail = n_nc = 0

        for idx, res in enumerate(self.results):
            if res.status == "PASS":
                n_pass += 1
                if not show_pass:
                    continue
            elif res.status == "FAIL":
                n_fail += 1
            else:
                n_nc += 1

            meas_str = f"{res.measured_mm:.3f}" if res.measured_mm is not None else "—"
            req_str = f"{res.required_mm:.3f}" if res.required_mm is not None else "—"
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(res.rule_name, res.feature_name, res.status, meas_str, req_str, res.reason or res.message),
                tags=(res.status,),
            )

        self.summary_var.set(f"PASS: {n_pass}   |   FAIL: {n_fail}   |   NOT CHECKED: {n_nc}")

    def _get_selected_result(self) -> RuleResult | None:
        sel = self.tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        if idx < 0 or idx >= len(self.results):
            return None
        return self.results[idx]

    def _on_violation_selected(self, _event: Any) -> None:
        res = self._get_selected_result()
        if res is None:
            return
        self._highlight_result(res)

    def _on_tree_right_click(self, event: tk.Event) -> None:
        row_id = self.tree.identify_row(event.y)
        if row_id:
            self.tree.selection_set(row_id)
            self.tree.focus(row_id)
            self.ctx_menu.tk_popup(event.x_root, event.y_root)

    def _highlight_result(self, res: RuleResult) -> None:
        ok, msg = self.adapter.highlight_result(res)
        if ok:
            self.status_var.set(f"{res.feature_name} [{res.status}] — {msg}")
        else:
            self.status_var.set(f"Selected: {res.feature_name} [{res.status}] ({msg})")

    def _ctx_highlight(self) -> None:
        res = self._get_selected_result()
        if res is not None:
            self._highlight_result(res)

    def _ctx_reframe(self) -> None:
        res = self._get_selected_result()
        if res is None:
            return
        self._highlight_result(res)
        if res.center_mm is None:
            self.status_var.set(f"No 3D center available to reframe '{res.feature_name}'.")
            return
        ok, msg = self.adapter.reframe_on_point(res.center_mm, res.span_mm or 50.0)
        self.status_var.set(f"{res.feature_name}: {msg}" if ok else f"Reframe failed: {msg}")

    def _ctx_copy(self) -> None:
        res = self._get_selected_result()
        if res is None:
            return
        text = (
            f"Rule: {res.rule_name}\n"
            f"Feature: {res.feature_name}\n"
            f"Status: {res.status}\n"
            f"Measured: {res.measured_mm}\n"
            f"Required: {res.required_mm}\n"
            f"Details: {res.reason or res.message}"
        )
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set(f"Copied details for '{res.feature_name}'.")

    # ---- Check & Auto-Poll ----
    def run_check(self, force: bool = False) -> None:
        try:
            doc_name, fp = self.adapter.get_active_part_fingerprint()
        except Exception as exc:
            self.doc_var.set("Active part: —")
            self.status_var.set(f"CATIA busy / unreachable: {exc}")
            return

        if not doc_name:
            self.doc_var.set("Active part: (none)")
            self.status_var.set("No active CATPart open.")
            self.results.clear()
            self._render_results()
            self._last_fp = None
            return

        self.doc_var.set(f"Active part: {doc_name}")
        if not force and fp == self._last_fp and doc_name == self._last_doc:
            return

        self._last_fp = fp
        self._last_doc = doc_name

        try:
            ctx = self.adapter.read_active_part()
        except Exception as exc:
            self.status_var.set(f"Read failed (will retry): {exc}")
            return

        if ctx.error:
            self.results.clear()
            self._render_results()
            self.status_var.set(f"{ctx.doc_name}: {ctx.error}")
            return

        all_results: list[RuleResult] = []
        for cfg in self.rules:
            if not cfg.enabled:
                continue
            cls = RULE_REGISTRY.get(cfg.type)
            if cls is None:
                all_results.append(
                    RuleResult(
                        rule_name=cfg.name,
                        rule_type=cfg.type,
                        feature_name="*",
                        status="NOT CHECKED",
                        severity=cfg.severity,
                        reason=f"Unknown rule type '{cfg.type}'",
                    )
                )
                continue
            try:
                all_results.extend(cls().evaluate(ctx, cfg))
            except Exception as exc:
                all_results.append(
                    RuleResult(
                        rule_name=cfg.name,
                        rule_type=cfg.type,
                        feature_name="*",
                        status="NOT CHECKED",
                        severity=cfg.severity,
                        reason=f"Rule error: {exc}",
                    )
                )

        self.results = all_results
        self._render_results()
        self.status_var.set(
            f"Checked '{ctx.doc_name}' ({len(ctx.faces)} faces, {len(ctx.edges)} edges) — read-only."
        )

    def _schedule_poll(self) -> None:
        if self.auto_var.get():
            self.run_check(force=False)
        self._poll_job = self.root.after(POLL_INTERVAL_MS, self._schedule_poll)

    # ---- Rules Editor CRUD ----
    def _refresh_rules_tree(self) -> None:
        self.rtree.delete(*self.rtree.get_children())
        for idx, cfg in enumerate(self.rules):
            self.rtree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    "✓" if cfg.enabled else "—",
                    cfg.name,
                    cfg.type,
                    json.dumps(cfg.parameters),
                    cfg.feature_filter,
                    cfg.severity,
                    cfg.message,
                ),
            )

    def _persist_and_recheck(self) -> None:
        save_rules(self.rules, self.rules_path)
        self._refresh_rules_tree()
        self.run_check(force=True)

    def _add_rule(self) -> None:
        dlg = RuleEditorDialog(self.root, None)
        self.root.wait_window(dlg)
        if dlg.result is not None:
            self.rules.append(dlg.result)
            self._persist_and_recheck()

    def _edit_rule(self) -> None:
        sel = self.rtree.selection()
        if not sel:
            return
        idx = int(sel[0])
        dlg = RuleEditorDialog(self.root, self.rules[idx])
        self.root.wait_window(dlg)
        if dlg.result is not None:
            self.rules[idx] = dlg.result
            self._persist_and_recheck()

    def _toggle_rule(self) -> None:
        sel = self.rtree.selection()
        if not sel:
            return
        idx = int(sel[0])
        self.rules[idx].enabled = not self.rules[idx].enabled
        self._persist_and_recheck()

    def _delete_rule(self) -> None:
        sel = self.rtree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if messagebox.askyesno("Delete Rule", f"Delete rule '{self.rules[idx].name}'?", parent=self.root):
            del self.rules[idx]
            self._persist_and_recheck()

    def _reload_rules(self) -> None:
        self.rules = load_rules(self.rules_path)
        self._refresh_rules_tree()
        self.run_check(force=True)


def main() -> int:
    root = tk.Tk()
    DesignRuleCheckerApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
