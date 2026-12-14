"""Card Pi's 320×170 launcher, workspace picker and conversation screen."""
from bisect import bisect_right
from collections import deque
from contextlib import ExitStack
from datetime import datetime
from math import ceil
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import signal
from threading import Thread
from time import monotonic

from PIL import Image, ImageDraw, ImageFont

from .device_screen import (
    BACKSPACE, DOWN, ENTER, ESC, KEY_F, KEY_X, LEFT, RIGHT, TAB, UP, KeyPress, keyboard_fds,
    open_display, read_keys,
)
from .i18n import translate
from .ime import Pinyin, PinyinOptions
from .markdown import message_blocks, wrap_runs
from .native import NativePi, TerminalProcess
from .pi import (
    CONFIG, HOME, RPC, detect, installer_command, load_settings, message_text,
    purge_session, restore_session, save_settings, session_list, trash_session, valid_session, validate_pi,
)
from .version import VERSION

TICKER_PERIOD = 4
HEADER_TICKER_PERIOD = 8
TICKER_SLIDE = 0.35
TYPEWRITER_RATES = {"off": 0, "slow": 36, "medium": 72, "fast": 144}

HOME_KEYS = tuple("1234567")
PAGE_UP, PAGE_DOWN = 104, 109
BG, PANEL, TEXT, DIM, ACCENT = "#10151c", "#1c2936", "#edf2f7", "#a3b4c5", "#85e6b9"
WIDTH, HEIGHT = 320, 170
CHAT_REPEAT_KEYS = {UP, DOWN, PAGE_UP}
LIST_STEPS = {UP: -1, DOWN: 1, KEY_F: -1, KEY_X: 1, PAGE_UP: -6, PAGE_DOWN: 6}
LIST_PAGES = {
    "home", "confirm_update", "workspace", "browse", "sessions", "trash", "purge_session", "chat_menu",
    "models", "settings", "pi_settings", "language", "display_settings", "display_choice", "input_settings",
    "input_choice", "dialog_select", "dialog_confirm", "slash_menu", "skills", "templates", "thinking",
    "slash_sessions", "resume_session", "confirm_compact",
}
TEXT_FIELDS = {"path", "binary", "rename", "dialog_input", "dialog_editor"}
PATH_FIELDS = {"path", "binary"}
PATH_PUNCTUATION = set("/\\.~_-")
TERMINAL_SIZES = (8, 9, 11)
DEFAULT_TERMINAL_SIZE = 9
CTRL_Q = 16
ON_OFF = ((True, "开启"), (False, "关闭"))
DISPLAY_SETTINGS = {
    "header_mode": ("顶部状态栏", "compact", (("compact", "精简"), ("rotate", "轮播"))),
    "home_action": ("首页默认项", "continue", (("continue", "继续上次会话"), ("recent", "最近项目"),
                                          ("default", "默认项目"), ("workspace", "选择项目目录"))),
    "home_keys": ("首页数字快捷键", True, ON_OFF),
    "remember_position": ("记住列表位置", True, ON_OFF),
    "session_time": ("会话修改时间", True, ON_OFF),
    "list_position": ("列表位置和滚动条", True, ON_OFF),
    "path_tail": ("优先显示路径末尾", True, ON_OFF),
    "feedback": ("操作成功提示", True, ON_OFF),
    "timing": ("请求和工具计时", True, ON_OFF),
    "input_rows": ("输入框最大行数", 3, tuple((n, str(n)) for n in (1, 2, 3))),
    "font_edges": ("字体边缘", "pixel", (("pixel", "像素"), ("smooth", "平滑"))),
    "typewriter": ("打字机效果", "medium",
                   (("off", "关闭"), ("slow", "慢速"), ("medium", "中速"), ("fast", "快速"))),
    "render_markdown": ("Markdown 渲染", True, ON_OFF),
    "chat_font_size": ("聊天字号", 13, tuple((size, f"{size} px") for size in (11, 13, 15))),
    "chat_line_spacing": ("聊天行距", "compact", (("compact", "紧凑"), ("relaxed", "宽松"))),
    "terminal_size": ("终端字号", DEFAULT_TERMINAL_SIZE, tuple((size, f"{size} px") for size in TERMINAL_SIZES)),
}
INPUT_SETTINGS = {
    "startup": ("默认输入", ((False, "英文"), (True, "中文拼音"))),
    "script": ("输出字形", (("simplified", "简体"), ("traditional", "繁體"))),
    "scheme": ("拼音方案", (("full", "全拼"), ("double", "自然码双拼"))),
    "candidates": ("每页候选", ((3, "3"), (4, "4"), (5, "5"))),
    "punctuation": ("标点样式", (("ascii", "英文标点"), ("chinese", "中文标点"))),
    "width": ("字符宽度", (("half", "半角"), ("full", "全角"))),
    "fuzzy": ("模糊拼音", ON_OFF),
    "completion": ("拼音补全", ON_OFF),
    "sentences": ("整句候选", ON_OFF),
    "learning": ("词频学习", ON_OFF),
}



def mono_font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/System/Library/Fonts/Menlo.ttc"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


class Screen:
    def __init__(self):
        paths = (
            "/usr/share/APPLaunch/share/font/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
        )
        for path in paths:
            try:
                self.font = ImageFont.truetype(path, 13, index=2)
                self.small = ImageFont.truetype(path, 12, index=2)
                break
            except OSError:
                continue
        else:
            self.font = self.small = ImageFont.load_default()
        self.draft_cache = None
        self.terminal_fonts = {}
        for size in TERMINAL_SIZES:
            font = mono_font(size)
            cjk = self.small.font_variant(size=size) if isinstance(self.small, ImageFont.FreeTypeFont) else font
            self.terminal_fonts[size] = font, cjk, ceil(font.getlength("M")), size + 3
        self.chat_fonts = {}
        for size, _ in DISPLAY_SETTINGS["chat_font_size"][2]:
            body = self.font.font_variant(size=size)
            try:
                bold = ImageFont.truetype(str(body.path).replace("Regular.ttc", "Bold.ttc"), size, index=2)
            except (AttributeError, OSError, ValueError):
                bold = body
            self.chat_fonts[size] = body, bold, mono_font(size)

    def message_lines(self, role, text, size, markdown):
        body, bold, mono = self.chat_fonts[size]

        def font_for(style, text):
            if style in {"code", "code_block"} and text.isascii():
                return mono
            return bold if style in {"heading", "strong"} else body

        for index, block in enumerate(message_blocks(text, markdown and role in {"user", "assistant"})):
            if index == 0 and role == "user":
                block = [("> ", "body"), *block]
            for line in wrap_runs(block, WIDTH - 16, font_for):
                yield role, line

    def terminal_dimensions(self, size):
        _, _, cell_width, cell_height = self.terminal_fonts[size]
        return (WIDTH - 10) // cell_width, 149 // cell_height

    def clip(self, text, width, font=None, tail=False):
        font = font or self.font
        text = " ".join(text.splitlines())
        if font.getlength(text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            middle = (lo + hi + 1) // 2
            part = text[-middle:] if tail else text[:middle]
            if font.getlength(part + "…") > width:
                hi = middle - 1
            else:
                lo = middle
        return ("…" + (text[-lo:] if lo else "")) if tail else text[:lo] + "…"

    def lines(self, text, width=300):
        for paragraph in text.expandtabs(4).splitlines() or [""]:
            position = 0
            while len(paragraph) - position > 300 or self.font.getlength(paragraph[position:]) > width:
                section = paragraph[position:position + 300]
                fit = self.clip(section, width) if self.font.getlength(section) > width else section
                end = max(1, len(fit) - (fit != section))
                if " " in fit and not fit.startswith(" "):
                    boundary = fit.rfind(" ")
                    if boundary > end // 2:
                        end = boundary
                yield paragraph[position:position + end]
                position += end
            yield paragraph[position:]

    def ticker(self, image, box, pages, now, *, fontmode, right=False, background=PANEL, period=TICKER_PERIOD, color=DIM):
        x, y, width, height = box
        index, elapsed = divmod(now, period)
        index = int(index) % len(pages)
        offset = round(height * max(0, elapsed - period + TICKER_SLIDE) / TICKER_SLIDE)
        if len(pages) == 1:
            offset = 0
        strip = Image.new("RGB", (width, height), background)
        draw = ImageDraw.Draw(strip)
        draw.fontmode = fontmode
        for step in range(2 if offset and len(pages) > 1 else 1):
            label = self.clip(pages[(index + step) % len(pages)], width, self.small)
            draw.text((width - 1 if right else 0, height // 2 + step * height - offset),
                      label, font=self.small, fill=color, anchor="rm" if right else "lm")
        image.paste(strip, (x, y))

    def render(self, app):
        image = Image.new("RGB", (WIDTH, HEIGHT), BG)
        draw = ImageDraw.Draw(image)
        draw.fontmode = "1" if app.display_value("font_edges") == "pixel" else "L"
        if app.page == "history":
            if app.history_selected in app.tool_rows:
                draw.text((8, 8), app.tr("OK 命令详情"), font=self.small, fill=ACCENT, anchor="lm")
            draw.text((313, 8), app.tr("Esc 返回"), font=self.small, fill=DIM, anchor="rm")
            self.transcript(draw, app.history_lines, y=16, row_height=app.chat_row_height(),
                            visible=app.history_rows(), scroll=app.scroll, selected=app.history_selected)
            return image
        if app.page == "native":
            self.terminal(draw, app.native, app.terminal_size(), app.tr("Pi 原生命令   Ctrl+Q 返回 Card Pi"))
            return image
        if app.page in {"core_update", "core_install"}:
            self.terminal(draw, app.updater, app.terminal_size(), app.update_status, show_cursor=not app.update_finished)
            return image
        draw.rectangle((0, 0, WIDTH, 24), fill=PANEL)
        version = "Card Pi " + VERSION.replace("~", " ")
        now = app.ticker_time
        clock = datetime.now()
        battery = app.battery_label()
        compact = app.display_value("header_mode") == "compact"
        if app.page in LIST_PAGES and len(app.rows) > 6 and app.page != "home" and app.display_value("list_position"):
            header = [f"{app.selected + 1}/{len(app.rows)}"]
        elif compact and app.page != "home":
            header = [f"{clock:%H:%M}  {app.battery or '—'}"]
        else:
            header = [version, f"{clock:%m-%d %H:%M}  {battery}"]
        width = ceil(max(self.small.getlength(label) for label in header)) + 2
        self.ticker(image, (314 - width, 0, width, 24), header, now,
                    fontmode=draw.fontmode, right=True, period=HEADER_TICKER_PERIOD)
        title = self.clip(app.title(), 296 - width, tail=app.page == "browse" and app.display_value("path_tail"))
        color = "#ff8888" if app.page == "purge_session" else ACCENT
        draw.text((7, 12), title, fill=color, font=self.font, anchor="lm")
        if app.page == "chat":
            self.chat(image, draw, app)
        else:
            self.menu(draw, app)
        if app.toast and not (app.page == "chat" and app.composition()[0]):
            draw.rectangle((0, 150, WIDTH, HEIGHT), fill=PANEL)
            draw.text((160, 159), self.clip(app.toast, 306, self.small), font=self.small, anchor="mm", fill=TEXT)
        return image

    def terminal(self, draw, terminal, size, label, *, show_cursor=True):
        screen = terminal.screen
        font, cjk, cell_width, cell_height = self.terminal_fonts[size]
        colors = {"black": "#10151c", "red": "#ff8c89", "green": ACCENT,
                  "yellow": "#eed18c", "blue": "#8bb9f8", "magenta": "#d6adf5",
                  "cyan": "#8cddd9", "white": TEXT, "brown": "#eed18c"}
        for row in range(screen.lines):
            cells = screen.buffer[row]
            y = row * cell_height
            for column in range(screen.columns):
                cell = cells[column]
                if cell.data in {"", " "} and not cell.reverse and cell.bg == "default":
                    continue
                x = 5 + cell_width * column
                fg = colors.get(cell.fg, "#" + cell.fg if len(cell.fg) == 6 else TEXT)
                bg = colors.get(cell.bg, "#" + cell.bg if len(cell.bg) == 6 else BG)
                if cell.reverse:
                    fg, bg = bg, fg
                if bg != BG:
                    draw.rectangle((x, y, x + cell_width - 1, y + cell_height - 1), fill=bg)
                if cell.data not in {"", " "}:
                    draw.text((x, y + 1), cell.data, fill=fg,
                              font=font if cell.data.isascii() else cjk)
        cursor = screen.cursor
        if show_cursor and not cursor.hidden and 0 <= cursor.y < screen.lines and 0 <= cursor.x < screen.columns:
            x, y = 5 + cursor.x * cell_width, (cursor.y + 1) * cell_height - 2
            draw.line((x, y, x + cell_width - 2, y), fill=ACCENT)
        self.footer(draw, label)

    def footer(self, draw, label):
        draw.rectangle((0, 149, WIDTH, HEIGHT), fill=PANEL)
        draw.text((7, 159), self.clip(label, 306, self.small), font=self.small,
                  anchor="lm", fill=DIM)

    def menu(self, draw, app):
        if app.page == "install":
            draw.text((9, 41), app.tr("安装官方 Pi · 将联网下载"), font=self.font, fill=TEXT)
            draw.text((9, 63), app.tr("pi.dev · 按官方安装器提示操作"),
                      font=self.small, fill=DIM)
            for i, line in enumerate(list(self.lines(app.notice))[:3]):
                draw.text((9, 88 + i * 16), line, font=self.font, fill=TEXT)
            draw.text((9, 137), app.tr("OK 安装 · Esc 返回"), font=self.small, fill=DIM)
            draw.rectangle((0, 149, WIDTH, HEIGHT), fill=PANEL)
            for x, label in ((161, app.tr("6 安装")), (217, app.tr("7 指定 Pi")), (273, app.tr("8 重查"))):
                draw.text((x, 157), label, font=self.small, anchor="mm", fill=TEXT)
                draw.line((x, 166, x, 169), fill=ACCENT)
            return
        elif app.page == "check":
            draw.text((9, 49), app.tr("正在检查 Pi…"), font=self.font, fill=TEXT)
            label = app.tr("Esc 返回")
        elif app.page in TEXT_FIELDS:
            self.field_input(draw, app)
            return
        elif app.page == "models" and not app.rows:
            line = app.notice or app.tr("正在读取可用模型…")
            for index, text in enumerate(list(self.lines(line))[:5]):
                draw.text((8, 35 + 17 * index), text, font=self.font, fill=TEXT)
            label = app.tr("Esc 返回")
        elif app.page == "detail":
            lines = app.detail_lines(self)
            for i, line in enumerate(lines[app.offset:app.offset + 7]):
                draw.text((8, 29 + i * 16), line, font=self.font, fill=TEXT)
            label = app.tr("↑↓ 滚动   Fn+L/M 翻页   Esc 返回")
        else:
            rows = app.rows
            row_height, visible = (17, 7) if app.page == "home" else (19, 6)
            start = max(0, app.selected - visible + 1)
            show_bar = len(rows) > visible and app.display_value("list_position")
            if show_bar:
                height = visible * row_height
                thumb = max(6, height * visible // len(rows))
                top = 28 + (height - thumb) * start // (len(rows) - visible)
                draw.rectangle((316, 28, 318, 27 + height), fill=PANEL)
                draw.rectangle((316, top, 318, top + thumb - 1), fill=ACCENT)
            for i, (label, entry) in enumerate(rows[start:start + visible], start):
                y = 28 + (i - start) * row_height
                center = y + row_height // 2
                if i == app.selected:
                    draw.rectangle((4, y, 314, y + row_height - 1), fill=PANEL)
                color = ACCENT if i == app.selected else TEXT
                if app.page == "home" and app.display_value("home_keys"):
                    label = f"{i + 1}  {label}"
                if app.page == "purge_session" and i == 2:
                    color = "#ff8888"
                width = 301
                if (app.page in {"sessions", "trash", "resume_session"} and app.display_value("session_time")
                        and entry in app.session_times):
                    stamp = datetime.fromtimestamp(app.session_times[entry])
                    days = (datetime.now().date() - stamp.date()).days
                    when = app.tr("昨天") if days == 1 else stamp.strftime("%H:%M" if days == 0 else "%m-%d")
                    draw.text((309, center), when, font=self.small, fill=DIM, anchor="rm")
                    width -= ceil(self.small.getlength(when)) + 10
                tail = app.page in {"workspace", "browse"} and app.display_value("path_tail")
                draw.text((9, center), self.clip(label, width, tail=tail), font=self.font, anchor="lm", fill=color)
            if app.notice and not rows:
                draw.text((9, 40), self.clip(app.notice, 300), font=self.font, fill=DIM)
            label = app.tr("↑↓ 选择   OK 确认   Esc 返回")
            if app.page in {"workspace", "browse"}:
                label = app.tr("↑↓ 选择   OK 确认   7 路径   Esc 返回")
            elif app.page == "sessions" and isinstance(rows[app.selected][1], Path):
                label = app.tr("OK 打开   7 改名   8 删除   Esc 返回")
            elif app.page == "trash":
                label = app.tr("OK 恢复  8 删除  9 删除全部  Esc 返回") if rows else app.tr("Esc 返回")
            elif app.page in {"home", "chat_menu"}:
                label = app.tr("↑↓ 选择   OK 确认   长按 Esc 退出")
        self.footer(draw, label)

    def transcript(self, draw, lines, y, row_height, visible, scroll=0, selected=-1):
        start = max(0, len(lines) - visible - scroll)
        palette = {"heading": ACCENT, "strong": "#fff1b9", "em": "#d7bfff",
                   "link": "#8bb9f8", "code": "#eed18c", "code_block": "#8cddd9", "marker": DIM}
        for index, (role, line) in enumerate(lines[start:start + visible]):
            x, top = 8, y + row_height * index
            color = ACCENT if role == "user" else DIM if role == "tool" else TEXT
            if start + index == selected:
                draw.rectangle((4, top, WIDTH - 5, top + row_height - 1), fill="#344955")
            elif any(style == "code_block" for _, style, _, _ in line):
                draw.rectangle((6, top, WIDTH - 7, top + row_height - 1), fill=PANEL)
            for text, style, font, width in line:
                draw.text((x, top), text, font=font, fill=palette.get(style, color))
                if style == "link":
                    draw.line((x, top + font.size + 1, x + width - 1, top + font.size + 1), fill=palette["link"])
                x += width

    def field_input(self, draw, app):
        draw.text((9, 40), self.clip(app.notice, 300, self.small), font=self.small, fill=DIM)
        draw.rectangle((6, 65, 313, 92), fill=PANEL)
        draw.text((10, 78), app.input_mode(), font=self.small, anchor="lm", fill=ACCENT)
        self.input_text(draw, app.field, app.field_cursor, 272, (36, 78), anchor="lm")
        composition = app.composition()
        if composition[0]:
            self.candidates(draw, app, composition, y=101)
            hint = app.tr("空格/数字选字   Enter 输入字母")
        else:
            hint = app.ime_notice or app.tr("OK 确认   Esc 取消   Ctrl+空格 中英")
        self.footer(draw, hint)

    def candidates(self, draw, app, composition, y):
        preedit, candidates, highlight = composition
        draw.text((7, y + 8), self.clip(preedit, 300, self.small), font=self.small, anchor="ls", fill=DIM)
        slot = (WIDTH - 8) // app.ime.options.candidates
        for i, candidate in enumerate(candidates):
            x = 4 + i * slot
            if i == highlight:
                draw.rectangle((x, y + 12, x + slot - 2, y + 27), fill="#344955")
            draw.text((x + 1, y + 23), self.clip(f"{i + 1} {candidate}", slot - 3, self.small),
                      font=self.small, anchor="ls", fill=TEXT)

    def input_text(self, draw, text, cursor, width, position, *, anchor=None):
        before = self.clip(text[:cursor], width, self.font, tail=True)
        remaining = max(0, width - self.font.getlength(before))
        after = self.clip(text[cursor:], remaining) if remaining >= self.font.getlength("…") else ""
        visible = before + after
        x, y = position
        draw.text(position, visible, font=self.font, anchor=anchor, fill=TEXT)
        caret_x = x + self.font.getlength(before)
        _, top, _, bottom = draw.textbbox((x, y), "国Ag", font=self.font, anchor=anchor)
        draw.line((caret_x, top, caret_x, bottom - 1), fill=TEXT, width=1)

    def draft_lines(self, text, cursor, limit):
        if limit == 1:
            return [(text, cursor)]
        # Rewrap from the last affected line. The cursor can move without remeasuring.
        starts = [0]
        if self.draft_cache:
            previous, starts = self.draft_cache
            if previous == text:
                return self.visible_draft(text, starts, cursor, limit)
            if text.startswith(previous) or previous.startswith(text):
                while len(starts) > 1 and starts[-1] >= len(text):
                    starts.pop()
            else:
                starts = [0]
        while starts[-1] < len(text):
            start = starts[-1]
            chunk = text[start:start + 128].split("\n", 1)[0]
            line = self.clip(chunk, 280)
            if line != chunk:
                starts.append(start + max(1, len(line) - 1))
            elif start + len(chunk) < len(text):
                end = start + len(chunk)
                starts.append(end + int(text[end] == "\n"))
            else:
                break
        self.draft_cache = text, starts
        return self.visible_draft(text, starts, cursor, limit)

    @staticmethod
    def visible_draft(text, starts, cursor, limit):
        active = bisect_right(starts, cursor) - 1
        first = max(0, active - limit + 1)
        lines = []
        for i in range(first, min(len(starts), first + limit)):
            end = starts[i + 1] if i + 1 < len(starts) else len(text)
            line = text[starts[i]:end].rstrip("\n")
            lines.append((line, cursor - starts[i] if i == active else None))
        return lines

    def chat(self, image, draw, app):
        preedit, candidates, highlight = app.composition()
        lines = self.draft_lines(app.draft, app.cursor, app.display_value("input_rows"))
        extra = 16 * (len(lines) - 1)
        prompt_y = (132 if preedit else 145) - extra
        self.transcript(draw, app.chat_lines(self), y=26, row_height=app.chat_row_height(),
                        visible=app.chat_rows(preedit, extra))
        draw.rectangle((0, prompt_y - 14, WIDTH, HEIGHT), fill=PANEL)
        baseline = prompt_y + 7
        draw.text((6, baseline), app.input_mode(), font=self.small, anchor="ls", fill=ACCENT)
        for i, (line, cursor) in enumerate(lines):
            pos = (33, baseline + 16 * i)
            if cursor is None:
                draw.text(pos, line, font=self.font, anchor="ls", fill=TEXT)
            else:
                self.input_text(draw, line, cursor, 280, pos, anchor="ls")
        if preedit:
            self.candidates(draw, app, (preedit, candidates, highlight), y=142)
        else:
            shortcuts = [app.tr(label) for label in (
                "Fn+L 聊天记录", "Tab 菜单", "Ctrl+空格 中英", "↑↓ 回找输入", "/ Pi 命令",
            )]
            stop = app.tr("Esc 停止" if app.busy else "Esc 显示全文")
            right_width = ceil(max(self.small.getlength(label) for label in [stop, *shortcuts])) + 2
            left_width = 300 - right_width
            left_pages = [*app.model_labels(), *app.usage_labels()]
            if app.notice or app.busy:
                left_pages.insert(0, app.notice or app.tr("生成中…"))
            if app.busy and app.request_start is not None and app.display_value("timing") and not app.notice:
                label, started = app.tr("生成中…"), app.request_start
                if app.running_tools:
                    label, started = next(reversed(app.running_tools.values()))
                    label = self.clip(label, left_width - 65, self.small)
                left_pages = [f"{label} · {int(monotonic() - started)}s"]
            if app.ime_notice:
                left_pages = [app.ime_notice]
            self.ticker(image, (7, 155, left_width, 15), left_pages, app.ticker_time, fontmode=draw.fontmode)
            self.ticker(image, (314 - right_width, 155, right_width, 15),
                        [stop] if app.busy or app.typing_queue else shortcuts, app.ticker_time,
                        fontmode=draw.fontmode, right=True, color=ACCENT)



class App:
    def __init__(self):
        self.ticker_time = 0
        self.positions = {}
        self.session_times = {}
        self.toast = ""
        self.toast_until = 0
        self.request_start = None
        self.running_tools = {}
        self.last_second = -1
        self.stats = {}
        self.battery = None
        self.next_battery_read = 0
        self.settings = load_settings()
        self.screen = Screen()
        self.results = SimpleQueue()
        self.working = False
        self.core = self.rpc = self.ime = self.native = self.updater = None
        self.update_finished = False
        self.update_status = ""
        self.model = None
        self.thinking_level = None
        self.prompt_templates = []
        self.cwd = self.session = self.session_file = None
        self.session_name = ""
        self.page = "check"
        self.rows = []
        self.selected = 0
        self.offset = 0
        self.notice = ""
        self.field = ""
        self.field_cursor = 0
        self.draft = ""
        self.cursor = 0
        self.input_history = deque(maxlen=100)
        self.recalled_inputs = ()
        self.scroll = 0
        self.history_lines = ()
        self.workspace_target = "open"
        self.busy = False
        self.chinese = False
        self.ime_pending = False
        self.ime_notice = ""
        self.input_settings_back = "settings"
        self.input_setting_key = None
        self.display_from_chat = False
        self.display_setting_key = None
        self.messages = []
        self.wrapped_messages = []
        self.wrapped_count = 0
        self.wrapped_layout = None
        self.wrapped_stream = None
        self.tools = deque(maxlen=12)
        self.tool_calls = {}
        self.tool_messages = {}
        self.tool_rows = {}
        self.history_selected = -1
        self.stream = {}
        self.typing_queue = deque()
        self.typing_count = 0
        self.stream_count = 0
        self.typing_credit = 0.0
        self.typing_time = monotonic()
        self.pending = {}
        self.drafts = {}
        self.dialogs = deque()
        self.dialog = None
        self.active = True
        self.check()

    def tr(self, text):
        return translate(text, self.settings.get("language"))

    def background(self, action, call):
        if action != "ime":
            self.working = True

        def run():
            try:
                self.results.put((action, call(), ""))
            except Exception as exc:
                self.results.put((action, None, str(exc)))
        worker = Thread(target=run, daemon=True)
        worker.start()
        return worker

    def check(self, path=None):
        self.page = "check"
        candidate = self.settings.get("core", "") if path is None else path
        self.background("check", lambda: detect(candidate) if path is None else detect_only(candidate))

    def update(self):
        changed = False
        now = monotonic()
        if self.toast and now >= self.toast_until:
            self.toast = ""
            changed = True
        if self.page == "chat" and self.request_start is not None and self.display_value("timing"):
            start = next(reversed(self.running_tools.values()))[1] if self.running_tools else self.request_start
            if int(now - start) != self.last_second:
                self.last_second = int(now - start)
                changed = True
        for _ in range(100):
            try:
                action, result, error = self.results.get_nowait()
            except Empty:
                break
            changed = True
            if action != "ime":
                self.working = False
            if action == "rename":
                self.sessions()
                if error or not result:
                    self.detail(error or self.tr("重命名失败"), "sessions")
                else:
                    self.flash("已重命名")
            elif action == "core_update":
                self.update_finished = True
                if result:
                    self.core = result
                    self.update_status = f"Pi {result[1].removeprefix('v')} · {self.tr('Esc 返回')}"
                else:
                    self.updater.stream.feed(("\r\n" + error + "\r\n").encode("utf-8"))
                    self.update_status = self.tr("无法确认 Pi 版本 · Esc 返回")
            elif action == "ime":
                self.ime_pending = False
                self.ime = result
                self.ime_notice = self.tr("拼音初始化失败：{}").format(error) if error and self.chinese else ""
                self.chinese = self.chinese and bool(result)
                if (self.chinese and (self.page == "chat" or self.page in TEXT_FIELDS)
                        and result.options != self.pinyin_options()):
                    self.enable_pinyin()
            else:
                if action == "check" and result:
                    self.core, error = result
                if self.core:
                    self.settings["core"] = self.core[0]
                    self.store()
                    self.home()
                else:
                    self.page = "install"
                    self.notice = error or self.tr("未检测到 Pi。按安装开始。")
        if self.native:
            changed = self.native.update() or changed
            if self.native.process.poll() is not None:
                self.finish_native()
                changed = True
        if self.updater and not self.update_finished and not self.working:
            changed = self.updater.update() or changed
            status = self.updater.process.poll()
            if status is not None:
                self.updater.update()
                changed = True
                if self.page == "core_install":
                    self.update_finished = True
                    self.update_status = (
                        self.tr("安装器已退出 · Esc 检查 Pi") if status == 0 else
                        self.tr("安装器退出（{}）· Esc 检查 Pi").format(status)
                    )
                elif status == 0:
                    self.update_status = self.tr("正在检查 Pi 版本…")
                    path = self.core[0]
                    self.background("core_update", lambda: validate_pi(path))
                else:
                    self.update_finished = True
                    self.update_status = self.tr("Pi 升级失败（{}）· Esc 返回").format(status)
        if self.rpc:
            for _ in range(200):
                try:
                    event = self.rpc.events.get_nowait()
                except Empty:
                    break
                self.event(event)
                changed = True
                if not self.rpc:
                    break
        if not self.busy:
            self.request_start = None
            self.running_tools.clear()
        return self.advance_typewriter() or changed

    def flash(self, message, *, error=False):
        if error or self.display_value("feedback"):
            self.toast = self.tr(message)
            self.toast_until = monotonic() + (3 if error else 1.5)

    def store(self, *, feedback=False):
        try:
            save_settings(self.settings)
        except OSError:
            self.flash("设置保存失败", error=True)
        else:
            if feedback:
                self.flash("设置已保存")

    def position_key(self, page):
        return page, self.cwd if page in {"sessions", "trash", "resume_session"} else None

    def list_page(self, page, rows):
        self.page = page
        self.rows = rows
        self.selected = 0
        self.notice = ""
        saved = self.positions.get(self.position_key(page))
        if saved and rows and self.display_value("remember_position"):
            entry, index = saved
            self.selected = next((i for i, (_, value) in enumerate(rows) if value == entry),
                                 min(index, len(rows) - 1))

    def home(self):
        default = "默认项目" if self.settings.get("default_directory") else "设置默认目录"
        self.list_page("home", [
            (self.tr("继续上次会话"), "continue"),
            (self.tr("最近项目"), "recent"),
            (self.tr(default), "default"),
            (self.tr("选择项目目录"), "workspace"),
            (self.tr("Pi 原生命令 / 登录"), "native"),
            (self.tr("设置"), "settings"),
            (self.tr("升级 Pi"), "core_update"),
        ])
        self.selected = next(i for i, (_, action) in enumerate(self.rows)
                             if action == self.display_value("home_action"))

    def preferences(self):
        default = self.settings.get("default_directory")
        locale = "English" if self.settings.get("language") == "en" else self.tr("简体中文")
        self.list_page("settings", [
            (self.tr("界面语言 · {}").format(locale), "language"),
            (self.tr("输入法设置"), "input"),
            (self.tr("Pi 设置"), "pi_settings"),
            (self.tr("显示设置"), "display"),
            (self.tr("默认目录 · {}").format(Path(default).name or default) if default else self.tr("设置默认目录"), "directory"),
            (self.tr("清除默认目录"), "clear"),
        ])

    def terminal_size(self):
        return self.display_value("terminal_size")

    def display_value(self, key):
        _, default, choices = DISPLAY_SETTINGS[key]
        value = self.settings.get(key)
        return value if type(value) is type(default) and any(value == option for option, _ in choices) else default

    def display_preferences(self, from_chat, *, focus=None):
        self.display_from_chat = from_chat
        rows = []
        for key, (label, _, choices) in DISPLAY_SETTINGS.items():
            name = dict(choices)[self.display_value(key)]
            rows.append((f"{self.tr(label)} · {self.tr(name)}", key))
        self.list_page("display_settings", rows)
        if focus is not None:
            self.selected = list(DISPLAY_SETTINGS).index(focus)

    def display_choices(self, key):
        self.display_setting_key = key
        rows = [(self.tr(label), value) for value, label in DISPLAY_SETTINGS[key][2]]
        self.list_page("display_choice", rows)
        self.selected = next(i for i, (_, value) in enumerate(rows) if value == self.display_value(key))

    def chat_row_height(self):
        return self.display_value("chat_font_size") + (6 if self.display_value("chat_line_spacing") == "relaxed" else 3)

    def chat_rows(self, preedit, extra=0):
        return ((118 if preedit else 131) - 26 - extra) // self.chat_row_height()

    def history_rows(self):
        return (HEIGHT - 16) // self.chat_row_height()

    def pi_settings(self, from_chat, *, focus=None):
        self.pi_settings_from_chat = from_chat
        rows = [
            (self.tr("常规设置"), "/settings"),
            (self.tr("模型选择"), "/model"),
            (self.tr("思考强度"), "/thinking"),
            (self.tr("模型轮换范围"), "/scoped-models"),
            (self.tr("登录服务商"), "/login"),
            (self.tr("Pi 核心信息"), "core"),
        ]
        self.list_page("pi_settings", rows)
        if focus:
            self.selected = next((i for i, (_, action) in enumerate(rows) if action == focus), 0)

    def open_pi_setting(self, action):
        if action == "core":
            self.detail(f"Pi {self.core[1]}\n{self.core[0]}", "pi_settings")
        elif action == "/model" and self.pi_settings_from_chat:
            self.models(back="pi_settings")
        else:
            self.start_native(from_chat=self.pi_settings_from_chat, command=action)

    def pinyin_options(self):
        return PinyinOptions.from_settings(self.settings)

    def input_value(self, key, options):
        if key == "startup":
            return bool(self.settings.get("chinese_input"))
        return getattr(options, key)

    def input_settings(self, *, focus=None):
        options = self.pinyin_options()
        rows = []
        for key, (label, choices) in INPUT_SETTINGS.items():
            if key == "fuzzy" and options.scheme == "double":
                continue
            value = dict(choices)[self.input_value(key, options)]
            rows.append((f"{self.tr(label)} · {self.tr(value)}", key))
        rows.append((self.tr("恢复输入法默认"), "reset"))
        self.list_page("input_settings", rows)
        if focus:
            self.selected = next((i for i, (_, key) in enumerate(rows) if key == focus), 0)

    def input_choices(self, key):
        self.input_setting_key = key
        if key == "reset":
            self.list_page("input_choice", [(self.tr("取消"), False), (self.tr("恢复默认"), True)])
            return
        _, choices = INPUT_SETTINGS[key]
        self.list_page("input_choice", [(self.tr(label), value) for value, label in choices])
        current = self.input_value(key, self.pinyin_options())
        self.selected = next(i for i, (value, _) in enumerate(choices) if value == current)

    def save_input_choice(self, value):
        key = self.input_setting_key
        if key == "reset":
            if not value:
                self.input_settings(focus=key)
                return
            self.settings.pop("pinyin", None)
            self.settings.pop("chinese_input", None)
        elif key == "startup":
            self.settings["chinese_input"] = value
        else:
            stored = self.settings.get("pinyin")
            if not isinstance(stored, dict):
                stored = {}
                self.settings["pinyin"] = stored
            stored[key] = value
        self.store(feedback=True)
        self.input_settings(focus=key)

    def remember_project(self):
        project = str(self.cwd)
        recent = self.settings.get("recent", [])
        if not recent or recent[0] != project:
            self.settings["recent"] = [project, *(x for x in recent if x != project)][:12]
            self.store()

    def forget_project(self, project):
        # Keep session_files for finding the trash in custom session directories.
        recent = self.settings.get("recent", [])
        if project not in recent and self.settings.get("last_project") != project:
            return
        self.settings["recent"] = [x for x in recent if x != project]
        if self.settings.get("last_project") == project:
            self.settings.pop("last_project")
        self.store()

    def workspace(self):
        rows = []
        files = self.settings.get("session_files", {})
        for project in self.settings.get("recent", []):
            if not isinstance(project, str) or not Path(project).is_dir():
                continue
            cwd = Path(project)
            last = files.get(project)
            if (last and valid_session(Path(last), cwd)) or session_list(cwd, last, titles=False):
                rows.append((project, cwd))
            else:
                self.forget_project(project)
        self.list_page("workspace", [*rows, (self.tr("浏览文件夹"), None)])

    def browse(self, directory):
        try:
            children = sorted((path for path in directory.iterdir()
                               if not path.name.startswith(".") and path.is_dir()),
                              key=lambda path: path.name.casefold())
        except OSError as exc:
            self.detail(str(exc), "workspace")
            return
        self.browsing = directory
        label = "设置默认目录" if self.workspace_target == "default" else "在此目录启动"
        self.list_page("browse", [(self.tr(label), directory), ("../", directory.parent)] +
                       [(path.name + "/", path) for path in children])

    def project(self, path, *, resume=None):
        try:
            path = path.expanduser().resolve(strict=True)
            if not path.is_dir():
                raise ValueError(self.tr("请选择文件夹"))
        except (OSError, RuntimeError, ValueError) as exc:
            self.detail(str(exc), "workspace")
            return
        if self.workspace_target == "default":
            self.settings["default_directory"] = str(path)
            self.store(feedback=True)
            self.workspace_target = "open"
            self.preferences()
            return
        self.cwd = path
        if resume and valid_session(resume, path):
            self.remember_project()
            self.start(resume)
        else:
            self.sessions()
            if resume:
                self.flash("上次会话不可用", error=True)

    def sessions(self):
        extras = self.settings.get("session_files", {})
        extra = extras.get(str(self.cwd))
        paths = session_list(self.cwd, extra)
        if paths:
            self.remember_project()
        else:
            self.forget_project(str(self.cwd))
        count = len(session_list(self.cwd, extra, trashed=True, titles=False))
        self.session_times = {path: stamp for stamp, _, path in paths}
        self.list_page("sessions", [(self.tr("新建会话"), None),
                                    (f'{self.tr("会话回收站")} ({count})', "trash")] +
                       [(title, path) for _, title, path in paths])

    def trash(self):
        extras = self.settings.get("session_files", {})
        paths = session_list(self.cwd, extras.get(str(self.cwd)), trashed=True)
        self.session_times = {path: stamp for stamp, _, path in paths}
        self.list_page("trash", [(title, path) for _, title, path in paths])
        if not self.rows:
            self.notice = self.tr("回收站为空")

    def confirm_purge(self, path):
        title = self.rows[self.selected][0]
        self.list_page("purge_session", [
            (title, None), (self.tr("取消"), "cancel"), (self.tr("永久删除"), path),
        ])
        self.selected = 1

    def confirm_purge_all(self):
        paths = tuple(path for _, path in self.rows)
        self.list_page("purge_session", [
            (self.tr("本项目回收站内全部 {} 个会话").format(len(paths)), None),
            (self.tr("取消"), "cancel"),
            (self.tr("删除全部"), paths),
        ])
        self.selected = 1

    def purge_all(self, paths):
        errors = []
        for path in paths:
            try:
                purge_session(path)
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        if errors:
            self.detail(self.tr("{} 个会话删除失败").format(len(errors)) + "\n" + errors[0], "trash")
        else:
            self.trash()
            self.flash(self.tr("已删除 {} 个会话").format(len(paths)))

    def change_session_file(self, path, restore=False, *, permanent=False):
        back = "trash" if restore or permanent else "sessions"
        try:
            if permanent:
                purge_session(path)
            elif restore:
                restore_session(path)
                self.remember_project()
            else:
                trash_session(path)
        except (OSError, ValueError) as exc:
            self.detail(str(exc), back)
            return
        self.flash("已永久删除" if permanent else "已恢复会话" if restore else "已移入回收站")
        if back == "trash":
            self.trash()
        else:
            self.sessions()

    def detail(self, text, back):
        self.detail_text = text
        self.detail_back = back
        self.offset = 0
        self.page = "detail"

    def detail_lines(self, screen):
        text = self.detail_text if self.detail_back == "history" else self.detail_text[-8000:]
        return list(screen.lines(text))

    def edit(self, page, text="", notice=""):
        if self.ime:
            self.ime.clear()
        if not self.ime_pending:
            self.ime_notice = ""
        self.page, self.field, self.notice = page, text, notice
        if page == "rename":
            self.rename_back = "chat_menu"
        self.field_cursor = len(text)
        if self.chinese:
            self.enable_pinyin()

    def title(self):
        return {
            "check": self.tr("Card Pi  /  核心检查"), "install": self.tr("Card Pi  /  安装"),
            "home": f"Pi {self.core[1].removeprefix('v')}" if self.core else "Pi",
            "workspace": self.tr("设置默认目录" if self.workspace_target == "default" else "最近项目"), "browse": str(getattr(self, "browsing", "")),
            "confirm_update": self.tr("确认升级 Pi？"),
            "path": self.tr("输入工作目录"), "binary": self.tr("输入 Pi 可执行文件路径"),
            "sessions": self.tr("会话  /  {}").format(self.cwd.name if self.cwd else ""),
            "chat": f"{'●' if self.busy else '○'}  {self.cwd.name if self.cwd else ''}  /  {self.session_name}",
            "skills": self.tr("选择技能"), "slash_menu": self.tr("Pi 命令"),
            "templates": self.tr("提示词模板"), "thinking": self.tr("思考强度"),
            "slash_sessions": self.tr("会话操作"), "resume_session": self.tr("恢复会话"),
            "confirm_compact": self.tr("压缩当前上下文？"),
            "models": self.tr("切换模型"), "settings": self.tr("设置"), "language": self.tr("界面语言"),
            "input_settings": self.tr("输入法设置 · Rime 中州韵"),
            "pi_settings": self.tr("Pi 设置"),
            "display_settings": self.tr("显示设置"),
            "display_choice": self.tr(DISPLAY_SETTINGS[self.display_setting_key][0]) if self.display_setting_key else "",
            "input_choice": self.tr(INPUT_SETTINGS.get(self.input_setting_key, ("恢复输入法默认",))[0]),
            "purge_session": self.tr("永久删除？无法恢复"),
            "trash": self.tr("会话回收站"), "chat_menu": self.tr("当前会话"), "rename": self.tr("重命名会话"), "detail": self.tr("详情"),
            "dialog_input": self.tr("Pi 扩展输入"), "dialog_editor": self.tr("Pi 扩展编辑"),
            "dialog_select": self.tr("Pi 扩展选择"), "dialog_confirm": self.tr("Pi 扩展确认"),
        }[self.page]

    def start(self, session, *, chinese=None):
        self.stop()
        self.session = session
        self.session_file = None
        self.session_name = self.tr("新会话")
        self.clear_messages()
        self.stats = {}
        self.model = None
        self.thinking_level = None
        self.prompt_templates = []
        self.tools.clear()
        self.stream.clear()
        self.pending.clear()
        self.draft = self.drafts.get((self.cwd, session), "")
        self.cursor, self.scroll = len(self.draft), 0
        self.notice = self.tr("正在启动 Pi…")
        try:
            self.rpc = RPC(self.core, self.cwd, session)
            self.page = "chat"
            self.busy = True
            self.send("get_state")
            self.send("get_messages")
            self.chinese = bool(self.settings.get("chinese_input")) if chinese is None else chinese
            if self.chinese:
                self.enable_pinyin()
            else:
                self.ime_notice = ""
        except OSError as exc:
            self.stop()
            self.detail(str(exc), "sessions")

    def stop(self):
        if self.rpc:
            key = self.cwd, Path(self.session_file) if self.session_file else self.session
            if self.draft:
                self.drafts[key] = self.draft
            else:
                self.drafts.pop(key, None)
            if self.session is None and self.session_file:
                self.drafts.pop((self.cwd, None), None)
            self.rpc.close()
            self.rpc = None
        if self.ime:
            self.ime.clear()
        self.busy = False
        self.request_start = None
        self.running_tools.clear()
        self.dialog = None
        self.dialogs.clear()
        self.pending.clear()

    def start_native(self, from_chat, *, command=None):
        if from_chat and self.busy:
            self.page = "chat"
            self.notice = self.tr("请先停止当前任务，再打开 Pi 原生命令")
            return
        self.native_return_chat = from_chat
        self.native_setting = command
        self.native_cwd = self.cwd if from_chat else HOME
        self.native_original = Path(self.session_file) if from_chat and self.session_file else None
        self.native_draft = self.draft if from_chat else ""
        self.native_chinese = self.chinese
        self.stop()
        try:
            cols, rows = self.screen.terminal_dimensions(self.terminal_size())
            self.native = NativePi(self.core, self.native_cwd, self.native_original,
                                   command=command, cols=cols, rows=rows)
        except (OSError, ImportError) as exc:
            if from_chat:
                self.restore_native_session(self.native_cwd, self.native_original)
                self.notice = str(exc)
            else:
                self.detail(str(exc), "pi_settings" if command else "home")
            return
        self.page = "native"

    def start_core_install(self):
        args, env = installer_command()
        cols, rows = self.screen.terminal_dimensions(self.terminal_size())
        try:
            self.updater = TerminalProcess(args, HOME, env, cols=cols, rows=rows)
        except (OSError, ImportError) as exc:
            self.notice = str(exc)
            return
        self.update_finished = False
        self.update_status = self.tr("官方安装器 · Ctrl+C 取消")
        self.page = "core_install"

    def start_core_update(self):
        path, _, env = self.core
        cols, rows = self.screen.terminal_dimensions(self.terminal_size())
        try:
            self.updater = TerminalProcess([path, "update"], HOME, env, cols=cols, rows=rows)
        except (OSError, ImportError) as exc:
            self.detail(str(exc), "home")
            return
        self.updater.stream.feed(b"$ pi update\r\n")
        self.update_finished = False
        self.update_status = self.tr("正在升级 Pi…")
        self.page = "core_update"

    def restore_native_session(self, cwd, session):
        self.cwd = cwd
        if session is not None and not session.is_file():
            session = None
        self.start(session, chinese=self.native_chinese)

    def finish_native(self):
        terminal = self.native
        self.native = None
        if not terminal:
            return
        report = terminal.close() or {}
        if not self.native_return_chat:
            if self.native_setting:
                self.pi_settings(False, focus=self.native_setting)
            else:
                self.home()
            return
        cwd = Path(report.get("cwd") or self.native_cwd)
        name = report.get("session")
        session = Path(name) if name else self.native_original
        self.restore_native_session(cwd, session)
        # An empty Pi session may get a new filename when interactive mode opens it.
        if cwd == self.native_cwd and (session == self.native_original or
                                       not self.native_original or not self.native_original.is_file()):
            self.draft = self.native_draft
            self.cursor = len(self.draft)
        if self.native_setting and self.page == "chat":
            self.pi_settings(True, focus=self.native_setting)

    def models(self, *, back="chat_menu"):
        if not self.rpc or self.busy:
            self.page = "chat"
            self.notice = self.tr("请在 Pi 空闲时切换模型")
            return
        self.models_back = back
        self.list_page("models", [])
        self.send("get_available_models")

    def send(self, command, **fields):
        if not self.rpc:
            return
        try:
            ident = self.rpc.send(command, **fields)
        except OSError as exc:
            self.busy = False
            self.notice = str(exc)
            return
        self.pending[ident] = (command, fields)

    def prompt(self):
        if self.draft.strip() == "/skill":
            self.show_skills("chat")
            return
        if self.busy or not self.draft.strip():
            return
        if not self.rpc:
            self.notice = self.tr("Pi 已退出，请从会话列表重新打开")
            return
        self.notice = ""
        self.busy = True
        self.scroll = 0
        self.recalled_inputs = ()
        self.request_start = monotonic()
        self.running_tools.clear()
        self.send("prompt", message=self.draft)

    def slash_menu(self, *, refresh=True):
        rows = [
            (self.tr("/skill 选择技能"), "skills"),
            (self.tr("/model 切换模型"), "models"),
            (self.tr("/thinking 思考等级"), "thinking"),
            (self.tr("会话操作"), "sessions"),
        ]
        if self.prompt_templates:
            rows.append((self.tr("提示词模板"), "templates"))
        rows.append((self.tr("Pi 原生命令 / 登录"), "native"))
        selected = self.rows[self.selected][1] if self.page == "slash_menu" and self.rows else None
        self.list_page("slash_menu", rows)
        self.selected = next((index for index, (_, action) in enumerate(rows) if action == selected), 0)
        if refresh and not any(command == "get_commands" for command, _ in self.pending.values()):
            self.send("get_commands")

    def thinking_menu(self):
        if not self.rpc or self.busy:
            self.notice = self.tr("请在 Pi 空闲时修改思考等级")
            return
        self.list_page("thinking", [])
        self.notice = self.tr("正在读取思考等级…")
        self.send("get_available_thinking_levels")

    def slash_sessions(self):
        self.list_page("slash_sessions", [
            (self.tr("/new 新建会话"), "new"),
            (self.tr("/resume 恢复会话"), "resume"),
            (self.tr("/name 重命名会话"), "rename"),
            (self.tr("/session 会话信息"), "info"),
            (self.tr("/compact 压缩上下文"), "compact"),
        ])

    def open_slash_session(self, action):
        if action == "info":
            self.show_session_info()
            if self.rpc:
                self.send("get_session_stats")
            return
        if not self.rpc or self.busy:
            self.notice = self.tr("请在 Pi 空闲时操作会话")
            return
        if action == "new":
            self.start(None, chinese=self.chinese)
        elif action == "resume":
            extras = self.settings.get("session_files", {})
            paths = session_list(self.cwd, extras.get(str(self.cwd)))
            self.session_times = {path: stamp for stamp, _, path in paths}
            self.list_page("resume_session", [(title, path) for _, title, path in paths])
            if not self.rows:
                self.notice = self.tr("没有可恢复的会话")
        elif action == "rename":
            self.edit("rename", self.session_name if self.session_file else "", self.tr("输入新的会话名称"))
            self.rename_back = "slash_sessions"
        elif action == "compact":
            self.list_page("confirm_compact", [
                (self.tr("取消"), False), (self.tr("确认压缩"), True),
            ])

    def show_session_info(self):
        model, level = self.model_labels()
        lines = [self.session_name, str(self.cwd), model, level, *self.usage_labels()]
        if self.session_file:
            lines.append(self.session_file)
        self.detail("\n".join(lines), "slash_sessions")

    def show_skills(self, back):
        self.skills_back = back
        self.list_page("skills", [])
        if self.rpc:
            self.notice = self.tr("正在读取技能…")
            self.send("get_commands")
        else:
            self.notice = self.tr("Pi 已退出，请从会话列表重新打开")

    def insert_command(self, command):
        draft = "" if self.draft.strip() == "/skill" else self.draft
        self.draft = f"/{command} {draft}"
        self.cursor = len(self.draft)
        self.recalled_inputs = ()
        self.notice = ""
        self.page = "chat"

    def battery_label(self):
        now = monotonic()
        if now >= self.next_battery_read:
            self.next_battery_read = now + 15
            self.battery = None
            for supply in Path("/sys/class/power_supply").glob("*"):
                try:
                    if (supply / "type").read_text().strip() == "Battery":
                        percent = int((supply / "capacity").read_text())
                        if 0 <= percent <= 100:
                            self.battery = f"{percent}%"
                            break
                except (OSError, ValueError):
                    continue
        label = "Battery" if self.settings.get("language") == "en" else "电量"
        return f"{label} {self.battery or '—'}"

    def model_labels(self):
        model = self.model or {}
        name = model.get("id") or model.get("name") or "—"
        level = self.thinking_level or "—"
        return [self.tr("模型 {}").format(name), self.tr("思考等级 {}").format(level)]

    def usage_labels(self):
        en = self.settings.get("language") == "en"
        tokens = self.stats.get("tokens") or {}
        context = self.stats.get("contextUsage") or {}
        window = context.get("contextWindow") or (self.model or {}).get("contextWindow")

        def count(value):
            if value is None:
                return "—"
            if value < 1000:
                return str(value)
            for scale, unit in ((1000, "K"), (1000000, "M"), (1000000000, "B")):
                scaled = round(value / scale, 1)
                if scaled < 1000 or unit == "B":
                    return f"{scaled:.1f}".removesuffix(".0") + unit

        pages = []
        if tokens:
            read, write = count(tokens.get("cacheRead")), count(tokens.get("cacheWrite"))
            pages.append(f"Cache R {read} W {write}" if en else f"缓存 读 {read} 写 {write}")
            used = f"↑{count(tokens.get('input'))} ↓{count(tokens.get('output'))}"
            cost = self.stats.get("cost")
            pages.append(used if cost is None else f"{used}  ${cost:.3f}")
        if window:
            label = "Context" if en else "上下文"
            used = count(context.get("tokens"))
            percent = context.get("percent")
            suffix = ""
            if percent is not None:
                amount = "<0.1" if 0 < percent < 0.1 else f"{percent:.1f}".removesuffix(".0")
                suffix = f" {amount}%"
            pages.append(f"{label} {used}/{count(window)}{suffix}")
        return pages

    def response(self, event):
        command, fields = self.pending.pop(event.get("id"), ("", {}))
        if command == "get_session_stats":
            self.stats = (event.get("data") or {}) if event.get("success") else {}
            if self.page == "detail" and self.detail_back == "slash_sessions":
                offset = self.offset
                self.show_session_info()
                self.offset = min(offset, max(0, len(self.detail_lines(self.screen)) - 7))
            return
        if not event.get("success"):
            self.notice = str(event.get("error") or self.tr("Pi 命令失败"))
            if command == "set_model":
                self.page = "chat"
            if command in {"prompt", "abort", "get_state", "get_messages", "compact"}:
                self.busy = False
            return
        data = event.get("data") or {}
        if command == "get_state":
            self.model = data.get("model")
            self.thinking_level = data.get("thinkingLevel")
            self.session_file = data.get("sessionFile")
            self.session_name = data.get("sessionName") or self.tr("新会话")
            self.busy = bool(data.get("isStreaming") or data.get("isCompacting"))
            self.send("get_session_stats")
            if self.notice == self.tr("正在启动 Pi…"):
                self.notice = "" if data.get("model") else self.tr("按 / 打开 Pi 原生命令，再执行 /login")
            if self.session_file:
                if Path(self.session_file).is_file():
                    self.remember_project()
                files = self.settings.setdefault("session_files", {})
                if (files.get(str(self.cwd)) != self.session_file
                        or self.settings.get("last_project") != str(self.cwd)):
                    self.settings["last_project"] = str(self.cwd)
                    files[str(self.cwd)] = self.session_file
                    self.store()
        elif command == "get_messages":
            self.clear_messages()
            for message in data.get("messages", []):
                self.append_message(message)
                if message.get("role") == "assistant":
                    for block in message.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "toolCall":
                            self.add_tool(block.get("id"), block.get("name"), block.get("arguments"), historical=True)
                elif message.get("role") == "toolResult":
                    self.finish_tool(message.get("toolCallId"), message, message.get("isError", False))
        elif command == "get_commands":
            commands = data.get("commands", [])
            self.prompt_templates = sorted(
                {item["name"] for item in commands if item.get("source") == "prompt" and item.get("name")},
                key=str.casefold,
            )
            if self.page == "slash_menu":
                self.slash_menu(refresh=False)
            elif self.page == "skills":
                names = {item["name"] for item in commands
                         if item.get("source") == "skill" and str(item.get("name", "")).startswith("skill:")}
                self.rows = [(name.removeprefix("skill:"), name) for name in sorted(names, key=str.casefold)]
                self.selected = 0
                self.notice = "" if self.rows else self.tr("当前会话没有可用技能")
        elif command == "get_available_thinking_levels" and self.page == "thinking":
            levels = data.get("levels", [])
            self.rows = [(f"{'* ' if level == self.thinking_level else ''}{self.tr(level)}", level)
                         for level in levels]
            self.selected = levels.index(self.thinking_level) if self.thinking_level in levels else 0
            self.notice = "" if self.rows else self.tr("没有可用的思考等级")
        elif command == "set_thinking_level":
            self.thinking_level = fields["level"]
            self.send("get_state")
            if self.page == "thinking":
                self.page = "chat"
                self.notice = self.tr("思考等级 {}").format(self.tr(self.thinking_level))
        elif command == "compact":
            self.busy = False
            self.notice = self.tr("上下文已压缩")
            self.send("get_session_stats")
        elif command == "get_available_models" and self.page == "models":
            current = self.model or {}
            models = sorted(data.get("models", []), key=lambda model: (model["provider"], model["id"]))
            self.rows = []
            for index, model in enumerate(models):
                provider, ident = model["provider"], model["id"]
                active = (provider, ident) == (current.get("provider"), current.get("id"))
                self.rows.append((f"{'* ' if active else ''}{provider}/{ident}", model))
                if active:
                    self.selected = index
            if not self.rows:
                self.notice = self.tr("无可用模型。返回对话，按 / 执行 /login。")
        elif command == "set_model":
            self.model = data
            self.stats.pop("contextUsage", None)
            self.send("get_state")
            self.page = "chat"
            self.flash(self.tr("已切换到 {}").format(fields["modelId"]))
        elif command == "prompt":
            value = fields["message"]
            self.remember_input(value)
            if self.draft == value and not self.recalled_inputs:
                self.draft, self.cursor = "", 0
        elif command == "set_session_name":
            self.session_name = fields["name"]
            self.flash("已重命名")
        elif command == "abort":
            self.busy = False

    def append_message(self, message):
        role = message.get("role")
        if role in {"user", "assistant"}:
            value = message_text(message)
            if value:
                self.messages.append((role, value))
                if role == "user":
                    self.remember_input(value)
        if message.get("errorMessage"):
            self.notice = str(message["errorMessage"])

    def add_tool(self, ident, name, args, *, historical=False):
        command = args.get("command") if isinstance(args, dict) else None
        command = command if name == "bash" and isinstance(command, str) else ""
        summary = " ".join(command.split())
        self.messages.append(("tool", f"$ {summary}" if summary else f"> {name or 'tool'}"))
        if ident:
            self.tool_messages[len(self.messages) - 1] = ident
            self.tool_calls[ident] = {
                "command": command or name or "tool",
                "status": "状态未知" if historical else "执行中",
                "output": "",
            }

    def finish_tool(self, ident, result, failed):
        if ident in self.tool_calls:
            self.tool_calls[ident].update(status="执行失败" if failed else "已完成",
                                         output=message_text(result)[-30000:])

    def event(self, event):
        kind = event.get("type")
        if kind == "response":
            self.response(event)
        elif kind == "closed":
            self.busy = False
            self.notice = self.notice or self.tr("Pi 已退出")
            self.stop()
            self.page = "chat"
        elif kind == "stderr":
            self.notice = event["message"]
        elif kind == "thinking_level_changed":
            self.thinking_level = event.get("level")
        elif kind == "agent_start":
            self.busy = True
        elif kind == "agent_end" and not event.get("willRetry"):
            # Releases before agent_settled still report agent_end.
            self.busy = False
            self.send("get_session_stats")
        elif kind == "agent_settled":
            self.busy = False
            self.send("get_state")
        elif kind == "message_start" and event.get("message", {}).get("role") == "assistant":
            self.stream.clear()
            self.stream_count = 0
        elif kind == "message_update":
            update = event.get("assistantMessageEvent", {})
            if update.get("type") == "text_delta":
                index = update.get("contentIndex", 0)
                self.stream[index] = self.stream.get(index, "") + update.get("delta", "")
        elif kind == "message_end":
            message = event.get("message", {})
            if message.get("role") == "assistant":
                value = message_text(message)
                shown = self.stream_text()[:self.stream_count]
                if self.display_value("typewriter") != "off" and value:
                    revealed = len(shown) if value.startswith(shown) else 0
                    if revealed < len(value):
                        if not self.typing_queue:
                            self.typing_count = revealed
                        self.typing_queue.append(len(self.messages))
                self.stream.clear()
                self.stream_count = 0
            self.append_message(message)
        elif kind == "tool_execution_start":
            self.running_tools[event.get("toolCallId")] = event.get("toolName") or "tool", monotonic()
            self.add_tool(event.get("toolCallId"), event.get("toolName"), event.get("args"))
        elif kind == "tool_execution_update":
            call = self.tool_calls.get(event.get("toolCallId"))
            if call:
                call["output"] = message_text(event.get("partialResult", {}))[-30000:]
        elif kind == "tool_execution_end":
            self.running_tools.pop(event.get("toolCallId"), None)
            self.finish_tool(event.get("toolCallId"), event.get("result", {}), event.get("isError", False))
            self.tools.append((event.get("toolName", ""), message_text(event.get("result", {}))[-3000:]))
        elif kind == "extension_ui_request":
            if event.get("method") == "notify":
                self.notice = str(event.get("message", ""))
            elif event.get("method") in {"confirm", "select", "input", "editor"}:
                self.dialogs.append(event)
                if not self.dialog:
                    self.next_dialog()

    def next_dialog(self):
        self.dialog = self.dialogs.popleft() if self.dialogs else None
        if not self.dialog:
            self.page = "chat"
            return
        title = str(self.dialog.get("title", ""))
        method = self.dialog["method"]
        if method == "select":
            self.list_page("dialog_select", [(str(x), {"value": x})
                                             for x in self.dialog.get("options", [])])
        elif method == "confirm":
            message = str(self.dialog.get("message", ""))
            question = "\n".join(part for part in (title, message) if part)
            lines = list(self.screen.lines(question))[:4]
            self.list_page("dialog_confirm", [(line, {}) for line in lines] + [
                (self.tr("取消"), {"confirmed": False}), (self.tr("确认"), {"confirmed": True}),
            ])
            self.selected = len(lines)
        else:
            self.edit(f"dialog_{method}", str(self.dialog.get("prefill") or ""), title)

    def answer(self, **fields):
        if not self.dialog:
            return
        if self.rpc:
            try:
                self.rpc.write({"type": "extension_ui_response", "id": self.dialog["id"], **fields})
            except OSError:
                self.notice = self.tr("无法向 Pi 返回输入")
        self.next_dialog()

    def clear_messages(self):
        self.messages.clear()
        self.stream.clear()
        self.typing_queue.clear()
        self.typing_count = self.stream_count = 0
        self.tool_calls.clear()
        self.tool_messages.clear()
        self.tool_rows.clear()
        self.input_history.clear()
        self.recalled_inputs = ()
        self.wrapped_messages.clear()
        self.wrapped_count = 0
        self.wrapped_stream = None
        self.history_lines = ()

    def stream_text(self):
        return "".join(value for _, value in sorted(self.stream.items()))

    def advance_typewriter(self):
        now = monotonic()
        elapsed = min(now - self.typing_time, 0.1)
        self.typing_time = now
        rate = TYPEWRITER_RATES[self.display_value("typewriter")]
        if not rate:
            return self.skip_typewriter()
        if not self.typing_queue and not self.stream:
            self.typing_credit = 0.0
            return False
        budget, self.typing_credit = divmod(self.typing_credit + rate * elapsed, 1)
        budget = int(budget)
        changed = False
        while budget and self.typing_queue:
            remaining = len(self.messages[self.typing_queue[0]][1]) - self.typing_count
            used = min(budget, remaining)
            self.typing_count += used
            budget -= used
            changed = changed or bool(used)
            if self.typing_count == len(self.messages[self.typing_queue[0]][1]):
                self.typing_queue.popleft()
                self.typing_count = 0
        if budget and self.stream and not self.typing_queue:
            visible = min(self.stream_count + budget, sum(map(len, self.stream.values())))
            changed = changed or visible != self.stream_count
            self.stream_count = visible
        return changed

    def skip_typewriter(self):
        visible = sum(map(len, self.stream.values()))
        changed = bool(self.typing_queue) or visible != self.stream_count
        self.typing_queue.clear()
        self.typing_count = 0
        self.stream_count = visible
        return changed

    def chat_lines(self, screen):
        layout = self.display_value("chat_font_size"), self.display_value("render_markdown")
        if self.wrapped_layout != layout:
            self.wrapped_layout = layout
            self.tool_rows.clear()
            self.wrapped_messages.clear()
            self.wrapped_count = 0
        limit = self.typing_queue[0] if self.typing_queue else len(self.messages)
        for index in range(self.wrapped_count, limit):
            role, value = self.messages[index]
            if role == "tool":
                font = screen.chat_fonts[layout[0]][0]
                if index in self.tool_messages:
                    self.tool_rows[len(self.wrapped_messages)] = self.tool_messages[index]
                    value = "[+] " + value
                summary = screen.clip(value, WIDTH - 16, font)
                self.wrapped_messages.append((role, [(summary, "body", font, font.getlength(summary))]))
            else:
                self.wrapped_messages.extend(screen.message_lines(role, value, *layout))
        self.wrapped_count = limit
        if self.typing_queue:
            active = self.messages[limit][1][:self.typing_count]
        else:
            active = self.stream_text()
            if self.display_value("typewriter") != "off":
                active = active[:self.stream_count]
        if not active:
            self.wrapped_stream = None
            return self.wrapped_messages
        key = layout, active
        if self.wrapped_stream is None or self.wrapped_stream[0] != key:
            self.wrapped_stream = key, list(screen.message_lines("assistant", active, *layout))
        return self.wrapped_messages + self.wrapped_stream[1]

    def enter_history(self):
        self.history_lines = tuple(self.chat_lines(self.screen))
        self.history_selected = len(self.history_lines) - 1
        self.scroll = 0
        self.page = "history"

    def scroll_history(self, key):
        if key.code in (ESC, TAB):
            self.scroll = 0
            self.history_lines = ()
            self.page = "chat"
        elif key.code == ENTER and not key.repeat and not key.control:
            call = self.tool_calls.get(self.tool_rows.get(self.history_selected))
            if call:
                status = self.tr(call["status"])
                self.detail(f"{call['command']}\n\n{status}\n{call['output']}", "history")
        elif not key.control and key.code in LIST_STEPS and self.history_lines:
            rows = self.history_rows()
            step = LIST_STEPS[key.code]
            if key.code in (PAGE_UP, PAGE_DOWN):
                step = -rows if key.code == PAGE_UP else rows
            last = len(self.history_lines) - 1
            self.history_selected = max(0, min(last, self.history_selected + step))
            bottom = last - self.scroll
            if self.history_selected < bottom - rows + 1:
                self.scroll = last - self.history_selected - rows + 1
            elif self.history_selected > bottom:
                self.scroll = last - self.history_selected

    def can_repeat(self, key):
        if key.alt or key.control:
            return False
        if key.code == BACKSPACE:
            return self.page == "chat" or self.page in TEXT_FIELDS
        if self.page in LIST_PAGES or self.page in {"history", "detail"}:
            return key.code in LIST_STEPS
        return key.code in CHAT_REPEAT_KEYS and self.page == "chat" and not self.composition()[0]

    def remember_input(self, value):
        if value.strip() and (not self.input_history or self.input_history[-1] != value):
            self.input_history.append(value)

    def recall_input(self, key):
        if not self.recalled_inputs:
            if key == DOWN:
                self.cursor = len(self.draft)
                return
            if self.draft and self.cursor:
                self.cursor = 0
                return
            if not self.input_history:
                return
            self.recalled_inputs = tuple(self.input_history)
            self.recall_index = len(self.recalled_inputs)
            self.recall_draft = self.draft, self.cursor
        index = self.recall_index + (-1 if key == UP else 1)
        if index == len(self.recalled_inputs):
            self.draft, self.cursor = self.recall_draft
            self.recalled_inputs = ()
        elif 0 <= index < len(self.recalled_inputs):
            self.recall_index = index
            self.draft = self.recalled_inputs[index]
            self.cursor = 0 if key == UP else len(self.draft)

    def composition(self):
        return self.ime.view() if self.ime and self.chinese else ("", [], 0)

    def input_mode(self):
        if not self.chinese or not self.ime:
            return "EN"
        options = self.ime.options
        return ("双" if options.scheme == "double" else "") + ("简" if options.script == "simplified" else "繁")

    def insert(self, value):
        if value:
            self.recalled_inputs = ()
            self.draft = self.draft[:self.cursor] + value + self.draft[self.cursor:]
            self.cursor += len(value)

    def enable_pinyin(self):
        options = self.pinyin_options()
        if self.ime and self.ime.options == options:
            self.chinese = True
            self.ime_notice = ""
            return
        if self.working:
            return
        self.chinese = True
        self.ime_notice = self.tr("正在初始化拼音…")
        if self.ime_pending:
            return
        previous, self.ime = self.ime, None
        self.ime_pending = True

        def prepare():
            if previous is None:
                return Pinyin(CONFIG / "rime", options)
            try:
                return previous.configure(options)
            except Exception:
                previous.close()
                raise

        self.background("ime", prepare)

    def chat_menu(self):
        self.list_page("chat_menu", [
            (self.tr("返回项目首页"), "home"),
            (self.tr("翻看聊天记录"), "history"), (self.tr("切换模型"), "models"),
            (self.tr("Pi 设置"), "pi_settings"), (self.tr("输入法设置"), "input"),
            (self.tr("显示设置"), "display"),
            (self.tr("选择技能"), "skills"),
            (self.tr("Pi 原生命令 / 登录"), "native"),
            (self.tr("会话列表"), "sessions"), (self.tr("重命名会话"), "rename"),
            (self.tr("查看最近工具输出"), "tools"),
        ])

    def handle_ime(self, key, insert, preedit, *, path=False):
        if key.control and key.code == 57:
            if not key.repeat:
                if self.chinese:
                    if self.ime:
                        self.ime.clear()
                    self.chinese = False
                    self.ime_notice = ""
                else:
                    self.enable_pinyin()
            return True
        if self.ime_pending and self.chinese:
            return bool(key.text) or key.code == ENTER
        if not self.chinese or not self.ime:
            return False
        if path and preedit and key.text in PATH_PUNCTUATION:
            _, value = self.ime.key(ord(" "))
            insert(value)
            return bool(self.composition()[0])
        code = None
        if preedit:
            code = {ESC: 0xff1b, BACKSPACE: 0xff08, ENTER: 0xff0d,
                    PAGE_UP: 0xff55, PAGE_DOWN: 0xff56, UP: 0xff55, DOWN: 0xff56,
                    LEFT: 0xff51, RIGHT: 0xff53}.get(key.code)
        if code is None and len(key.text) == 1 and ((key.text.isascii() and key.text.islower()) or preedit):
            code = ord(key.text)
        if code is None:
            return False
        handled, value = self.ime.key(code)
        insert(value)
        return bool(handled or preedit or value)

    def edit_chat(self, key):
        preedit, _, _ = self.composition()
        if (key.text == "/" and not self.draft and not preedit and not key.repeat
                and not (self.chinese and self.ime_pending)):
            self.slash_menu()
            return
        if self.handle_ime(key, self.insert, preedit):
            return
        if key.code == ENTER and not key.repeat:
            self.prompt()
        elif key.code == ESC and not key.repeat and self.busy:
            self.send("abort")
        elif key.code == ESC and not key.repeat:
            self.skip_typewriter()
        elif key.code == TAB and not key.repeat:
            self.chat_menu()
        elif key.code == BACKSPACE and self.cursor:
            self.recalled_inputs = ()
            self.draft = self.draft[:self.cursor - 1] + self.draft[self.cursor:]
            self.cursor -= 1
        elif key.code == LEFT:
            self.cursor = max(0, self.cursor - 1)
        elif key.code == RIGHT:
            self.cursor = min(len(self.draft), self.cursor + 1)
        elif not key.control and key.code in {UP, DOWN}:
            self.recall_input(key.code)
        elif not key.control and key.code == PAGE_UP:
            self.enter_history()
        elif key.text and len(self.draft) < 8000:
            text = self.ime.literal(key.text) if self.ime and self.chinese else key.text
            self.insert(text)

    def handle(self, key):
        if not key.repeat and not key.released:
            self.toast = ""
        if key.alt and self.page not in {"native", "core_install"}:
            return
        if self.page == "native":
            if key.control and key.code == CTRL_Q:
                if not key.repeat:
                    self.finish_native()
            else:
                self.native.key(key)
        elif self.page == "core_update":
            if self.update_finished and key.code == ESC:
                self.updater.close()
                self.updater = None
                self.home()
            elif not self.update_finished and not self.working and key.code != ESC:
                self.updater.key(key)
        elif self.page == "history":
            self.scroll_history(key)
        elif self.page == "chat":
            self.edit_chat(key)
        elif self.page == "core_install":
            if self.update_finished and key.code == ESC:
                self.updater.close()
                self.updater = None
                self.check()
            elif not self.update_finished:
                self.updater.key(key)
        elif self.page == "install":
            if (key.code == ENTER or key.text == "6") and not key.repeat:
                self.start_core_install()
            elif key.text == "7":
                self.edit("binary", str(HOME) + "/", self.tr("Pi 可执行文件的绝对路径"))
            elif key.text == "8":
                self.check()
            elif key.code == ESC:
                self.active = False
        elif self.page == "check":
            if key.code == ESC:
                self.active = False
        elif self.page == "detail":
            if key.code == ESC:
                if self.detail_back == "workspace":
                    self.workspace()
                elif self.detail_back == "sessions":
                    self.sessions()
                elif self.detail_back == "trash":
                    self.trash()
                elif self.detail_back == "settings":
                    self.preferences()
                elif self.detail_back == "pi_settings":
                    self.pi_settings(self.pi_settings_from_chat, focus="core")
                elif self.detail_back == "slash_sessions":
                    self.slash_sessions()
                elif self.detail_back == "home":
                    self.home()
                else:
                    self.page = self.detail_back
            elif not key.control and key.code in LIST_STEPS:
                step = LIST_STEPS[key.code]
                self.offset = max(0, min(self.offset + step, len(self.detail_lines(self.screen)) - 7))
        elif self.page in TEXT_FIELDS:
            self.handle_field(key)
        else:
            self.handle_list(key)

    def rename_file(self, path, name):
        # A separate RPC keeps list edits out of chat history and recent sessions.
        if not valid_session(path, self.cwd):
            return False
        rpc = RPC(self.core, self.cwd, path)
        try:
            ident = rpc.send("set_session_name", name=name)
            deadline = monotonic() + 15
            while monotonic() < deadline:
                event = rpc.events.get(timeout=max(0, deadline - monotonic()))
                if event.get("type") == "closed":
                    return False
                if event.get("type") == "response" and event.get("id") == ident:
                    if not event.get("success") and event.get("error"):
                        raise RuntimeError(event["error"])
                    return event.get("success")
            return False
        except Empty:
            return False
        finally:
            rpc.close()

    def handle_field(self, key):
        if self.page == "rename" and self.working:
            return
        page = self.page
        path = page in PATH_FIELDS
        if self.handle_ime(key, self.insert_field, self.composition()[0], path=path):
            return
        if key.code == ESC:
            if page.startswith("dialog_"):
                self.answer(cancelled=True)
            elif page == "path":
                self.workspace()
            elif page == "rename" and self.rename_back == "sessions":
                self.sessions()
            elif page == "rename" and self.rename_back == "slash_sessions":
                self.slash_sessions()
            else:
                self.page = "install" if page == "binary" else "chat_menu"
        elif key.code == BACKSPACE and self.field_cursor:
            cursor = self.field_cursor
            self.field = self.field[:cursor - 1] + self.field[cursor:]
            self.field_cursor -= 1
        elif key.code == LEFT:
            self.field_cursor = max(0, self.field_cursor - 1)
        elif key.code == RIGHT:
            self.field_cursor = min(len(self.field), self.field_cursor + 1)
        elif key.code == ENTER and not key.repeat:
            if page.startswith("dialog_"):
                self.answer(value=self.field)
            elif self.field.strip():
                if page == "path":
                    self.project(Path(self.field.strip()))
                elif page == "binary":
                    self.check(self.field.strip())
                elif page == "rename" and self.rename_back == "sessions":
                    path, name = self.rename_path, self.field.strip()
                    self.notice = self.tr("正在重命名…")
                    self.background("rename", lambda: self.rename_file(path, name))
                elif page == "rename":
                    self.send("set_session_name", name=self.field.strip())
                    self.page = "chat"
        elif key.text:
            value = self.ime.literal(key.text) if self.ime and self.chinese and not path else key.text
            self.insert_field(value)

    def insert_field(self, value):
        value = value[:max(0, 4096 - len(self.field))]
        cursor = self.field_cursor
        self.field = self.field[:cursor] + value + self.field[cursor:]
        self.field_cursor += len(value)

    def handle_list(self, key):
        page = self.page
        if self.rows and page in {"settings", "chat_menu", "sessions", "trash", "workspace",
                                  "display_settings", "input_settings", "pi_settings", "resume_session"}:
            self.positions[self.position_key(page)] = self.rows[self.selected][1], self.selected
        if (page == "home" and self.display_value("home_keys") and key.text in HOME_KEYS
                and not key.repeat and not key.control):
            self.open_home_menu(self.rows[int(key.text) - 1][1])
            return
        if key.code == ESC:
            if page.startswith("dialog_"):
                self.answer(cancelled=True)
            elif page == "home":
                self.active = False
            elif page == "chat_menu":
                self.page = "chat"
                if self.chinese:
                    self.enable_pinyin()
            elif page == "skills":
                if self.skills_back == "slash_menu":
                    self.slash_menu()
                elif self.skills_back == "chat_menu":
                    self.chat_menu()
                else:
                    self.page = "chat"
                    self.notice = ""
            elif page == "slash_menu":
                self.page = "chat"
            elif page in {"templates", "thinking", "slash_sessions"}:
                self.slash_menu()
            elif page in {"resume_session", "confirm_compact"}:
                self.slash_sessions()
            elif page == "models":
                if self.models_back == "pi_settings":
                    self.pi_settings(True, focus="/model")
                elif self.models_back == "slash_menu":
                    self.slash_menu()
                else:
                    self.chat_menu()
            elif page == "pi_settings":
                if self.pi_settings_from_chat:
                    self.chat_menu()
                else:
                    self.preferences()
            elif page == "input_choice":
                self.input_settings(focus=self.input_setting_key)
            elif page == "input_settings":
                if self.input_settings_back == "chat_menu":
                    self.chat_menu()
                else:
                    self.preferences()
            elif page == "browse":
                self.workspace()
            elif page == "workspace" and self.workspace_target == "default":
                self.workspace_target = "open"
                self.preferences()
            elif page == "language":
                self.preferences()
            elif page == "display_settings":
                self.chat_menu() if self.display_from_chat else self.preferences()
            elif page == "display_choice":
                self.display_preferences(self.display_from_chat, focus=self.display_setting_key)
            elif page == "purge_session":
                self.trash()
            elif page == "trash":
                self.sessions()
            else:
                self.home()
            return
        step = LIST_STEPS.get(key.code) if not key.control else None
        if step and self.rows:
            self.selected = max(0, min(len(self.rows) - 1, self.selected + step))
            return
        if page in {"workspace", "browse"} and key.text == "7" and not key.repeat:
            self.edit("path", "", self.tr("绝对路径或 ~/…"))
            return
        if not self.rows or key.repeat:
            return
        entry = self.rows[self.selected][1]
        if page == "trash" and key.text == "9":
            self.confirm_purge_all()
            return
        if page in {"sessions", "trash"} and key.text == "8" and isinstance(entry, Path):
            if page == "trash":
                self.confirm_purge(entry)
            else:
                self.change_session_file(entry)
            return
        if page == "sessions" and key.text == "7" and isinstance(entry, Path):
            self.rename_path = entry
            self.edit("rename", self.rows[self.selected][0], self.tr("输入该会话的新名称"))
            self.rename_back = "sessions"
            return
        if key.code != ENTER:
            return
        if page.startswith("dialog_"):
            if entry:
                self.answer(**entry)
        elif page == "home":
            self.open_home_menu(entry)
        elif page == "confirm_update":
            if entry == "update":
                self.start_core_update()
            else:
                self.home()
        elif page == "workspace":
            self.project(entry) if entry else self.browse(HOME)
        elif page == "browse":
            self.project(entry) if self.selected == 0 else self.browse(entry)
        elif page == "sessions":
            self.trash() if entry == "trash" else self.start(entry)
        elif page == "trash":
            self.change_session_file(entry, restore=True)
        elif page == "purge_session":
            if isinstance(entry, Path):
                self.change_session_file(entry, permanent=True)
            elif isinstance(entry, tuple):
                self.purge_all(entry)
            elif entry == "cancel":
                self.trash()
        elif page == "settings":
            self.open_preference(entry)
        elif page == "pi_settings":
            self.open_pi_setting(entry)
        elif page == "input_settings":
            self.input_choices(entry)
        elif page == "input_choice":
            self.save_input_choice(entry)
        elif page == "language":
            self.settings["language"] = entry
            self.store(feedback=True)
            self.preferences()
        elif page == "display_settings":
            self.display_choices(entry)
        elif page == "display_choice":
            self.settings[self.display_setting_key] = entry
            self.display_preferences(self.display_from_chat, focus=self.display_setting_key)
            self.store(feedback=True)
        elif page == "chat_menu":
            self.open_chat_menu(entry)
        elif page == "slash_menu":
            if entry == "skills":
                self.show_skills("slash_menu")
            elif entry == "models":
                self.models(back="slash_menu")
            elif entry == "thinking":
                self.thinking_menu()
            elif entry == "sessions":
                self.slash_sessions()
            elif entry == "templates":
                self.list_page("templates", [(f"/{name}", name) for name in self.prompt_templates])
            else:
                self.start_native(from_chat=True)
        elif page in {"skills", "templates"}:
            self.insert_command(entry)
        elif page == "thinking" and not any(command == "set_thinking_level" for command, _ in self.pending.values()):
            self.send("set_thinking_level", level=entry)
        elif page == "slash_sessions":
            self.open_slash_session(entry)
        elif page == "resume_session":
            if self.session_file and entry == Path(self.session_file):
                self.page = "chat"
            else:
                self.start(entry, chinese=self.chinese)
        elif page == "confirm_compact":
            if entry and self.rpc and not self.busy:
                self.page = "chat"
                self.busy = True
                self.notice = self.tr("正在压缩上下文…")
                self.send("compact")
            else:
                self.slash_sessions()
        elif page == "models" and not any(command == "set_model" for command, _ in self.pending.values()):
            self.send("set_model", provider=entry["provider"], modelId=entry["id"])

    def open_home_menu(self, action):
        self.workspace_target = "open"
        if action == "continue":
            recent = self.settings.get("recent", [])
            project = self.settings.get("last_project") or (recent[0] if recent else None)
            if project and Path(project).is_dir():
                session = self.settings.get("session_files", {}).get(project)
                self.project(Path(project), resume=Path(session) if session else None)
            else:
                self.workspace()
                if project:
                    self.flash("上次会话不可用", error=True)
        elif action == "workspace":
            self.browse(HOME)
        elif action == "recent":
            self.workspace()
        elif action == "default":
            directory = self.settings.get("default_directory")
            if directory:
                self.project(Path(directory))
            else:
                self.workspace_target = "default"
                self.workspace()
        elif action == "native":
            self.start_native(from_chat=False)
        elif action == "settings":
            self.preferences()
        elif action == "core_update":
            self.list_page("confirm_update", [(self.tr("取消"), "cancel"), (self.tr("升级 Pi"), "update")])

    def open_preference(self, action):
        if action == "language":
            self.list_page("language", [(self.tr("简体中文"), "zh"), ("English", "en")])
            self.selected = int(self.settings.get("language") == "en")
        elif action == "input":
            self.input_settings_back = "settings"
            self.input_settings()
        elif action == "pi_settings":
            self.pi_settings(False)
        elif action == "display":
            self.display_preferences(False)
        elif action == "directory":
            self.workspace_target = "default"
            self.workspace()
        elif action == "clear":
            self.settings.pop("default_directory", None)
            self.store(feedback=True)
            self.preferences()

    def open_chat_menu(self, action):
        if action == "history":
            self.enter_history()
        elif action == "models":
            self.models()
        elif action == "skills":
            self.show_skills("chat_menu")
        elif action == "pi_settings":
            self.pi_settings(True)
        elif action == "input":
            self.input_settings_back = "chat_menu"
            self.input_settings()
        elif action == "display":
            self.display_preferences(True)
        elif action == "native":
            self.start_native(from_chat=True)
        elif action == "rename" and self.rpc:
            self.edit("rename", self.session_name if self.session_file else "", self.tr("输入新的会话名称"))
        elif action == "tools":
            details = "\n\n".join(f"{name}\n{value}" for name, value in self.tools)
            self.detail(details or self.tr("当前没有工具输出"), "chat_menu")
        elif action in {"sessions", "home"}:
            if self.busy:
                self.page = "chat"
                self.notice = self.tr("请先按 Esc 停止当前任务")
                return
            if action == "sessions" and self.session_file:
                self.positions[self.position_key("sessions")] = Path(self.session_file), 0
            self.stop()
            self.sessions() if action == "sessions" else self.home()


def detect_only(path):
    try:
        return validate_pi(path), ""
    except Exception as exc:
        return None, str(exc)


def main():
    if os.geteuid() == 0:
        raise SystemExit("Card Pi requires a non-root account")
    app = App()

    def stop_signal(_signum, _frame):
        app.active = False

    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    held_escape = {}
    modifiers = {}
    held_keys = {}
    try:
        with ExitStack() as stack, open_display() as (display, pixels):
            devices, cardputer = keyboard_fds(stack)
            dirty = True
            ticker_start = monotonic()
            ticker_frame = None
            while app.active:
                app.ticker_time = monotonic() - ticker_start
                cycle, elapsed = divmod(app.ticker_time, TICKER_PERIOD)
                frame = (cycle, max(0, int((elapsed - TICKER_PERIOD + TICKER_SLIDE) / 0.035)))
                if frame != ticker_frame:
                    ticker_frame = frame
                    if app.page not in {"native", "core_update", "core_install", "history"}:
                        dirty = True
                if app.update():
                    dirty = True
                if dirty:
                    display.show(pixels, app.screen.render(app))
                    dirty = False
                for device, key in read_keys(devices, 0.035, modifiers, cardputer):
                    identity = device, key.code
                    if key.code == ESC:
                        if key.released and device in held_escape:
                            pressed_at = held_escape.pop(device)
                            if monotonic() - pressed_at >= 1.0:
                                app.active = False
                            else:
                                app.handle(key)
                        elif not key.released and not key.repeat:
                            held_escape[device] = monotonic()
                    elif key.released:
                        held_keys.pop(identity, None)
                    elif key.repeat and identity in held_keys:
                        continue
                    elif app.can_repeat(key):
                        if not key.repeat:
                            app.handle(key)
                            held_keys[identity] = monotonic() + 0.30, app.page
                    else:
                        app.handle(key)
                    dirty = True
                now = monotonic()
                for identity, (deadline, page) in list(held_keys.items()):
                    device, code = identity
                    if device not in devices or app.page != page:
                        del held_keys[identity]
                    elif now >= deadline and app.can_repeat(KeyPress(code)):
                        held_keys[identity] = now + 0.09, page
                        app.handle(KeyPress(code, repeat=True))
                        dirty = True
                if any(monotonic() - when > 1.0 for when in held_escape.values()):
                    app.active = False
    finally:
        if app.native:
            app.native.close()
        if app.updater:
            app.updater.close()
        app.stop()
        if app.ime:
            app.ime.close()
