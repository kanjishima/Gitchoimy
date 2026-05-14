"""Gitchoimy — git 履歴を「下から上に育つ木」として表示するかわいいビューア。"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
from tkinter import font as tkfont

CONFIG_PATH = Path.home() / ".gitchoimy.json"
LEGACY_CONFIG_PATH = Path.home() / ".git_tree_viewer.json"
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# 配色 — 乳白色ベース＋水色アクセント
BG = "#F8F4EC"            # 乳白色（キャンバス＆背景）
PANEL_BG = "#FFFFFF"      # ステータスバー
FG = "#2C2C2C"            # メイン文字
DIM_FG = "#8A857B"        # 補助文字（短hash 等）— 暖色寄りのグレー
TAB_BG = "#EDE7DA"        # 非アクティブタブ
TAB_ACTIVE_BG = "#E1F5FE" # アクティブタブ — 淡い水色（一目でわかる）
TAB_ACTIVE_FG = "#0277BD" # アクティブタブ文字
TAB_HOVER_BG = "#F2EDE3"
BTN_BG = "#FFFFFF"        # ボタン既定背景
BTN_BORDER = "#D8D2C5"    # ボタン枠線
BTN_HOVER_BG = "#F2EDE3"  # ボタン hover
BTN_PRESS_BG = "#E0DACC"  # ボタン押下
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

# タブのレイアウト
TAB_H = 28
TAB_CORNER_R = 16
TAB_PAD_X = 16

# ボタンのレイアウト（ピル型）
BTN_PAD_X = 16
BTN_PAD_Y = 6

DISPLAY_MODES = ("all", "subject", "id")
DISPLAY_LABELS = {
    "all": "全表示",
    "subject": "コメントのみ",
    "id": "ID のみ",
}

DEFAULT_CONFIG = {
    "bookmarks": [],     # [{"path": str, "name": str}]
    "active_index": 0,
    "display_mode": "all",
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
    # 新パスを優先、無ければ旧パスから移行
    source = CONFIG_PATH if CONFIG_PATH.exists() else LEGACY_CONFIG_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_CONFIG, bookmarks=[])

    cfg = dict(DEFAULT_CONFIG, bookmarks=[])

    # 旧形式（last_folder のみ）からの移行
    if "last_folder" in data and "bookmarks" not in data:
        last = data["last_folder"]
        if last and Path(last).is_dir():
            cfg["bookmarks"] = [{"path": str(Path(last)), "name": Path(last).name or last}]
        return cfg

    cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})

    # 旧 show_subjects(bool) → display_mode(str) への移行
    if "show_subjects" in data and "display_mode" not in data:
        cfg["display_mode"] = "all" if data["show_subjects"] else "id"
    if cfg["display_mode"] not in DISPLAY_MODES:
        cfg["display_mode"] = "all"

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


# ---------- アプリアイコン ----------

def make_app_icon() -> tk.PhotoImage:
    """64x64 のかわいいマスコットアイコンを動的生成。"""
    W = H = 64
    bg = BG

    HEAD = "#4FC3F7"
    HEAD_OUT = "#0288D1"
    BRANCH = "#6D4C41"
    LEAF = "#81C784"
    LEAF_D = "#388E3C"
    EYE = "#263238"
    CHEEK = "#FFAB91"
    HIGHLIGHT = "#FFFFFF"

    px = [[bg] * W for _ in range(H)]

    def fill_circle(cx: int, cy: int, r: int, color: str) -> None:
        rr = r * r
        for dy in range(-r, r + 1):
            yy = cy + dy
            if not (0 <= yy < H):
                continue
            half = int((rr - dy * dy) ** 0.5)
            for dx in range(-half, half + 1):
                xx = cx + dx
                if 0 <= xx < W:
                    px[yy][xx] = color

    def fill_rect(x1: int, y1: int, x2: int, y2: int, color: str) -> None:
        for y in range(max(0, y1), min(H, y2)):
            for x in range(max(0, x1), min(W, x2)):
                px[y][x] = color

    # 枝（頭の上から伸びる小さな幹）
    fill_rect(23, 11, 26, 21, BRANCH)
    fill_rect(38, 11, 41, 21, BRANCH)

    # 葉
    fill_circle(18, 11, 5, LEAF)
    fill_circle(31, 6, 6, LEAF)
    fill_circle(46, 11, 5, LEAF)
    fill_circle(20, 13, 2, LEAF_D)
    fill_circle(33, 8, 2, LEAF_D)
    fill_circle(48, 13, 2, LEAF_D)

    # 顔本体（外縁 → 塗り）
    cx, cy, r = 32, 40, 21
    fill_circle(cx, cy, r + 1, HEAD_OUT)
    fill_circle(cx, cy, r, HEAD)

    # ほっぺ
    fill_circle(18, 44, 3, CHEEK)
    fill_circle(46, 44, 3, CHEEK)

    # 目
    for ex in (24, 40):
        fill_circle(ex, 38, 3, EYE)
        # キラッとハイライト
        px[36][ex - 1] = HIGHLIGHT
        px[37][ex - 1] = HIGHLIGHT

    # 口（にっこり弧）
    smile = [
        (28, 47), (29, 48), (30, 49), (31, 49), (32, 49),
        (33, 49), (34, 49), (35, 48), (36, 47),
    ]
    for x, y in smile:
        if 0 <= y < H and 0 <= x < W:
            px[y][x] = EYE

    img = tk.PhotoImage(width=W, height=H)
    img.put(" ".join("{" + " ".join(row) + "}" for row in px))
    return img


# ---------- 角丸タブ ----------

class RoundedTab(tk.Canvas):
    """上 2 角を丸めたタブ。Canvas で描画し、左クリック / 右クリックを受ける。"""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        active: bool,
        font: tkfont.Font,
        on_click,
        on_right_click=None,
    ) -> None:
        self._text = text
        self._active = active
        self._font = font
        self._on_click = on_click
        self._on_right_click = on_right_click

        text_w = font.measure(text)
        self._tab_w = text_w + TAB_PAD_X * 2
        self._tab_h = TAB_H

        super().__init__(
            parent,
            width=self._tab_w,
            height=self._tab_h,
            bg=BG,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )

        self._shape_id: int | None = None
        self._render()

        self.bind("<Button-1>", lambda e: self._on_click())
        if on_right_click is not None:
            self.bind("<Button-3>", lambda e: self._on_right_click(e))
        if not active:
            self.bind("<Enter>", lambda e: self._set_fill(TAB_HOVER_BG))
            self.bind("<Leave>", lambda e: self._set_fill(TAB_BG))

    def _shape_points(self) -> list[float]:
        """smooth=True 用の頂点列。上 2 角は曲線、下 2 角は二重点で直角に。"""
        w, h, r = self._tab_w, self._tab_h, TAB_CORNER_R
        return [
            0, h,
            0, h,
            0, r,
            0, 0,
            r, 0,
            w - r, 0,
            w, 0,
            w, r,
            w, h,
            w, h,
        ]

    def _render(self) -> None:
        bg = TAB_ACTIVE_BG if self._active else TAB_BG
        fg = TAB_ACTIVE_FG if self._active else FG
        self._shape_id = self.create_polygon(
            self._shape_points(),
            fill=bg, outline="", smooth=True, splinesteps=24,
        )
        self.create_text(
            self._tab_w / 2, self._tab_h / 2 + 1,
            text=self._text, fill=fg, font=self._font,
        )

    def _set_fill(self, color: str) -> None:
        if self._shape_id is not None:
            self.itemconfigure(self._shape_id, fill=color)


# ---------- タブ行 ----------

class TabRow(tk.Frame):
    """ブックマークを並べるタブ行。"""

    def __init__(self, parent, app: "App") -> None:
        super().__init__(parent, bg=BG)
        self.app = app
        self._tab_font = tkfont.Font(family="Yu Gothic UI", size=10)
        self._plus_font = tkfont.Font(family="Yu Gothic UI", size=11, weight="bold")

    def render(self) -> None:
        for w in self.winfo_children():
            w.destroy()

        bookmarks = self.app.config["bookmarks"]
        active = self.app.config["active_index"]

        for i, bm in enumerate(bookmarks):
            tab = RoundedTab(
                self,
                text=bm["name"],
                active=(i == active),
                font=self._tab_font,
                on_click=(lambda idx=i: self.app.switch_to(idx)),
                on_right_click=(lambda e, idx=i: self.app.show_tab_menu(idx, e)),
            )
            tab.pack(side="left", padx=(0, 2))

        plus = RoundedTab(
            self,
            text="  +  ",
            active=False,
            font=self._plus_font,
            on_click=self.app.on_add_bookmark,
        )
        plus.pack(side="left", padx=(2, 0))


# ---------- 自前ボタン（ピル型） ----------

class RoundedButton(tk.Canvas):
    """tk.Button の代替。Canvas 描画でピル型の角丸ボタン。"""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command,
        font: tkfont.Font | None = None,
        min_text_w: int | None = None,
    ) -> None:
        self._text = text
        self._command = command
        self._font = font or tkfont.Font(family="Yu Gothic UI", size=10)

        text_w = self._font.measure(text)
        if min_text_w is not None:
            text_w = max(text_w, min_text_w)
        self._btn_w = text_w + BTN_PAD_X * 2
        self._btn_h = self._font.metrics("linespace") + BTN_PAD_Y * 2

        super().__init__(
            parent,
            width=self._btn_w,
            height=self._btn_h,
            bg=BG,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )

        self._shape_id: int | None = None
        self._text_id: int | None = None
        self._render()

        self.bind("<Enter>", lambda e: self._set_fill(BTN_HOVER_BG))
        self.bind("<Leave>", lambda e: self._set_fill(BTN_BG))
        self.bind("<ButtonPress-1>", lambda e: self._set_fill(BTN_PRESS_BG))
        self.bind("<ButtonRelease-1>", self._on_release)

    def _shape_points(self) -> list[float]:
        w, h = self._btn_w, self._btn_h
        r = min(h // 2, w // 2)
        return [
            r, 0,
            w - r, 0,
            w, 0,
            w, r,
            w, h - r,
            w, h,
            w - r, h,
            r, h,
            0, h,
            0, h - r,
            0, r,
            0, 0,
        ]

    def _render(self) -> None:
        self._shape_id = self.create_polygon(
            self._shape_points(),
            fill=BTN_BG, outline=BTN_BORDER,
            smooth=True, splinesteps=32, width=1,
        )
        self._text_id = self.create_text(
            self._btn_w / 2, self._btn_h / 2 + 1,
            text=self._text, fill=FG, font=self._font,
        )

    def _set_fill(self, color: str) -> None:
        if self._shape_id is not None:
            self.itemconfigure(self._shape_id, fill=color)

    def _on_release(self, e) -> None:
        in_widget = 0 <= e.x < self._btn_w and 0 <= e.y < self._btn_h
        self._set_fill(BTN_HOVER_BG if in_widget else BTN_BG)
        if in_widget and self._command is not None:
            self._command()

    def set_text(self, text: str) -> None:
        self._text = text
        if self._text_id is not None:
            self.itemconfigure(self._text_id, text=text)


# ---------- メインアプリ ----------

class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Gitchoimy")
        try:
            self._icon_img = make_app_icon()
            self.iconphoto(True, self._icon_img)
        except tk.TclError:
            pass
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

        btn_font = tkfont.Font(family="Yu Gothic UI", size=10)
        max_disp_w = max(btn_font.measure(lbl) for lbl in DISPLAY_LABELS.values())

        RoundedButton(
            toolbar, text="更新", command=self.on_refresh, font=btn_font,
        ).pack(side="left")
        self.disp_btn = RoundedButton(
            toolbar, text=self._display_btn_label(),
            command=self.toggle_display_mode, font=btn_font,
            min_text_w=max_disp_w,
        )
        self.disp_btn.pack(side="left", padx=(6, 0))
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

    def _display_btn_label(self) -> str:
        return DISPLAY_LABELS[self.config["display_mode"]]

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

    # ---- タブ右クリックメニュー ----

    def show_tab_menu(self, idx: int, event) -> None:
        bookmarks = self.config["bookmarks"]
        if idx < 0 or idx >= len(bookmarks):
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="名前を変更…", command=lambda: self.on_rename_bookmark(idx))
        menu.add_command(label="エクスプローラーで開く", command=lambda: self.on_open_in_explorer(idx))
        menu.add_command(label="パスをコピー", command=lambda: self.on_copy_path(idx))
        menu.add_separator()
        menu.add_command(
            label="← 左へ移動",
            command=lambda: self.on_move_bookmark(idx, -1),
            state=("normal" if idx > 0 else "disabled"),
        )
        menu.add_command(
            label="右へ移動 →",
            command=lambda: self.on_move_bookmark(idx, +1),
            state=("normal" if idx < len(bookmarks) - 1 else "disabled"),
        )
        menu.add_separator()
        menu.add_command(label="閉じる", command=lambda: self.on_close_bookmark(idx))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def on_rename_bookmark(self, idx: int) -> None:
        current = self.config["bookmarks"][idx]["name"]

        dlg = tk.Toplevel(self)
        dlg.title("タブ名の変更")
        dlg.configure(bg=BG)
        dlg.transient(self)
        dlg.resizable(False, False)

        tk.Label(
            dlg, text="新しい名前:", bg=BG, fg=FG, padx=12, pady=(12, 4),
            font=("Yu Gothic UI", 10),
        ).pack(anchor="w")

        var = tk.StringVar(value=current)
        entry = tk.Entry(
            dlg, textvariable=var, width=30,
            font=("Yu Gothic UI", 10), relief="solid", bd=1,
        )
        entry.pack(padx=12, pady=(0, 8), fill="x")
        entry.selection_range(0, "end")
        entry.focus_set()

        btns = tk.Frame(dlg, bg=BG)
        btns.pack(fill="x", padx=12, pady=(0, 12))

        def commit() -> None:
            name = var.get().strip()
            if name:
                self.config["bookmarks"][idx]["name"] = name
                save_config(self.config)
                self.tab_row.render()
            dlg.destroy()

        def cancel() -> None:
            dlg.destroy()

        RoundedButton(btns, text="OK", command=commit).pack(side="right")
        RoundedButton(btns, text="キャンセル", command=cancel).pack(side="right", padx=(0, 6))

        dlg.bind("<Return>", lambda e: commit())
        dlg.bind("<Escape>", lambda e: cancel())

        dlg.update_idletasks()
        dw = dlg.winfo_reqwidth()
        px = self.winfo_rootx() + (self.winfo_width() - dw) // 2
        py = self.winfo_rooty() + 80
        dlg.geometry(f"+{max(px, 0)}+{max(py, 0)}")
        dlg.grab_set()

    def on_open_in_explorer(self, idx: int) -> None:
        path = self.config["bookmarks"][idx]["path"]
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", path])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except OSError as e:
            self._toast(f"開けませんでした: {e}")

    def on_copy_path(self, idx: int) -> None:
        path = self.config["bookmarks"][idx]["path"]
        self.clipboard_clear()
        self.clipboard_append(path)
        self.update()
        self._toast(f"パスをコピー: {path}")

    def on_move_bookmark(self, idx: int, direction: int) -> None:
        bookmarks = self.config["bookmarks"]
        j = idx + direction
        if j < 0 or j >= len(bookmarks):
            return
        bookmarks[idx], bookmarks[j] = bookmarks[j], bookmarks[idx]
        active = self.config["active_index"]
        if active == idx:
            self.config["active_index"] = j
        elif active == j:
            self.config["active_index"] = idx
        save_config(self.config)
        self.tab_row.render()

    # ---- 表示制御 ----

    def on_refresh(self) -> None:
        if self.current_path:
            self.load_folder(self.current_path)

    def toggle_display_mode(self) -> None:
        cur = self.config["display_mode"]
        try:
            i = DISPLAY_MODES.index(cur)
        except ValueError:
            i = 0
        self.config["display_mode"] = DISPLAY_MODES[(i + 1) % len(DISPLAY_MODES)]
        save_config(self.config)
        self.disp_btn.set_text(self._display_btn_label())
        self._draw_tree()

    def load_folder(self, folder: str) -> None:
        folder = str(Path(folder))
        self.current_path = folder
        self.path_lbl.configure(text=folder)
        self.title(f"Gitchoimy — {Path(folder).name}")

        ok, result = parse_commits(folder)
        if not ok:
            self._show_error(str(result))
            return

        self.commits = result  # type: ignore[assignment]
        assign_lanes(self.commits)
        self._draw_tree()
        # 新しいフォルダを開いた直後は最新コミット（一番下）を表示
        self.canvas.yview_moveto(1.0)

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
        self.title("Gitchoimy")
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
            y = TOP_PAD + (n - 1 - i) * ROW_H  # 古い→画面上、新しい→画面下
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

        # 右側のテキスト — display_mode で内容を切替
        text_x = LEFT_PAD + (max_lane + 1) * LANE_W + TEXT_GAP
        mode = self.config["display_mode"]
        for c in self.commits:
            _, y = pos[c.hash]
            lane_color = LANE_COLORS[c.lane % len(LANE_COLORS)]
            xx = text_x
            if mode in ("all", "id"):
                hash_item = self.canvas.create_text(
                    xx, y, text=c.short, anchor="w",
                    fill=DIM_FG, font=self.mono,
                )
                self._bind_commit(hash_item, c)
                xx += self.mono.measure("0000000") + 8
            if mode == "all":
                for ref in c.refs:
                    if not ref:
                        continue
                    xx = self._draw_ref_pill(xx, y, ref, lane_color, c)
            if mode in ("all", "subject"):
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
