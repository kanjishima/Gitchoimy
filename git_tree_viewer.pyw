"""Git Tree Viewer — git 履歴を「下から上に育つ木」として表示。ブックマークで複数リポを切替。"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
from tkinter import font as tkfont

CONFIG_PATH = Path.home() / ".git_tree_viewer.json"
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# 配色 — 乳白色ベース＋水色アクセント
BG = "#F8F4EC"            # 乳白色（キャンバス＆背景）
PANEL_BG = "#FFFFFF"      # ステータスバー
FG = "#2C2C2C"            # メイン文字
DIM_FG = "#8A857B"        # 補助文字（短hash 等）— 暖色寄りのグレー
TAB_BG = "#EDE7DA"        # 非アクティブタブ
TAB_ACTIVE_BG = "#FFFFFF" # アクティブタブ
TAB_ACTIVE_FG = "#0288D1" # アクティブタブ文字（水色アクセントは継続）
TAB_HOVER_BG = "#F2EDE3"
HEAD_OUTLINE = "#3E2723"  # HEAD コミット円の縁取り（暖色寄りのダークブラウン）

LANE_COLORS = [
    "#26C6DA",  # 1: cyan
    "#FFA726",  # 2: orange
    "#66BB6A",  # 3: green
    "#EF5350",  # 4: coral
    "#AB47BC",  # 5: purple
    "#FFCA28",  # 6: amber
    "#8D6E63",  # 7: brown
    "#EC407A",  # 8: pink
    "#78909C",  # 9: blue-grey
]

# レイアウト
ROW_H = 38
LANE_W = 28
LEFT_PAD = 28
TOP_PAD = 24
COMMIT_R = 7
TEXT_GAP = 18

DEFAULT_CONFIG = {
    "bookmarks": [],     # [{"path": str, "name": str}]
    "active_index": 0,
    "show_subjects": True,
}


@dataclass
class Commit:
    hash: str
    short: str
    parents: list[str]
    refs: list[str]
    subject: str
    lane: int = 0


# ---------- 設定の読み書き ----------

def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_CONFIG, bookmarks=[])

    # 旧形式（last_folder のみ）からの移行
    if "last_folder" in data and "bookmarks" not in data:
        last = data["last_folder"]
        bookmarks = []
        if last and Path(last).is_dir():
            bookmarks.append({"path": str(Path(last)), "name": Path(last).name or last})
        return {"bookmarks": bookmarks, "active_index": 0, "show_subjects": True}

    cfg = dict(DEFAULT_CONFIG, bookmarks=[])
    cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    cfg["bookmarks"] = [
        b for b in cfg["bookmarks"]
        if isinstance(b, dict) and "path" in b
    ]
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


# ---------- git 実行 ----------

def run_git(folder: str, args: list[str]) -> tuple[bool, str]:
    try:
        r = subprocess.run(
            ["git", "-C", folder, *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        return False, "git コマンドが見つかりません。Git for Windows をインストールしてください。"
    if r.returncode != 0:
        return False, (r.stderr or "git の実行に失敗しました。").strip()
    return True, r.stdout


def parse_commits(folder: str) -> tuple[bool, list[Commit] | str]:
    ok, out = run_git(folder, [
        "log", "--all", "--reflog",
        "--pretty=format:%H|%P|%D|%s",
        "--topo-order",
    ])
    if not ok:
        ok, out = run_git(folder, [
            "log", "--all",
            "--pretty=format:%H|%P|%D|%s",
            "--topo-order",
        ])
        if not ok:
            return False, out

    seen: set[str] = set()
    commits: list[Commit] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 3)
        if len(parts) < 4:
            continue
        h, ps, refs_str, subj = parts
        if h in seen:
            continue
        seen.add(h)
        parents = ps.split() if ps.strip() else []
        refs = [r.strip() for r in refs_str.split(",") if r.strip()] if refs_str.strip() else []
        commits.append(Commit(hash=h, short=h[:7], parents=parents, refs=refs, subject=subj))
    return True, commits


def assign_lanes(commits: list[Commit]) -> None:
    """新しい→古い順に走査するgreedyレーン割当。"""
    active: list[str | None] = []
    for c in commits:
        wanting = [i for i, h in enumerate(active) if h == c.hash]
        if wanting:
            my_lane = wanting[0]
            for i in wanting[1:]:
                active[i] = None
        else:
            free = next((i for i, h in enumerate(active) if h is None), None)
            if free is None:
                free = len(active)
                active.append(None)
            my_lane = free
        c.lane = my_lane
        if c.parents:
            active[my_lane] = c.parents[0]
            for p in c.parents[1:]:
                free = next((i for i, h in enumerate(active) if h is None), None)
                if free is None:
                    active.append(p)
                else:
                    active[free] = p
        else:
            active[my_lane] = None


def ref_style(ref: str, lane_color: str) -> tuple[str, str, str]:
    """ref名から(表示文字, 背景色, 文字色)を返す。"""
    if ref.startswith("HEAD -> "):
        return ref.replace("HEAD -> ", "→ "), "#EF5350", "#FFFFFF"
    if ref == "HEAD":
        return "HEAD", "#EF5350", "#FFFFFF"
    if ref.startswith("tag: "):
        return ref[5:], "#FFCA28", "#3E2723"
    if "origin/" in ref or ref.startswith("refs/remotes"):
        return ref, "#66BB6A", "#FFFFFF"
    if ref == "refs/stash" or "stash" in ref:
        return "stash", "#AB47BC", "#FFFFFF"
    if ref.startswith("claude/"):
        return ref, "#90A4AE", "#FFFFFF"
    return ref, lane_color, "#FFFFFF"


# ---------- タブウィジェット ----------

class TabRow(tk.Frame):
    """ブックマークを並べるタブ行。"""

    def __init__(self, parent, app: "App") -> None:
        super().__init__(parent, bg=BG)
        self.app = app

    def render(self) -> None:
        for w in self.winfo_children():
            w.destroy()

        bookmarks = self.app.config["bookmarks"]
        active = self.app.config["active_index"]

        for i, bm in enumerate(bookmarks):
            self._make_tab(bm["name"], i, i == active)

        plus = tk.Label(
            self, text="  +  ", bg=TAB_BG, fg=DIM_FG,
            padx=8, pady=4, font=("Yu Gothic UI", 10, "bold"),
            cursor="hand2",
        )
        plus.pack(side="left", padx=(2, 0))
        plus.bind("<Button-1>", lambda e: self.app.on_add_bookmark())
        plus.bind("<Enter>", lambda e: plus.configure(bg=TAB_HOVER_BG))
        plus.bind("<Leave>", lambda e: plus.configure(bg=TAB_BG))

    def _make_tab(self, name: str, idx: int, active: bool) -> None:
        bg = TAB_ACTIVE_BG if active else TAB_BG
        fg = TAB_ACTIVE_FG if active else FG
        tab = tk.Frame(self, bg=bg)
        tab.pack(side="left", padx=(0, 2))

        name_lbl = tk.Label(
            tab, text=name, bg=bg, fg=fg,
            padx=12, pady=5, font=("Yu Gothic UI", 10),
            cursor="hand2",
        )
        name_lbl.pack(side="left")
        name_lbl.bind("<Button-1>", lambda e, i=idx: self.app.switch_to(i))

        close = tk.Label(
            tab, text="×", bg=bg, fg=fg,
            padx=6, pady=5, font=("Yu Gothic UI", 10, "bold"),
            cursor="hand2",
        )
        close.pack(side="left")
        close.bind("<Button-1>", lambda e, i=idx: self.app.on_close_bookmark(i))

        if not active:
            for w in (tab, name_lbl, close):
                w.bind("<Enter>", lambda e, t=tab, n=name_lbl, c=close: self._hover(t, n, c, True))
                w.bind("<Leave>", lambda e, t=tab, n=name_lbl, c=close: self._hover(t, n, c, False))

    def _hover(self, tab, name_lbl, close, on: bool) -> None:
        bg = TAB_HOVER_BG if on else TAB_BG
        tab.configure(bg=bg)
        name_lbl.configure(bg=bg)
        close.configure(bg=bg)


# ---------- メインアプリ ----------

class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Git Tree Viewer")
        self.geometry("860x660")
        self.minsize(260, 220)
        self.configure(bg=BG)

        self.config = load_config()
        self.commits: list[Commit] = []
        self.current_path: str | None = None

        self.status_var = tk.StringVar(value="")
        self._toast_after_id: str | None = None

        self._build_widgets()
        self.tab_row.render()

        # 起動時の自動ロード
        bookmarks = self.config["bookmarks"]
        if bookmarks:
            idx = max(0, min(self.config["active_index"], len(bookmarks) - 1))
            self.config["active_index"] = idx
            self._load_active()
        else:
            self._show_placeholder()

    # ---- 構築 ----

    def _build_widgets(self) -> None:
        self.tab_row = TabRow(self, self)
        self.tab_row.pack(side="top", fill="x", padx=8, pady=(6, 0))

        toolbar = tk.Frame(self, bg=BG, padx=8, pady=4)
        toolbar.pack(side="top", fill="x")

        tk.Button(toolbar, text="更新", command=self.on_refresh).pack(side="left")
        self.subj_btn = tk.Button(
            toolbar, text=self._subj_btn_label(), command=self.toggle_subjects, width=10,
        )
        self.subj_btn.pack(side="left", padx=(6, 0))
        self.path_lbl = tk.Label(
            toolbar, text="", anchor="w", bg=BG, fg=DIM_FG,
        )
        self.path_lbl.pack(side="left", fill="x", expand=True, padx=(12, 0))

        body = tk.Frame(self, bg=BG)
        body.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 4))
        self.canvas = tk.Canvas(body, bg=BG, highlightthickness=0)
        yscroll = tk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        xscroll = tk.Scrollbar(body, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        self.canvas.bind("<MouseWheel>",
                         lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))
        self.canvas.bind("<Shift-MouseWheel>",
                         lambda e: self.canvas.xview_scroll(int(-e.delta / 120), "units"))

        self.mono = tkfont.Font(family="Consolas", size=10)
        self.subj_font = tkfont.Font(family="Yu Gothic UI", size=10)
        self.ref_font = tkfont.Font(family="Yu Gothic UI", size=9, weight="bold")

        tk.Label(
            self, textvariable=self.status_var, anchor="w", padx=8, pady=3,
            bg=PANEL_BG, fg=DIM_FG, font=("Yu Gothic UI", 9),
        ).pack(side="bottom", fill="x")

    def _subj_btn_label(self) -> str:
        return "💬 件名 ON" if self.config["show_subjects"] else "💬 件名 OFF"

    # ---- ブックマーク操作 ----

    def on_add_bookmark(self) -> None:
        folder = filedialog.askdirectory(title="git リポジトリのフォルダを選択")
        if not folder:
            return
        folder = str(Path(folder))
        name = Path(folder).name or folder
        self.config["bookmarks"].append({"path": folder, "name": name})
        self.config["active_index"] = len(self.config["bookmarks"]) - 1
        save_config(self.config)
        self.tab_row.render()
        self._load_active()

    def on_close_bookmark(self, idx: int) -> None:
        del self.config["bookmarks"][idx]
        if not self.config["bookmarks"]:
            self.config["active_index"] = 0
            save_config(self.config)
            self.tab_row.render()
            self._show_placeholder()
            return
        if self.config["active_index"] >= len(self.config["bookmarks"]):
            self.config["active_index"] = len(self.config["bookmarks"]) - 1
        elif self.config["active_index"] > idx:
            self.config["active_index"] -= 1
        save_config(self.config)
        self.tab_row.render()
        self._load_active()

    def switch_to(self, idx: int) -> None:
        if idx == self.config["active_index"]:
            return
        self.config["active_index"] = idx
        save_config(self.config)
        self.tab_row.render()
        self._load_active()

    def _load_active(self) -> None:
        bm = self.config["bookmarks"][self.config["active_index"]]
        self.load_folder(bm["path"])

    # ---- 表示制御 ----

    def on_refresh(self) -> None:
        if self.current_path:
            self.load_folder(self.current_path)

    def toggle_subjects(self) -> None:
        self.config["show_subjects"] = not self.config["show_subjects"]
        save_config(self.config)
        self.subj_btn.config(text=self._subj_btn_label())
        self._draw_tree()

    def load_folder(self, folder: str) -> None:
        folder = str(Path(folder))
        self.current_path = folder
        self.path_lbl.configure(text=folder)
        self.title(f"Git Tree — {Path(folder).name}")

        ok, result = parse_commits(folder)
        if not ok:
            self._show_error(str(result))
            return

        self.commits = result  # type: ignore[assignment]
        assign_lanes(self.commits)
        self._draw_tree()

        ok_wt, wt_out = run_git(folder, ["worktree", "list"])
        wt_count = len(wt_out.strip().splitlines()) if ok_wt else 0
        ok_br, br_out = run_git(folder, ["branch", "--list"])
        br_count = len(br_out.strip().splitlines()) if ok_br else 0
        self._set_status_default(
            f"{len(self.commits)} コミット / {br_count} ブランチ / worktree {wt_count} 個"
        )

    # ---- 描画 ----

    def _show_placeholder(self) -> None:
        self.canvas.delete("all")
        self.canvas.create_text(
            30, 30, anchor="nw", fill=DIM_FG, font=self.subj_font,
            text="左上の [+] からフォルダをブックマークに追加してください。",
        )
        self.canvas.configure(scrollregion=(0, 0, 600, 100))
        self.path_lbl.configure(text="")
        self.title("Git Tree Viewer")
        self._set_status_default("")

    def _show_error(self, msg: str) -> None:
        self.canvas.delete("all")
        self.canvas.create_text(
            20, 20, text=f"[エラー] {msg}", anchor="nw",
            fill="#E57373", font=self.subj_font,
        )
        self.canvas.configure(scrollregion=(0, 0, 600, 100))
        self._set_status_default("")

    def _draw_tree(self) -> None:
        self.canvas.delete("all")
        if not self.commits:
            self.canvas.create_text(
                20, 20, text="(コミットがありません)", anchor="nw",
                fill=DIM_FG, font=self.subj_font,
            )
            self.canvas.configure(scrollregion=(0, 0, 600, 100))
            return

        n = len(self.commits)
        max_lane = max((c.lane for c in self.commits), default=0)
        pos: dict[str, tuple[int, int]] = {}
        for i, c in enumerate(self.commits):
            x = LEFT_PAD + c.lane * LANE_W
            y = TOP_PAD + (n - 1 - i) * ROW_H  # 古い→画面下、新しい→画面上
            pos[c.hash] = (x, y)

        # 親エッジ（先に描く）
        for c in self.commits:
            cx, cy = pos[c.hash]
            color = LANE_COLORS[c.lane % len(LANE_COLORS)]
            for p_hash in c.parents:
                if p_hash not in pos:
                    continue
                px, py = pos[p_hash]
                if cx == px:
                    self.canvas.create_line(cx, cy, px, py, fill=color, width=2.5)
                else:
                    self.canvas.create_line(
                        cx, cy,
                        cx, cy + (py - cy) * 0.45,
                        px, cy + (py - cy) * 0.55,
                        px, py,
                        fill=color, width=2.5, smooth=1,
                    )

        # コミット円
        for c in self.commits:
            x, y = pos[c.hash]
            color = LANE_COLORS[c.lane % len(LANE_COLORS)]
            is_head = any(r == "HEAD" or r.startswith("HEAD -> ") for r in c.refs)
            r_out = COMMIT_R + (2 if is_head else 0)
            outline = HEAD_OUTLINE if is_head else BG
            circle = self.canvas.create_oval(
                x - r_out, y - r_out, x + r_out, y + r_out,
                fill=color, outline=outline, width=2 if is_head else 1,
            )
            self._bind_commit(circle, c)

        # 右側のテキスト
        text_x = LEFT_PAD + (max_lane + 1) * LANE_W + TEXT_GAP
        show_subj = self.config["show_subjects"]
        for c in self.commits:
            _, y = pos[c.hash]
            lane_color = LANE_COLORS[c.lane % len(LANE_COLORS)]
            hash_item = self.canvas.create_text(
                text_x, y, text=c.short, anchor="w",
                fill=DIM_FG, font=self.mono,
            )
            self._bind_commit(hash_item, c)
            if show_subj:
                xx = text_x + self.mono.measure("0000000") + 8
                for ref in c.refs:
                    if not ref:
                        continue
                    xx = self._draw_ref_pill(xx, y, ref, lane_color, c)
                subj_item = self.canvas.create_text(
                    xx + 4, y, text=c.subject, anchor="w",
                    fill=FG, font=self.subj_font,
                )
                self._bind_commit(subj_item, c)

        bbox = self.canvas.bbox("all")
        if bbox:
            x1, y1, x2, y2 = bbox
            self.canvas.configure(
                scrollregion=(0, 0, max(x2 + 20, 860), max(y2 + 20, 600))
            )
            self.canvas.yview_moveto(0)

    def _draw_ref_pill(self, x: int, y: int, ref: str, lane_color: str, c: Commit) -> int:
        display, bg, fg = ref_style(ref, lane_color)
        text_w = self.ref_font.measure(display)
        pad = 6
        x1, x2 = x, x + text_w + pad * 2
        rect = self.canvas.create_rectangle(
            x1, y - 10, x2, y + 10, fill=bg, outline="",
        )
        txt = self.canvas.create_text(
            x1 + pad, y, text=display, anchor="w", fill=fg, font=self.ref_font,
        )
        self._bind_commit(rect, c)
        self._bind_commit(txt, c)
        return x2 + 4

    def _bind_commit(self, item: int, c: Commit) -> None:
        self.canvas.tag_bind(item, "<Button-1>", lambda e, h=c.hash, s=c.subject: self._on_commit_click(h, s))
        self.canvas.tag_bind(item, "<Enter>", lambda e: self.canvas.configure(cursor="hand2"))
        self.canvas.tag_bind(item, "<Leave>", lambda e: self.canvas.configure(cursor=""))

    def _on_commit_click(self, full_hash: str, subject: str) -> None:
        short = full_hash[:7]
        self.clipboard_clear()
        self.clipboard_append(short)
        self.update()  # クリップボードへ書き出し確定
        self._toast(f"コピー: {short}  /  {subject}")

    # ---- ステータスバー / トースト ----

    def _set_status_default(self, text: str) -> None:
        self._status_default = text
        self.status_var.set(text)

    def _toast(self, msg: str) -> None:
        self.status_var.set(msg)
        if self._toast_after_id is not None:
            try:
                self.after_cancel(self._toast_after_id)
            except tk.TclError:
                pass
        self._toast_after_id = self.after(
            2500, lambda: self.status_var.set(getattr(self, "_status_default", ""))
        )


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
