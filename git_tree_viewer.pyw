"""Git Tree Viewer — フォルダを選んで git の履歴を「下から上に育つ木」として表示する。"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tkinter import Tk, Frame, Button, Label, Canvas, Scrollbar, StringVar, filedialog
from tkinter import font as tkfont

CONFIG_PATH = Path.home() / ".git_tree_viewer.json"
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# 配色
BG = "#1e1e1e"
FG = "#e6e6e6"
DIM_FG = "#9aa0a6"
LANE_COLORS = [
    "#4FC3F7",  # cyan — 多くの場合 main
    "#FFB74D",  # orange
    "#81C784",  # green
    "#E57373",  # red
    "#BA68C8",  # purple
    "#FFD54F",  # yellow
    "#A1887F",  # brown
    "#F06292",  # pink
    "#90A4AE",  # gray
]

# レイアウト
ROW_H = 38
LANE_W = 28
LEFT_PAD = 28
TOP_PAD = 24
COMMIT_R = 7
TEXT_GAP = 18


@dataclass
class Commit:
    hash: str
    short: str
    parents: list[str]
    refs: list[str]
    subject: str
    lane: int = 0


def load_last_folder() -> str | None:
    try:
        d = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        f = d.get("last_folder")
        if f and Path(f).is_dir():
            return f
    except (OSError, json.JSONDecodeError):
        pass
    return None


def save_last_folder(folder: str) -> None:
    try:
        CONFIG_PATH.write_text(
            json.dumps({"last_folder": folder}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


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
        # フォールバック（古い git だと --reflog が無効な場合があるため）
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
    """Greedy lane assignment over a newest-first topo-ordered list."""
    active: list[str | None] = []  # lane index -> hash this lane is waiting to draw next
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
    """Returns (display_text, bg, fg)."""
    if ref.startswith("HEAD -> "):
        return ref.replace("HEAD -> ", "→ "), "#E57373", "#fff"
    if ref == "HEAD":
        return "HEAD", "#E57373", "#fff"
    if ref.startswith("tag: "):
        return ref[5:], "#FFD54F", "#1e1e1e"
    if "origin/" in ref or ref.startswith("refs/remotes"):
        return ref, "#66BB6A", "#0f1d12"
    if ref == "refs/stash" or "stash" in ref:
        return "stash", "#BA68C8", "#fff"
    if ref.startswith("claude/"):
        return ref, "#607D8B", "#fff"
    return ref, lane_color, "#1e1e1e"


class App(Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Git Tree Viewer")
        self.geometry("820x640")
        self.minsize(560, 360)
        self.configure(bg=BG)

        self.folder_var = StringVar(value="(フォルダ未選択)")
        self.status_var = StringVar(value="")
        self.commits: list[Commit] = []

        self._build_widgets()

        last = load_last_folder()
        if last:
            self.load_folder(last)

    def _build_widgets(self) -> None:
        top = Frame(self, bg=BG, padx=8, pady=6)
        top.pack(side="top", fill="x")
        Button(top, text="フォルダ選択...", command=self.on_select_folder).pack(side="left")
        Button(top, text="更新", command=self.on_refresh).pack(side="left", padx=(6, 12))
        Label(top, textvariable=self.folder_var, anchor="w",
              bg=BG, fg=DIM_FG).pack(side="left", fill="x", expand=True)

        body = Frame(self, bg=BG)
        body.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 4))

        self.canvas = Canvas(body, bg=BG, highlightthickness=0)
        yscroll = Scrollbar(body, orient="vertical", command=self.canvas.yview)
        xscroll = Scrollbar(body, orient="horizontal", command=self.canvas.xview)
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

        Label(self, textvariable=self.status_var, anchor="w", padx=8, pady=2,
              bg=BG, fg=DIM_FG).pack(side="bottom", fill="x")

    def on_select_folder(self) -> None:
        folder = filedialog.askdirectory(title="git リポジトリのフォルダを選択")
        if folder:
            self.load_folder(folder)

    def on_refresh(self) -> None:
        cur = self.folder_var.get()
        if cur and Path(cur).is_dir():
            self.load_folder(cur)

    def load_folder(self, folder: str) -> None:
        folder = str(Path(folder))
        self.folder_var.set(folder)
        self.title(f"Git Tree — {Path(folder).name}")

        ok, result = parse_commits(folder)
        if not ok:
            self._show_error(str(result))
            self.status_var.set("")
            return

        self.commits = result  # type: ignore[assignment]
        assign_lanes(self.commits)
        self._draw_tree()

        ok_wt, wt_out = run_git(folder, ["worktree", "list"])
        wt_count = len(wt_out.strip().splitlines()) if ok_wt else 0
        branches_ok, br_out = run_git(folder, ["branch", "--list"])
        br_count = len(br_out.strip().splitlines()) if branches_ok else 0
        self.status_var.set(
            f"{len(self.commits)} コミット / {br_count} ブランチ / worktree {wt_count} 個"
        )
        save_last_folder(folder)

    def _show_error(self, msg: str) -> None:
        self.canvas.delete("all")
        self.canvas.create_text(
            20, 20, text=f"[エラー] {msg}", anchor="nw",
            fill="#E57373", font=self.subj_font,
        )
        self.canvas.configure(scrollregion=(0, 0, 600, 100))

    def _draw_tree(self) -> None:
        self.canvas.delete("all")
        if not self.commits:
            self.canvas.create_text(
                20, 20, text="(コミットがありません)", anchor="nw",
                fill=DIM_FG, font=self.subj_font,
            )
            self.canvas.configure(scrollregion=(0, 0, 600, 100))
            return

        # 「下から上に育つ木」: 一番古いコミットを画面の下、最新を画面の上に配置。
        # commits は topo-order (newest first)。一番古い = index n-1 = 画面下。
        n = len(self.commits)
        max_lane = max((c.lane for c in self.commits), default=0)

        pos: dict[str, tuple[int, int]] = {}
        for i, c in enumerate(self.commits):
            x = LEFT_PAD + c.lane * LANE_W
            y = TOP_PAD + (n - 1 - i) * ROW_H  # 古いほど y が大きい (画面下)
            pos[c.hash] = (x, y)

        commit_by_hash = {c.hash: c for c in self.commits}

        # 枝（親へのエッジ）を先に描画
        for c in self.commits:
            cx, cy = pos[c.hash]
            for p_hash in c.parents:
                if p_hash not in pos:
                    continue
                px, py = pos[p_hash]
                # 線は「子の色」で。子から親 (= 下方向) へ伸びる枝として一貫させる
                color = LANE_COLORS[c.lane % len(LANE_COLORS)]
                if cx == px:
                    self.canvas.create_line(cx, cy, px, py, fill=color, width=2.5)
                else:
                    # 曲げて滑らかに繋ぐ (4点 smooth spline)
                    self.canvas.create_line(
                        cx, cy,
                        cx, cy + (py - cy) * 0.45,
                        px, cy + (py - cy) * 0.55,
                        px, py,
                        fill=color, width=2.5, smooth=1,
                    )

        # コミットノード (丸)
        for c in self.commits:
            x, y = pos[c.hash]
            color = LANE_COLORS[c.lane % len(LANE_COLORS)]
            is_head = any(r == "HEAD" or r.startswith("HEAD -> ") for r in c.refs)
            outline = "#fff" if is_head else BG
            self.canvas.create_oval(
                x - COMMIT_R, y - COMMIT_R, x + COMMIT_R, y + COMMIT_R,
                fill=color, outline=outline, width=2,
            )

        # 右側にコミット情報 (hash → refs → subject)
        text_x = LEFT_PAD + (max_lane + 1) * LANE_W + TEXT_GAP
        for c in self.commits:
            _, y = pos[c.hash]
            lane_color = LANE_COLORS[c.lane % len(LANE_COLORS)]
            self.canvas.create_text(
                text_x, y, text=c.short, anchor="w",
                fill=DIM_FG, font=self.mono,
            )
            xx = text_x + self.mono.measure("0000000") + 8
            for ref in c.refs:
                if not ref:
                    continue
                xx = self._draw_ref_pill(xx, y, ref, lane_color)
            self.canvas.create_text(
                xx + 4, y, text=c.subject, anchor="w",
                fill=FG, font=self.subj_font,
            )

        bbox = self.canvas.bbox("all")
        if bbox:
            x1, y1, x2, y2 = bbox
            self.canvas.configure(
                scrollregion=(0, 0, max(x2 + 20, 820), max(y2 + 20, 640))
            )
            # 最新コミット（画面上端）を表示
            self.canvas.yview_moveto(0)

    def _draw_ref_pill(self, x: int, y: int, ref: str, lane_color: str) -> int:
        display, bg, fg = ref_style(ref, lane_color)
        text_w = self.ref_font.measure(display)
        pad = 6
        x1, x2 = x, x + text_w + pad * 2
        self.canvas.create_rectangle(x1, y - 10, x2, y + 10, fill=bg, outline="")
        self.canvas.create_text(
            x1 + pad, y, text=display, anchor="w", fill=fg, font=self.ref_font,
        )
        return x2 + 4


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
