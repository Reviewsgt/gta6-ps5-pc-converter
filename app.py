from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import core


def _write_json(path: str | Path, data: dict) -> None:
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_cli(argv: list[str]) -> int:
    """Small headless path used for automated checks of the frozen app."""
    parser = argparse.ArgumentParser(description=core.APP_TITLE)
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--source", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--slot")
    parser.add_argument("--title")
    parser.add_argument("--time", dest="timestamp")
    parser.add_argument("--keyfile", help="Path to a local gta6_save_tool.py codec")
    parser.add_argument("--no-backup", action="store_true")
    parser.add_argument("--report", default="converter-report.json")
    args = parser.parse_args(argv)

    messages: list[str] = []
    report: dict = {"ok": False, "messages": messages}
    try:
        if args.keyfile:
            core.install_codec_file(args.keyfile)
        analysis = core.analyze_source(args.source)
        messages.extend(analysis.messages)
        if analysis.mode == "single":
            item = analysis.items[0]
            slot = args.slot or item.slot or ""
            if not slot:
                raise core.ConvertError("无法识别 SARC 槽位，请用 --slot 指定。")
            if args.title:
                title = args.title
            else:
                title = item.title or f"PS5 {slot}"
            if args.timestamp:
                timestamp = core.parse_local_timestamp(args.timestamp)
            else:
                timestamp = item.timestamp if item.timestamp is not None else int(time.time())
            core.apply_single_metadata(item, slot, title, timestamp)
        elif args.slot or args.title or args.timestamp:
            raise core.ConvertError("批量转换时不能用 --slot/--title/--time 覆盖所有存档。")
        result = core.convert_items_to_target(
            analysis.items,
            args.target,
            make_backup=not args.no_backup,
            log=messages.append,
        )
        report.update(
            ok=True,
            target=str(result.target.data_root),
            backup=str(result.backup) if result.backup else None,
            installed=[
                {
                    "slot": item.slot,
                    "label": core.slot_label(item.slot),
                    "version": item.version,
                    "title": item.title,
                    "folder": str(item.folder),
                }
                for item in result.installed
            ],
        )
        _write_json(args.report, report)
        return 0
    except Exception as exc:  # noqa: BLE001
        messages.append(str(exc))
        report["error"] = str(exc)
        _write_json(args.report, report)
        return 1


class ConverterApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(core.APP_TITLE)
        icon = core.resource_dir() / "assets" / "app.ico"
        if icon.is_file():
            try:
                self.root.iconbitmap(default=str(icon))
            except Exception:
                pass
        self.root.geometry("880x760")
        self.root.minsize(840, 700)
        self.config = core.read_config()
        self.analysis: core.SourceAnalysis | None = None
        self.target_info: core.TargetInfo | None = None
        self.worker: threading.Thread | None = None
        self.worker_queue: queue.Queue = queue.Queue()
        self.busy = False
        self.codec_ready = False
        self.codec_dialog: tk.Toplevel | None = None

        self._setup_style()
        self._build_ui()
        self._set_metadata_state(False)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._refresh_codec_state(initial=True)

    # ------------------------------------------------------------------ style
    def _setup_style(self) -> None:
        self.root.configure(bg="#f4f6f9")
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        base_font = ("Microsoft YaHei UI", 10)
        small_font = ("Microsoft YaHei UI", 9)
        style.configure("TLabel", font=base_font)
        style.configure("TLabelframe", padding=10)
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("TButton", font=base_font, padding=(9, 4))
        style.configure("TEntry", padding=4)
        style.configure("TCheckbutton", font=base_font)
        style.configure("Hint.TLabel", font=small_font, foreground="#64748b")
        style.configure("Status.TLabel", font=small_font, foreground="#334155")
        style.configure("Warn.TLabel", font=small_font, foreground="#9a3412")
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"), padding=(12, 7))
        style.configure("Primary.TButton", background="#2563eb", foreground="white")
        style.map(
            "Primary.TButton",
            background=[("active", "#1d4ed8"), ("pressed", "#1e40af"), ("disabled", "#bfdbfe")],
            foreground=[("disabled", "#eff6ff")],
        )

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=(14, 12, 14, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(5, weight=1)

        header = tk.Frame(outer, bg="#172033")
        header.grid(row=0, column=0, sticky="ew")
        tk.Label(
            header,
            text="GTA6 PS5 → PC 存档转换器",
            bg="#172033",
            fg="white",
            font=("Microsoft YaHei UI", 16, "bold"),
        ).pack(anchor="w", padx=16, pady=(12, 0))
        tk.Label(
            header,
            text="导入解密后的 PS5 故事存档，转换成 PC 模拟器可直接读取的存档",
            bg="#172033",
            fg="#cbd5e1",
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=16, pady=(2, 12))

        codec_bar = ttk.Frame(outer)
        codec_bar.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        codec_bar.columnconfigure(0, weight=1)
        self.codec_status_var = tk.StringVar(value="密钥组件：未配置")
        self.codec_status_label = ttk.Label(codec_bar, textvariable=self.codec_status_var, style="Warn.TLabel")
        self.codec_status_label.grid(
            row=0, column=0, sticky="w"
        )
        self.codec_btn = ttk.Button(codec_bar, text="配置密钥组件…", command=self._configure_codec_clicked)
        self.codec_btn.grid(row=0, column=1, sticky="e")

        # Source
        source_box = ttk.LabelFrame(outer, text="1. PS5 解密存档", padding=10)
        source_box.grid(row=2, column=0, sticky="ew", pady=(8, 8))
        source_box.columnconfigure(1, weight=1)

        ttk.Label(source_box, text="文件 / ZIP / 文件夹").grid(row=0, column=0, sticky="w")
        self.source_path_var = tk.StringVar()
        self.source_entry = ttk.Entry(source_box, textvariable=self.source_path_var, state="readonly")
        self.source_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self.source_file_btn = ttk.Button(source_box, text="选择文件…", command=self._choose_source_file)
        self.source_file_btn.grid(row=0, column=2)
        self.source_folder_btn = ttk.Button(source_box, text="选择文件夹…", command=self._choose_source_folder)
        self.source_folder_btn.grid(row=0, column=3, padx=(6, 0))

        self.source_status_var = tk.StringVar(value="还没有导入 PS5 存档。")
        ttk.Label(source_box, textvariable=self.source_status_var, style="Status.TLabel").grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(7, 0)
        )

        meta = ttk.Frame(source_box)
        meta.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(9, 0))
        meta.columnconfigure(1, weight=1)
        meta.columnconfigure(3, weight=2)

        ttk.Label(meta, text="槽位").grid(row=0, column=0, sticky="w")
        self.slot_var = tk.StringVar()
        self.slot_entry = ttk.Entry(meta, textvariable=self.slot_var, width=14)
        self.slot_entry.grid(row=0, column=1, sticky="w", padx=(8, 18))
        ttk.Label(meta, text="保存时间（本地）").grid(row=0, column=2, sticky="w")
        self.time_var = tk.StringVar()
        self.time_entry = ttk.Entry(meta, textvariable=self.time_var, width=23)
        self.time_entry.grid(row=0, column=3, sticky="w", padx=(8, 0))

        ttk.Label(meta, text="标题").grid(row=1, column=0, sticky="w", pady=(7, 0))
        self.title_var = tk.StringVar()
        self.title_entry = ttk.Entry(meta, textvariable=self.title_var)
        self.title_entry.grid(row=1, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=(7, 0))
        self.efg_btn = ttk.Button(source_box, text="从 EFG 刷新标题/时间", command=self._refresh_efg)
        self.efg_btn.grid(row=3, column=2, columnspan=2, sticky="e", pady=(7, 0))

        self.source_hint_var = tk.StringVar(
            value="支持解密后的 JSAV、PS5 ASAV v1、包含 SARCxxxx 的 ZIP 或文件夹。"
            " JSAV 不含标题/保存时间：EFG 正在显示时会自动读取，否则请手动填写。"
        )
        ttk.Label(source_box, textvariable=self.source_hint_var, style="Hint.TLabel", wraplength=800).grid(
            row=4, column=0, columnspan=4, sticky="w", pady=(6, 0)
        )

        # Target
        target_box = ttk.LabelFrame(outer, text="2. 目标 PC 模拟器存档", padding=10)
        target_box.grid(row=3, column=0, sticky="ew", pady=8)
        target_box.columnconfigure(1, weight=1)
        ttk.Label(target_box, text="数据文件夹").grid(row=0, column=0, sticky="w")
        self.target_path_var = tk.StringVar()
        self.target_entry = ttk.Entry(target_box, textvariable=self.target_path_var)
        self.target_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self.target_browse_btn = ttk.Button(target_box, text="浏览…", command=self._choose_target)
        self.target_browse_btn.grid(row=0, column=2)
        self.target_detect_btn = ttk.Button(target_box, text="自动检测", command=self._detect_target_clicked)
        self.target_detect_btn.grid(row=0, column=3, padx=(6, 0))
        self.target_status_var = tk.StringVar(value="未检测目标。选择包含 7952987A 的文件夹。")
        ttk.Label(target_box, textvariable=self.target_status_var, style="Status.TLabel", wraplength=800).grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(7, 0)
        )
        self.backup_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(target_box, text="写入前自动备份目标 saves 目录", variable=self.backup_var).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(7, 0)
        )
        ttk.Label(
            target_box,
            text="只生成文件、不想直接改动模拟器时，可以先把 7952987A 数据文件夹复制一份，再选择副本。",
            style="Hint.TLabel",
            wraplength=800,
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(5, 0))

        # Convert
        action = ttk.Frame(outer)
        action.grid(row=4, column=0, sticky="ew", pady=(4, 6))
        action.columnconfigure(1, weight=1)
        self.convert_btn = ttk.Button(
            action,
            text="转换并写入模拟器",
            style="Primary.TButton",
            command=self._convert_clicked,
            state="disabled",
        )
        self.convert_btn.grid(row=0, column=0)
        ttk.Label(
            action,
            text="写入前会检查游戏是否运行，并为 saves 自动备份。",
            style="Hint.TLabel",
        ).grid(row=0, column=1, sticky="w", padx=12)

        log_box = ttk.LabelFrame(outer, text="3. 日志", padding=6)
        log_box.grid(row=5, column=0, sticky="nsew")
        log_box.columnconfigure(0, weight=1)
        log_box.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_box,
            height=10,
            wrap="word",
            font=("Consolas", 9),
            state="disabled",
            bg="white",
            relief="flat",
            padx=8,
            pady=6,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(log_box, orient="vertical", command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scroll.set)

        footer = ttk.Label(
            outer,
            text=f"仅在本机处理存档，不会上传。非官方工具；修改存档有风险，请保留备份。 v{core.APP_VERSION}",
            style="Hint.TLabel",
        )
        footer.grid(row=6, column=0, sticky="w", pady=(7, 0))

    # ------------------------------------------------------------------ helpers
    def _log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _set_metadata_state(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.slot_entry.configure(state=state)
        self.title_entry.configure(state=state)
        self.time_entry.configure(state=state)
        self.efg_btn.configure(state=state)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for widget in (
            self.source_file_btn,
            self.source_folder_btn,
            self.target_browse_btn,
            self.target_detect_btn,
            self.efg_btn,
            self.codec_btn,
        ):
            widget.configure(state=state)
        if busy:
            self.convert_btn.configure(text="正在转换…")
        else:
            self.convert_btn.configure(text="转换并写入模拟器")
        if not busy:
            single = bool(self.analysis and self.analysis.mode == "single")
            self._set_metadata_state(single)
        self._refresh_convert_state()

    def _refresh_convert_state(self) -> None:
        enabled = bool(not self.busy and self.analysis is not None and self.codec_ready)
        self.convert_btn.configure(state="normal" if enabled else "disabled")

    def _refresh_codec_state(self, initial: bool = False) -> bool:
        ready, path, error = core.codec_status()
        self.codec_ready = ready
        if ready:
            self.codec_status_var.set("密钥组件：已配置（SHA-256 校验通过）")
            self.codec_btn.configure(text="更换密钥组件…")
            self.codec_status_label.configure(style="Status.TLabel")
        else:
            self.codec_status_var.set("密钥组件：未配置（需要 gta6_save_tool.py，点击右侧配置）")
            self.codec_btn.configure(text="配置密钥组件…")
            self.codec_status_label.configure(style="Warn.TLabel")
            if initial:
                self.target_status_var.set("请先配置密钥组件，配置后会自动检测目标存档。")
                self._log(
                    "首次运行需要配置密钥组件：点击“配置密钥组件…”，从原项目下载 "
                    "gta6_save_tool.py，或选择本机已有文件。"
                )
                if error:
                    self._log(f"密钥组件检查：{error}")
        self._refresh_convert_state()
        if initial and ready:
            self.root.after(120, self._initial_target)
        return ready

    def _configure_codec_clicked(self) -> None:
        self._configure_codec()

    def _configure_codec(self) -> bool:
        if self.busy:
            return False
        if self.codec_dialog is not None and self.codec_dialog.winfo_exists():
            self.codec_dialog.lift()
            self.codec_dialog.focus_set()
            return False
        dialog = tk.Toplevel(self.root)
        dialog.title("配置密钥组件")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.geometry("620x330")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        self.codec_dialog = dialog
        result = {"ok": False}

        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="转换需要 gta6_save_tool.py（ASAV 读写/加解密组件）",
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            frame,
            text=(
                "本程序不随附这个文件。它由 alfizari 在 GitHub 上发布"
                "（GTA-6-Save-decrypt），原仓库未声明明确许可证。\n"
                "你可以从原项目下载固定版本，或选择本机已有的 gta6_save_tool.py。"
                "程序只在校验 SHA-256 后使用它。"
            ),
            style="Hint.TLabel",
            wraplength=570,
            justify="left",
        ).pack(anchor="w", pady=(8, 8))
        status_var = tk.StringVar(value=f"保存位置：{core.CODEC_FILE}")
        ttk.Label(frame, textvariable=status_var, style="Status.TLabel", wraplength=570).pack(
            anchor="w", pady=(0, 12)
        )
        buttons = ttk.Frame(frame)
        buttons.pack(anchor="w")

        def success(message: str) -> None:
            result["ok"] = True
            self._refresh_codec_state()
            if self.target_info is None:
                self.root.after(80, self._initial_target)
            self._log(message)
            dialog.destroy()

        def download() -> None:
            buttons.pack_forget()
            status_var.set("正在从原项目下载 gta6_save_tool.py…")
            dialog.update_idletasks()
            dialog.configure(cursor="watch")
            try:
                core.download_codec()
            except Exception as exc:  # noqa: BLE001
                dialog.configure(cursor="")
                status_var.set(f"下载失败：{exc}")
                buttons.pack(anchor="w")
                return
            dialog.configure(cursor="")
            success("密钥组件已下载并校验通过。")

        def choose() -> None:
            path = filedialog.askopenfilename(
                title="选择 gta6_save_tool.py",
                filetypes=[("gta6_save_tool.py", "*.py"), ("所有文件", "*.*")],
                parent=dialog,
            )
            if not path:
                return
            try:
                core.install_codec_file(path)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("密钥组件无效", str(exc), parent=dialog)
                return
            success("密钥组件已配置并校验通过。")

        ttk.Button(buttons, text="从原项目下载", command=download).grid(row=0, column=0)
        ttk.Button(buttons, text="选择本机文件…", command=choose).grid(row=0, column=1, padx=8)
        ttk.Button(buttons, text="打开原项目页面", command=lambda: webbrowser.open(core.CODEC_REPO_URL)).grid(
            row=0, column=2
        )
        ttk.Button(buttons, text="关闭", command=dialog.destroy).grid(row=0, column=3, padx=(8, 0))
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + max(20, (self.root.winfo_width() - dialog.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - dialog.winfo_height()) // 2)
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        dialog.wait_window()
        self.codec_dialog = None
        return result["ok"]

    def _on_close(self) -> None:
        self.config["last_target"] = self.target_path_var.get().strip()
        core.write_config(self.config)
        self.root.destroy()

    # ------------------------------------------------------------------ target
    def _initial_target(self) -> None:
        if not self.codec_ready:
            return
        try:
            target = core.detect_target()
        except Exception:
            target = None
        if target:
            self._set_target(target, quiet=True)
        else:
            self.target_status_var.set("未自动检测到目标。请选择数据文件夹（包含 7952987A）。")
        self._log("就绪。导入解密后的 PS5 存档后即可转换。")

    def _set_target(self, path: str, quiet: bool = False) -> bool:
        try:
            info = core.inspect_target(path)
        except Exception as exc:  # noqa: BLE001
            self.target_info = None
            self.target_status_var.set(f"目标不可用：{exc}")
            if not quiet:
                messagebox.showerror("目标不可用", str(exc), parent=self.root)
            return False
        self.target_info = info
        self.target_path_var.set(str(info.data_root))
        desc = core.describe_target(info)
        self.target_status_var.set(f"已检测：{desc}")
        self.config["last_target"] = str(info.data_root)
        core.write_config(self.config)
        if not quiet:
            self._log(f"目标：{info.data_root}")
            self._log(desc)
        return True

    def _choose_target(self) -> None:
        initial = self.target_path_var.get().strip() or str(Path.home())
        folder = filedialog.askdirectory(
            title="选择 PC 模拟器数据文件夹（包含 7952987A）",
            initialdir=initial,
            parent=self.root,
        )
        if folder:
            self._set_target(folder)

    def _detect_target_clicked(self) -> None:
        target = core.detect_target()
        if not target:
            messagebox.showinfo(
                "未检测到",
                "没有在常见位置找到 VODKA 的 7952987A 存档文件夹。\n请手动点击“浏览…”选择。",
                parent=self.root,
            )
            return
        self._set_target(target)

    # ------------------------------------------------------------------ source
    def _choose_source_file(self) -> None:
        initial = self.config.get("last_source_dir") or str(Path.home() / "Downloads")
        path = filedialog.askopenfilename(
            title="选择解密后的 PS5 存档文件或 ZIP",
            initialdir=initial,
            filetypes=[
                ("PS5 解密存档 / ZIP", "*.jsav *.asav *.zip SARC*"),
                ("所有文件", "*.*"),
            ],
            parent=self.root,
        )
        if path:
            self._load_source(path)

    def _choose_source_folder(self) -> None:
        initial = self.config.get("last_source_dir") or str(Path.home() / "Downloads")
        folder = filedialog.askdirectory(
            title="选择解密后的 PS5 存档文件夹",
            initialdir=initial,
            parent=self.root,
        )
        if folder:
            self._load_source(folder)

    def _load_source(self, path: str) -> None:
        if self.busy:
            return
        if not self.codec_ready:
            messagebox.showinfo(
                "需要密钥组件",
                "读取和转换存档需要 gta6_save_tool.py。\n请先配置密钥组件，再重新选择存档。",
                parent=self.root,
            )
            self._configure_codec()
            return
        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        self._clear_log()
        try:
            analysis = core.analyze_source(path)
        except Exception as exc:  # noqa: BLE001
            self.analysis = None
            self._set_metadata_state(False)
            self._refresh_convert_state()
            self.source_status_var.set(f"读取失败：{exc}")
            self.source_path_var.set(str(path))
            self._log(f"读取失败：{exc}")
            messagebox.showerror("读取失败", str(exc), parent=self.root)
            return
        finally:
            self.root.configure(cursor="")
        self.analysis = analysis
        self.source_path_var.set(str(path))
        self.config["last_source_dir"] = str(Path(path).parent)
        core.write_config(self.config)
        self.source_hint_var.set(
            "支持解密后的 JSAV、PS5 ASAV v1、包含 SARCxxxx 的 ZIP 或文件夹。"
            " JSAV 不含标题/保存时间：EFG 正在显示时会自动读取，否则请手动填写。"
        )
        for msg in analysis.messages:
            self._log(msg)
        if analysis.mode == "single":
            item = analysis.items[0]
            self._set_metadata_state(True)
            self.slot_var.set(item.slot or "")
            self.title_var.set(item.title or "")
            self.time_var.set(core.format_local_timestamp(item.timestamp))
            self.source_status_var.set(
                f"已读取 1 个存档：{item.source_format}，"
                f"{item.section_counts[0] if item.section_counts else '?'} 个 section"
                + (f"；{item.note}" if item.note else "")
            )
            self._log(
                f"已读取：{item.origin}（{item.source_format}）；"
                f"槽位 {item.slot or '待指定'}；标题 {item.title or '待填写'}"
            )
            if item.source_format == "JSAV" and (not item.title or item.note == "JSAV 不含标题/保存时间"):
                self.source_hint_var.set(
                    "JSAV 只有存档正文，不含标题/保存时间。请手动填写标题和时间；"
                    "也可以在 EFG 正在显示这份存档时点击“从 EFG 刷新标题/时间”。"
                )
            elif item.source_format == "ASAV v1":
                self.source_hint_var.set("标题和保存时间已从 PS5 ASAV v1 头部自动读取，可手动覆盖。")
            elif item.title:
                self.source_hint_var.set("标题/保存时间已从 EFG 自动读取，可手动修改。")
        else:
            self._set_metadata_state(False)
            self.slot_var.set("批量")
            self.title_var.set("")
            self.time_var.set("")
            self.source_status_var.set(f"已读取 {len(analysis.items)} 个存档（批量自动处理元数据）。")
            for item in analysis.items:
                self._log(
                    f"  {item.slot}: {item.title or '(无标题)'} · "
                    f"{core.format_local_timestamp(item.timestamp)} · {item.source_format}"
                )
            self.source_hint_var.set(
                "批量模式：按文件头部/文件名/EFG 自动识别每个存档；"
                "JSAV 缺少的标题会使用“PS5 槽位名”作为占位，时间使用文件时间。"
            )
        self._refresh_convert_state()

    def _refresh_efg(self) -> None:
        if self.busy or not self.analysis or self.analysis.mode != "single":
            return
        item = self.analysis.items[0]
        slot = self.slot_var.get().strip().upper()
        if not slot:
            messagebox.showinfo("缺少槽位", "请先填写 SARC 槽位，再从 EFG 读取。", parent=self.root)
            return
        meta = core.read_efg_metadata(slot, len(item.jsav))
        if not meta:
            messagebox.showinfo(
                "没有读取到",
                "EFG 当前没有打开同槽位、同大小的存档，或 EFG 本地服务没有运行。\n"
                "请确认浏览器里的 EFG 正在显示这份 PS5 存档。",
                parent=self.root,
            )
            return
        if meta.get("title"):
            self.title_var.set(meta["title"])
        if meta.get("timestamp") is not None:
            self.time_var.set(core.format_local_timestamp(meta["timestamp"]))
        self._log(f"已从 EFG 更新标题/时间：{meta.get('title') or self.title_var.get()}")

    # ------------------------------------------------------------------ convert
    def _convert_clicked(self) -> None:
        if self.busy or not self.analysis:
            return
        if not self.codec_ready:
            self._configure_codec()
            return
        target_path = self.target_path_var.get().strip()
        if not target_path:
            messagebox.showerror("缺少目标", "请选择 PC 模拟器的 7952987A 数据文件夹。", parent=self.root)
            return
        try:
            info = core.inspect_target(target_path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("目标不可用", str(exc), parent=self.root)
            return
        self.target_info = info

        if self.analysis.mode == "single":
            item = self.analysis.items[0]
            slot = self.slot_var.get().strip()
            title = self.title_var.get().strip()
            time_text = self.time_var.get().strip()
            if not slot:
                messagebox.showerror("缺少槽位", "请填写槽位，例如 SARC0011。", parent=self.root)
                return
            if not title:
                messagebox.showerror("缺少标题", "请填写存档标题，例如“路的尽头”。", parent=self.root)
                return
            try:
                timestamp = core.parse_local_timestamp(time_text)
                core.apply_single_metadata(item, slot, title, timestamp)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("信息无效", str(exc), parent=self.root)
                return
            items = [item]
        else:
            items = self.analysis.items

        existing = {
            str(slot.header.get("slot", "")).upper()
            for slot in info.slots
            if str(slot.header.get("slot", "")).startswith("SARC")
        }
        conflicts = [item.slot for item in items if item.slot in existing]
        if conflicts:
            extra = (
                "目标里已有这些槽位：" + "、".join(conflicts) + "。\n"
                "将新建一个版本目录，旧版本仍保留，但游戏会读取新版本。"
            )
        else:
            extra = "不会修改目标里已有的存档槽。"
        text = (
            f"将写入 {len(items)} 个存档到：\n{info.data_root}\n\n"
            + extra
            + "\n\n写入前会自动备份 saves 目录。继续吗？"
        )
        if not messagebox.askyesno("确认转换", text, parent=self.root):
            return
        if not self.backup_var.get():
            if not messagebox.askyesno("不备份", "你关闭了自动备份。没有备份就写入可能有风险，确定继续？", parent=self.root):
                return

        running = core.running_game_processes()
        if running:
            messagebox.showerror(
                "游戏正在运行",
                "检测到：" + "、".join(running) + "\n请先退出游戏/模拟器，再写入存档。",
                parent=self.root,
            )
            return
        self._log(
            "开始转换："
            + ", ".join(f"{item.slot}({item.title})" for item in items)
        )
        self._set_busy(True)
        self.worker_queue = queue.Queue()
        target_path_captured = target_path
        backup = bool(self.backup_var.get())

        def worker() -> None:
            try:
                result = core.convert_items_to_target(
                    items,
                    target_path_captured,
                    make_backup=backup,
                    log=lambda text: self.worker_queue.put(("log", text)),
                )
                self.worker_queue.put(("ok", result))
            except Exception as exc:  # noqa: BLE001
                self.worker_queue.put(("error", exc))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()
        self.root.after(100, self._poll_worker)

    def _poll_worker(self) -> None:
        try:
            while True:
                kind, payload = self.worker_queue.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "ok":
                    self._worker_done(payload)
                    return
                elif kind == "error":
                    self._worker_failed(payload)
                    return
        except queue.Empty:
            pass
        if self.worker is not None:
            if self.worker.is_alive():
                self.root.after(100, self._poll_worker)
            else:
                # The worker always puts a final ("ok"/"error") message before
                # returning; if nothing is queued now, give it one short grace
                # period instead of leaving the UI stuck in the busy state.
                try:
                    kind, payload = self.worker_queue.get(timeout=0.2)
                except queue.Empty:
                    self._worker_failed(RuntimeError("转换线程异常退出。"))
                    return
                if kind == "log":
                    self._log(str(payload))
                    self.root.after(100, self._poll_worker)
                elif kind == "ok":
                    self._worker_done(payload)
                elif kind == "error":
                    self._worker_failed(payload)

    def _worker_done(self, result: core.ConversionResult) -> None:
        self.worker = None
        self._set_busy(False)
        self._set_target(str(result.target.data_root), quiet=True)
        lines = []
        for item in result.installed:
            lines.append(
                f"{item.slot} / {core.slot_label(item.slot)} / {item.title} / {item.version}"
            )
        done = "转换完成。\n\n" + "\n".join(lines)
        if result.backup:
            done += f"\n\n备份：{result.backup}"
        done += (
            "\n\n启动（或重启）模拟器，从加载菜单手动选择刚写入的存档。\n"
            "如果旧的自动存档还在，“继续”可能读到旧进度，请手动选择。"
        )
        messagebox.showinfo("完成", done, parent=self.root)

    def _worker_failed(self, exc: Exception) -> None:
        self.worker = None
        self._set_busy(False)
        self._log(f"失败：{exc}")
        messagebox.showerror("转换失败", str(exc), parent=self.root)


def main() -> None:
    if "--cli" in sys.argv:
        sys.exit(run_cli(sys.argv[1:]))
    root = tk.Tk()
    ConverterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
