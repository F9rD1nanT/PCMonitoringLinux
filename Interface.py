import asyncio
import logging
from collections import deque
from concurrent.futures import Future
from datetime import datetime
from inspect import signature
from math import ceil, floor
from queue import Empty, Queue
from socket import AF_INET, AF_INET6
from threading import Thread
from time import monotonic

from dbus_next.aio.message_bus import MessageBus
from dbus_next.constants import MessageType, PropertyAccess
from dbus_next.errors import DBusError
from dbus_next.message import Message
from dbus_next.service import ServiceInterface, dbus_property, method
from dbus_next.signature import Variant

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError as error:
    if __name__ == "__main__":
        raise SystemExit(f"Для запуска интерфейса нужен Tk 8.6: {error}") from None
    raise

from main import get_hardware_info, get_sensor_data

BACKGROUND = "#2d353b"
PANEL = "#343f44"
INSET = "#273136"
BORDER = "#4a5759"
TEXT = "#d3c6aa"
MUTED = "#a6b0a0"
GREEN = "#a7c080"
TEAL = "#83c092"
ORANGE = "#e69875"
ERROR = "#e67e80"
EMPTY = "Недоступно"
AUTOMATIC = "Автовыбор"
PLOT_BACKGROUND = "#273136"
GRID = "#435057"
HISTORY_SECONDS = 90


TRAY_WATCHER = "org.kde.StatusNotifierWatcher"
TRAY_WATCHER_PATH = "/StatusNotifierWatcher"
TRAY_ITEM_PATH = "/StatusNotifierItem"
TRAY_MENU_PATH = "/MenuBar"
TRAY_ICON = "utilities-system-monitor"


def dbus_signature(*input_types, output=""):
    # dbus-next читает сигнатуры из аннотаций. Передаём ему строки D-Bus
    # при регистрации, сохраняя обычные типы Python для редактора.
    def apply(function):
        parameters = tuple(signature(function).parameters)[1:]  # Пропускаем self.
        annotations = dict(zip(parameters, input_types, strict=True))
        if output:
            annotations["return"] = output
        function.__annotations__ = annotations
        return function

    return apply


class TrayItem(ServiceInterface):
    """Значок StatusNotifierItem, который рисует сама панель Plasma."""

    def __init__(self, actions):
        super().__init__("org.kde.StatusNotifierItem")
        self.actions = actions

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="s")
    def Category(self) -> str:
        return "ApplicationStatus"

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="s")
    def Id(self) -> str:
        return "pcmonitoringlinux"

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="s")
    def Title(self) -> str:
        return "PCMonitoringLinux"

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="s")
    def Status(self) -> str:
        return "Active"

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="s")
    def IconName(self) -> str:
        return TRAY_ICON

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="(sa(iiay)ss)")
    def ToolTip(self):
        return [TRAY_ICON, [], "PCMonitoringLinux", "Системный монитор"]

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="b")
    def ItemIsMenu(self) -> bool:
        return False

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="o")
    def Menu(self) -> str:
        return TRAY_MENU_PATH

    @method()
    @dbus_signature("i", "i")
    def Activate(self, x: int, y: int) -> None:
        self.actions.put("show")


class TrayMenu(ServiceInterface):
    """Статическое меню DBusMenu. Действия выполняет поток Tk."""

    labels = {1: "Show", 2: "Hide", 3: "Exit"}

    def __init__(self, actions):
        super().__init__("com.canonical.dbusmenu")
        self.actions = actions
        self.items = {0: {"children-display": Variant("s", "submenu")}}
        self.items.update({
            item: {"label": Variant("s", label), "enabled": Variant("b", True), "visible": Variant("b", True)}
            for item, label in self.labels.items()
        })

    @dbus_property(access=PropertyAccess.READ)
    @dbus_signature(output="u")
    def Version(self) -> int:
        return 3

    def item_properties(self, item, names):
        properties = self.items[item]
        return {name: value for name, value in properties.items() if not names or name in names}

    @method()
    @dbus_signature("i", "i", "as", output="u(ia{sv}av)")
    def GetLayout(self, parent_id: int, depth: int, names: list[str]):
        if parent_id not in self.items:
            raise DBusError("org.freedesktop.DBus.Error.InvalidArgs", "Unknown menu item")
        children = [
            Variant("(ia{sv}av)", [item, self.item_properties(item, names), []])
            for item in self.labels
        ] if parent_id == 0 and depth != 0 else []
        return [1, [parent_id, self.item_properties(parent_id, names), children]]

    @method()
    @dbus_signature("ai", "as", output="a(ia{sv})")
    def GetGroupProperties(self, ids: list[int], names: list[str]):
        return [[item, self.item_properties(item, names)] for item in (ids or self.items) if item in self.items]

    @method()
    @dbus_signature("i", output="b")
    def AboutToShow(self, item: int) -> bool:
        return False

    def send_action(self, item, event):
        if event == "clicked" and item in self.labels:
            self.actions.put(self.labels[item].lower())

    @method()
    @dbus_signature("i", "s", "v", "u")
    def Event(self, item: int, event: str, data: Variant, timestamp: int) -> None:
        self.send_action(item, event)

    @method()
    @dbus_signature("a(isvu)", output="ai")
    def EventGroup(self, events: list[tuple[int, str, Variant, int]]) -> list[int]:
        for item, event, _, _ in events:
            self.send_action(item, event)
        return [item for item, _, _, _ in events if item not in self.items]


async def maintain_tray_registration(bus, actions):
    changed = asyncio.Event()
    dbus = "org.freedesktop.DBus"
    watcher_events = ("StatusNotifierHostRegistered", "StatusNotifierHostUnregistered")

    def watcher_changed(message):
        # После перезапуска панели может понадобиться заново зарегистрировать значок.
        if message.message_type != MessageType.SIGNAL:
            return
        if message.interface == dbus and message.member == "NameOwnerChanged" and message.body[0] == TRAY_WATCHER:
            actions.put("tray-unavailable")
            changed.set()
        elif message.interface == TRAY_WATCHER and message.member in watcher_events:
            changed.set()

    bus.add_message_handler(watcher_changed)
    rules = (
        f"type='signal',sender='{dbus}',interface='{dbus}',member='NameOwnerChanged',arg0='{TRAY_WATCHER}'",
        f"type='signal',sender='{TRAY_WATCHER}',interface='{TRAY_WATCHER}',path='{TRAY_WATCHER_PATH}'",
    )
    for rule in rules:
        reply = await asyncio.wait_for(bus.call(Message(
            destination=dbus, path="/org/freedesktop/DBus", interface=dbus, member="AddMatch",
            signature="s", body=[rule],
        )), timeout=3)
        if reply.message_type == MessageType.ERROR:
            raise DBusError(reply.error_name, reply.body[0])

    changed.set()
    while True:
        await changed.wait()
        changed.clear()
        reply = await asyncio.wait_for(bus.call(Message(
            destination=TRAY_WATCHER, path=TRAY_WATCHER_PATH, interface=TRAY_WATCHER,
            member="RegisterStatusNotifierItem", signature="s", body=[TRAY_ITEM_PATH],
        )), timeout=3)
        available = False
        if reply.message_type == MessageType.METHOD_RETURN:
            reply = await asyncio.wait_for(bus.call(Message(
                destination=TRAY_WATCHER, path=TRAY_WATCHER_PATH, interface="org.freedesktop.DBus.Properties",
                member="GetAll", signature="s", body=[TRAY_WATCHER],
            )), timeout=3)
            if reply.message_type == MessageType.METHOD_RETURN:
                properties = reply.body[0]
                available = (
                    properties["IsStatusNotifierHostRegistered"].value
                    and bus.unique_name + TRAY_ITEM_PATH in properties["RegisteredStatusNotifierItems"].value
                )
        if not changed.is_set():
            actions.put("tray-available" if available else "tray-unavailable")


async def serve_tray(actions, stopped):
    bus = MessageBus()
    await asyncio.wait_for(bus.connect(), timeout=3)
    bus.export(TRAY_ITEM_PATH, TrayItem(actions))
    bus.export(TRAY_MENU_PATH, TrayMenu(actions))
    disconnected = asyncio.create_task(bus.wait_for_disconnect())
    registration = asyncio.create_task(maintain_tray_registration(bus, actions))
    try:
        done, _ = await asyncio.wait(
            (registration, disconnected, asyncio.wrap_future(stopped)),
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            task.result()
    finally:
        registration.cancel()
        if bus.connected:
            bus.disconnect()
        await asyncio.gather(registration, disconnected, return_exceptions=True)


def run_tray(actions, stopped):
    try:
        asyncio.run(serve_tray(actions, stopped))
    except Exception as error:
        logging.warning("Системный трей недоступен: %s", error)
    finally:
        actions.put("tray-unavailable")


def set_text(widget, text):
    if widget.cget("text") != text:
        widget.configure(text=text)


def known(value):
    return value if value and value != "Unknown" else EMPTY


def number(value, suffix="", precision=0):
    return f"{value:.{precision}f}{suffix}" if value is not None else EMPTY


def percent(value):
    return number(value, "%", 1)


def temperature(value):
    return number(value, " °C", 1)


def volume(value):
    return number(value / 1024**3, " ГиБ", 1) if value is not None else EMPTY


def rate(value):
    if value is None:
        return EMPTY
    for unit in ("Б/с", "КиБ/с", "МиБ/с", "ГиБ/с"):
        if abs(value) < 1024 or unit == "ГиБ/с":
            return number(value, f" {unit}", 1 if value else 0)
        value /= 1024


def used_total(used, total):
    if used is None and total is None:
        return EMPTY
    return f"{number(used, ' ГиБ', 1)} / {number(total, ' ГиБ', 1)}"


def configure_style(root):
    root.configure(background=BACKGROUND)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BACKGROUND, foreground=TEXT, font=("TkDefaultFont", 10))
    style.configure("Title.TLabel", foreground=TEXT, font=("TkDefaultFont", 19, "bold"))
    style.configure("Status.TLabel", foreground=GREEN)
    style.configure("Error.TLabel", foreground=ERROR)
    style.configure("System.TLabel", foreground=MUTED)
    style.configure("Card.TFrame", background=PANEL, bordercolor=BORDER, relief="solid", borderwidth=1)
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("Section.TButton", background=PANEL, foreground=GREEN, padding=(3, 1),
                    borderwidth=0, font=("TkDefaultFont", 13, "bold"))
    style.map("Section.TButton", background=[("active", INSET)])
    style.configure("Navigation.TButton", background=PANEL, foreground=TEXT, padding=(9, 4))
    style.map("Navigation.TButton", background=[("active", INSET)], foreground=[("active", GREEN)])
    style.configure("Caption.TLabel", background=PANEL, foreground=MUTED)
    style.configure("Extrema.TLabel", background=PANEL, foreground=MUTED,
                    font=("TkDefaultFont", 9))
    style.configure("Metric.TLabel", background=PANEL, foreground=TEXT,
                    font=("TkDefaultFont", 11, "bold"))
    style.configure("Unavailable.Metric.TLabel", foreground=MUTED)
    style.configure("Subheading.TLabel", background=PANEL, foreground=TEXT,
                    font=("TkDefaultFont", 10, "bold"))
    style.configure("TCombobox", fieldbackground=INSET, background=PANEL, foreground=TEXT,
                    arrowcolor=GREEN, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    padding=2)
    style.map("TCombobox", fieldbackground=[("readonly", INSET)], foreground=[("readonly", TEXT)],
              selectbackground=[("readonly", INSET)], selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", INSET)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", GREEN)
    root.option_add("*TCombobox*Listbox.selectForeground", INSET)
    style.configure("Treeview", background=INSET, fieldbackground=INSET, foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    rowheight=19, font=("TkDefaultFont", 9))
    style.configure("Treeview.Heading", background=PANEL, foreground=GREEN, relief="flat")
    style.map("Treeview", background=[("selected", "#4d6657")], foreground=[("selected", TEXT)])
    style.configure("Vertical.TScrollbar", background=BORDER, troughcolor=INSET, arrowcolor=MUTED,
                    bordercolor=INSET, lightcolor=BORDER, darkcolor=BORDER)
    style.map("Vertical.TScrollbar", background=[("active", "#5a6c69")])


class Series:
    """Скользящее окно для графика и экстремумы за весь сеанс."""

    def __init__(self):
        self.samples = deque(maxlen=HISTORY_SECONDS)
        self.current = None
        self.minimum = None
        self.maximum = None

    def add(self, timestamp, value):
        while self.samples and timestamp - self.samples[0][0] > HISTORY_SECONDS:
            self.samples.popleft()
        self.samples.append((timestamp, value))
        self.current = value
        if value is not None:
            self.minimum = value if self.minimum is None else min(self.minimum, value)
            self.maximum = value if self.maximum is None else max(self.maximum, value)


class Chart(tk.Canvas):
    WINDOW = HISTORY_SECONDS

    def __init__(self, parent, color, formatter, limits=None):
        super().__init__(parent, background=PLOT_BACKGROUND, width=1, height=108,
                         highlightthickness=0, borderwidth=0)
        self.color = color
        self.formatter = formatter
        self.limits = limits
        self.series = None
        self.timestamp = None
        self.plot_bounds = None
        self.points = []
        self.pointer = None
        self.area_color = "#%02x%02x%02x" % tuple(
            (background * 4 + foreground) // (5 * 257)
            for background, foreground in zip(self.winfo_rgb(PLOT_BACKGROUND), self.winfo_rgb(color))
        )
        self.bind("<Configure>", self.draw)
        self.bind("<Map>", self.draw)
        self.bind("<Motion>", self.move_pointer)
        self.bind("<Leave>", self.clear_pointer)

    def update_series(self, series, timestamp):
        # При выборе другого виджета тот же замер не нужно рисовать повторно.
        timestamp = timestamp if series is not None else None
        if self.series is series and self.timestamp == timestamp:
            return
        self.series = series
        self.timestamp = timestamp
        if self.winfo_ismapped():
            self.draw()

    def draw(self, event=None):
        self.delete("all")
        self.points.clear()
        self.plot_bounds = None
        width, height = self.winfo_width(), self.winfo_height()
        left, top, right, bottom = 67, 13, width - 16, height - 25
        if right <= left or bottom <= top:
            return

        samples = []
        if self.series is not None and self.timestamp is not None:
            start = self.timestamp - self.WINDOW
            samples = [(time, value) for time, value in self.series.samples if time >= start]
        values = [value for _, value in samples if value is not None]

        if not values:
            self.create_text(width / 2, height / 2, text="Недоступно", fill=MUTED)
            return

        if self.limits is not None:
            low, high = self.limits
        elif self.formatter is temperature:
            low = 2 * floor(min(values) / 2)
            high = max(low + 4, 2 * ceil(max(values) / 2))
        else:
            low = floor(min(values))
            high = max(low + 1, ceil(max(values)))
            if high == max(values):
                high += (high - low) * 0.1

        for fraction in (0, 0.5, 1):
            y = bottom - fraction * (bottom - top)
            self.create_line(left, y, right, y, fill=GRID)
            axis_value = low + fraction * (high - low)
            label = f"{axis_value:.0f}%" if self.formatter is percent else self.formatter(axis_value)
            self.create_text(left - 9, y, text=label, anchor="e", fill=MUTED,
                             font=("TkDefaultFont", 8))
        for fraction, label, anchor in (
            (0, "−90 с", "sw"), (1 / 3, "−60 с", "s"), (2 / 3, "−30 с", "s"), (1, "Сейчас", "se"),
        ):
            x = left + fraction * (right - left)
            self.create_line(x, top, x, bottom, fill=GRID, dash=(2, 4))
            self.create_text(x, height - 5, text=label, anchor=anchor, fill=MUTED,
                             font=("TkDefaultFont", 8))

        self.plot_bounds = (left, top, right, bottom)
        points = []
        previous_time = None
        for time, value in samples:
            # Пропуски датчика или пауза сбора прерывают линию графика.
            # В обычном режиме между замерами может пройти до пяти секунд.
            if value is None or (previous_time is not None and time - previous_time > 8):
                self.draw_segment(points, bottom)
                points = []
            if value is not None:
                x = right - (self.timestamp - time) / self.WINDOW * (right - left)
                y = bottom - (value - low) / (high - low) * (bottom - top)
                y = min(bottom, max(top, y))
                points.extend((x, y))
                self.points.append((x, y, time, value))
            previous_time = time
        self.draw_segment(points, bottom)
        if self.points:
            x, y, _, _ = self.points[-1]
            self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=self.color, outline=PLOT_BACKGROUND)
        self.draw_pointer()

    def draw_segment(self, points, bottom):
        if len(points) >= 4:
            self.create_polygon(points[0], bottom, *points, points[-2], bottom,
                                fill=self.area_color, outline="")
            self.create_line(*points, fill=self.color, width=2)
        elif points:
            x, y = points
            self.create_oval(x - 2, y - 2, x + 2, y + 2, fill=self.color, outline="")

    def move_pointer(self, event):
        self.pointer = (event.x, event.y)
        self.draw_pointer()

    def clear_pointer(self, event):
        self.pointer = None
        self.delete("cursor")

    def draw_pointer(self):
        self.delete("cursor")
        if self.pointer is None or self.plot_bounds is None or not self.points:
            return
        left, top, right, bottom = self.plot_bounds
        mouse_x, mouse_y = self.pointer
        if not (left <= mouse_x <= right and top <= mouse_y <= bottom):
            return
        x, y, sampled_at, value = min(self.points, key=lambda point: abs(point[0] - mouse_x))
        if abs(x - mouse_x) > max(16, 3 * (right - left) / self.WINDOW):
            return
        seconds_ago = round(self.timestamp - sampled_at)
        elapsed = f"{seconds_ago} с назад" if seconds_ago else "Сейчас"
        self.create_line(x, top, x, bottom, fill=MUTED, dash=(3, 3), tags="cursor")
        self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=self.color, outline=TEXT, tags="cursor")
        # Подсказка открывается с той стороны, где больше места.
        anchor = "nw" if x < (left + right) / 2 else "ne"
        label = self.create_text(x + (9 if anchor == "nw" else -9), top + 3,
                                 text=f"{self.formatter(value)}  ·  {elapsed}", anchor=anchor,
                                 fill=TEXT, font=("TkDefaultFont", 9), tags="cursor")
        x1, y1, x2, y2 = self.bbox(label)
        background = self.create_rectangle(x1 - 5, y1 - 3, x2 + 5, y2 + 3,
                                           fill=PANEL, outline=BORDER, tags="cursor")
        self.tag_lower(background, label)


class MonitorCard(ttk.Frame):
    def __init__(self, parent, title, metrics, charts=(), on_select=None,
                 selector_label="Устройство", automatic=False):
        super().__init__(parent, style="Card.TFrame", padding=(13, 9))
        self.columnconfigure(0, weight=1)
        self.metrics = {}
        self.charts = {}
        self.title = title
        self.collapsed = False
        self.on_expand = None
        self.table_section = None
        header = ttk.Frame(self, style="Panel.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        self.toggle_button = ttk.Button(header, text=f"▾ {title}", style="Section.TButton",
                                        command=self.toggle)
        self.toggle_button.pack(side="left")

        self.selector = None
        self.device_choices = None
        self.automatic = automatic
        if on_select is not None:
            self.selector = ttk.Combobox(header, state="disabled", width=13, justify="center")
            self.selector.pack(side="right")
            self.selector.set(EMPTY)
            self.selector.bind("<<ComboboxSelected>>", on_select)
            ttk.Label(header, text=selector_label, style="Caption.TLabel").pack(side="right", padx=(4, 5))

        self.body = ttk.Frame(self, style="Panel.TFrame")
        self.body.grid(row=1, column=0, sticky="ew")
        self.body.columnconfigure(0, weight=1)
        self.subtitle = ttk.Label(self.body, style="Caption.TLabel")
        self.subtitle.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(3, 10))
        self.subtitle.bind("<Configure>", self.wrap_label)

        self.readings = ttk.Frame(self.body, style="Panel.TFrame")
        columns = min(2, len(metrics))
        for index, (key, title) in enumerate(metrics):
            row, column = divmod(index, columns)
            self.readings.columnconfigure(column, weight=1, uniform="metrics")
            group = ttk.Frame(self.readings, style="Panel.TFrame")
            group.grid(row=row, column=column, sticky="new", padx=(0, 8), pady=(0, 7))
            ttk.Label(group, text=title, style="Caption.TLabel").pack(anchor="w")
            value = ttk.Label(group, text=EMPTY, style="Unavailable.Metric.TLabel")
            value.pack(anchor="w")
            extrema = ttk.Label(group, style="Extrema.TLabel")
            extrema.pack(fill="x")
            extrema.bind("<Configure>", self.wrap_label)
            self.metrics[key] = (value, extrema)

        self.plots = ttk.Frame(self.body, style="Panel.TFrame")
        for key, title, color, formatter, limits in charts:
            group = ttk.Frame(self.plots, style="Panel.TFrame")
            group.pack(fill="x", pady=(0, 8))
            ttk.Label(group, text=title, style="Subheading.TLabel").pack(anchor="w", pady=(0, 4))
            chart = Chart(group, color, formatter, limits)
            chart.pack(fill="x")
            self.charts[key] = chart
        self.arrange_body(wide=False)

    def arrange_body(self, wide):
        self.body.columnconfigure(0, weight=1)
        self.body.columnconfigure(1, weight=3 if wide else 0)
        self.readings.grid(row=1, column=0, columnspan=1 if wide else 2, sticky="new",
                           padx=(0, 16 if wide else 0))
        self.plots.grid(row=1 if wide else 2, column=1 if wide else 0,
                        columnspan=1 if wide else 2, rowspan=2 if wide else 1, sticky="new")
        if self.table_section is not None:
            self.table_section.grid(row=2 if wide else 3, column=0, columnspan=1 if wide else 2,
                                    sticky="new", padx=(0, 16 if wide else 0))

    @staticmethod
    def wrap_label(event):
        if event.width > 1:
            event.widget.configure(wraplength=event.width)

    def toggle(self):
        self.collapsed = not self.collapsed
        if self.collapsed:
            self.toggle_button.configure(text=f"▸ {self.title}")
            self.body.grid_remove()
        else:
            self.toggle_button.configure(text=f"▾ {self.title}")
            self.body.grid()
            if self.on_expand is not None:
                self.on_expand()

    def select_device(self, devices, preferred=None):
        choices = tuple(devices)
        if self.automatic and choices:
            choices = (AUTOMATIC, *choices)
        if self.device_choices != choices:
            self.selector.configure(values=choices, state="readonly" if choices else "disabled")
            self.device_choices = choices
        selected = self.selector.get()
        if selected not in choices:
            selected = choices[0] if choices else EMPTY
            if selected != self.selector.get():
                self.selector.set(selected)
        if not choices:
            return ""
        if self.automatic and selected == AUTOMATIC:
            return preferred if preferred in devices else choices[1]
        return selected

    def show(self, key, text, extrema=""):
        value, summary = self.metrics[key]
        if value.cget("text") != text:
            style = "Unavailable.Metric.TLabel" if text == EMPTY else "Metric.TLabel"
            value.configure(text=text, style=style)
        set_text(summary, extrema)

    def add_table(self, title, columns, height):
        section = ttk.Frame(self.body, style="Panel.TFrame")
        section.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.table_section = section
        section.columnconfigure(0, weight=1)
        ttk.Label(section, text=title, style="Subheading.TLabel").grid(row=0, column=0, sticky="w",
                                                                      pady=(0, 3))
        table = ttk.Treeview(section, columns=tuple(column[0] for column in columns),
                             show="headings", height=height)
        for key, text, width in columns:
            table.heading(key, text=text)
            table.column(key, width=width, minwidth=35, anchor="w")
        scrollbar = ttk.Scrollbar(section, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        table.grid(row=1, column=0, sticky="ew")
        scrollbar.grid(row=1, column=1, sticky="ns")
        return table


def sync_table(table, rows):
    existing = table.get_children()
    existing_ids = set(existing)
    for iid in existing:
        if iid not in rows:
            table.delete(iid)
    # Сравниваем представление Tk. Числовые ячейки Tk может преобразовать в int.
    for position, (iid, values) in enumerate(rows.items()):
        if iid not in existing_ids:
            table.insert("", position, iid=iid, values=values)
        else:
            if table.index(iid) != position:
                table.move(iid, "", position)
            if tuple(map(str, table.item(iid, "values"))) != values:
                table.item(iid, values=values)


def collect_in_background(results, commands):
    # Вызов CPU в main.py занимает одну секунду. Отсчитываем интервал от начала замера.
    hardware = None
    interval = 1
    while True:
        started = monotonic()
        try:
            data = get_sensor_data()
            if hardware is None:
                hardware = get_hardware_info()
            result = (monotonic(), hardware, data, datetime.now())
        except Exception:
            logging.exception("Ошибка сбора системных данных")
            result = (monotonic(), hardware, None, None)

        # Если Tk занят, ему достаточно самого свежего результата. Очередь не растёт.
        results.append(result)
        while True:
            try:
                requested = commands.get(timeout=max(0, started + interval - monotonic()))
            except Empty:
                break
            if requested is None:
                return
            interval = requested


def preferred_network(data):
    addresses = data["network_interfaces"]
    stats = data["network_stats"]
    # Сначала смотрим интерфейсы с поднятым соединением и IP из исходного замера.
    active = [name for name, info in stats.items() if name != "lo" and info.isup]
    with_ip = [
        name for name in active
        if any(address.family in (AF_INET, AF_INET6) for address in addresses.get(name, ()))
    ]
    if with_ip or active:
        return (with_ip or active)[0]
    return next((
        name for name, entries in addresses.items()
        if name != "lo" and name not in stats
        and any(address.family in (AF_INET, AF_INET6) for address in entries)
    ), None)


class Dashboard:
    def __init__(self, root):
        self.root = root
        self.results = deque(maxlen=1)
        self.commands = Queue()
        self.tray_actions = Queue()
        self.tray_stopped = Future()
        self.tray_available = False
        self.exiting = False
        self.series = {}
        self.hardware = None
        self.data = None
        self.timestamp = None
        self.wide_cards = False

        root.title("PCMonitoringLinux")
        root.geometry("1120x735")
        root.minsize(550, 500)
        configure_style(root)

        container = ttk.Frame(root, padding=(14, 8, 14, 5))
        container.pack(fill="x")
        ttk.Label(container, text="PCMonitoringLinux", style="Title.TLabel").pack(side="left")
        self.status = ttk.Label(container, text="Первый замер…", style="Status.TLabel")
        self.status.pack(side="right")
        refresh = ttk.Combobox(container, values=("1 с", "2 с", "5 с"), state="readonly",
                               width=4, justify="center")
        refresh.set("1 с")
        refresh.pack(side="right", padx=(4, 9))
        ttk.Label(container, text="Интервал").pack(side="right")
        refresh.bind("<<ComboboxSelected>>", self.change_interval)
        self.refresh = refresh
        self.system = ttk.Label(root, style="System.TLabel", padding=(14, 0, 14, 5))
        self.system.pack(fill="x")
        self.system.bind("<Configure>", lambda event: self.system.configure(wraplength=max(1, event.width - 28)))

        navigation = ttk.Frame(root, padding=(12, 0, 12, 7))
        navigation.pack(fill="x")
        viewport = ttk.Frame(root, padding=(8, 0, 8, 7))
        viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(viewport, background=BACKGROUND, highlightthickness=0)
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(self.canvas)
        self.content.columnconfigure(0, weight=1)
        self.content_window = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.content.bind("<Configure>", self.update_scroll_region)
        self.canvas.bind("<Configure>", self.resize_cards)
        root.bind("<Button-4>", self.scroll)
        root.bind("<Button-5>", self.scroll)
        root.bind("<MouseWheel>", self.scroll)

        load_chart = ("load", "Загрузка", GREEN, percent, (0, 100))
        temp_chart = ("temp", "Температура", ORANGE, temperature, None)
        self.cpu = MonitorCard(self.content, "Процессор", (
            ("load", "Загрузка CPU"), ("temp", "Температура"), ("count", "Ядра / потоки"),
        ), (load_chart, temp_chart))
        self.cores = self.cpu.add_table("Логические процессоры", (
            ("cpu", "CPU", 37), ("load", "Загрузка", 63), ("clock", "МГц", 65),
            ("min", "Мин.", 64), ("max", "Макс.", 64),
        ), height=4)

        self.gpu = MonitorCard(self.content, "Видеокарта", (
            ("load", "Загрузка GPU"), ("temp", "Температура"), ("clock", "Частота ядра"),
            ("vram", "VRAM"), ("fan", "Вентиляторы"), ("memory_clock", "Частота памяти"),
        ), (load_chart, temp_chart), on_select=self.render_current, selector_label="Карта")

        self.ram = MonitorCard(self.content, "Память", (
            ("load", "Загрузка RAM"), ("used", "Занято / всего"), ("available", "Доступно"),
            ("swap_load", "Загрузка SWAP"), ("swap", "Занято / всего SWAP"),
        ), (
            load_chart, ("swap_load", "SWAP", TEAL, percent, (0, 100)),
        ))

        self.disk = MonitorCard(self.content, "Накопители", (
            ("temp", "Температура"), ("read", "Скорость чтения"), ("write", "Скорость записи"),
            ("read_total", "Прочитано · все диски"), ("write_total", "Записано · все диски"),
        ), (temp_chart,), on_select=self.render_current, selector_label="Диск")
        self.filesystems = self.disk.add_table("Файловые системы", (
            ("mount", "Точка монтирования", 147), ("total", "Всего", 80),
            ("used", "Занято", 80), ("free", "Свободно", 80),
        ), height=3)

        self.network = MonitorCard(self.content, "Сеть", (
            ("receive", "Скорость приёма"), ("send", "Скорость передачи"),
            ("receive_total", "Принято · вся сеть"), ("send_total", "Передано · вся сеть"),
        ), (
            ("receive", "Приём", GREEN, rate, None), ("send", "Передача", TEAL, rate, None),
        ), on_select=self.render_current, selector_label="Интерфейс", automatic=True)

        self.cards = (self.cpu, self.gpu, self.ram, self.disk, self.network)
        for row, card in enumerate(self.cards):
            card.grid(row=row, column=0, padx=4, pady=(0, 9), sticky="ew")
            card.on_expand = self.render_current
            ttk.Button(navigation, text=card.title, style="Navigation.TButton", width=-1,
                       command=lambda selected=card: self.show_card(selected)).pack(side="left", padx=(0, 4))
        root.protocol("WM_DELETE_WINDOW", self.close_window)
        self.collector = Thread(target=collect_in_background, args=(self.results, self.commands),
                                name="pcmonitoringlinux-sensors")
        self.tray = Thread(target=run_tray, args=(self.tray_actions, self.tray_stopped),
                           name="pcmonitoringlinux-tray")
        self.collector.start()
        self.tray.start()
        self.poll_id = root.after(150, self.poll)

    def change_interval(self, event=None):
        self.commands.put(int(self.refresh.get().split()[0]))

    def show_card(self, card):
        if card.collapsed:
            card.toggle()
        self.root.update_idletasks()
        region = self.canvas.bbox(self.content_window)
        if region and region[3] > region[1]:
            self.canvas.yview_moveto(card.winfo_y() / (region[3] - region[1]))
        card.toggle_button.focus_set()

    def resize_cards(self, event):
        self.canvas.itemconfigure(self.content_window, width=event.width)
        wide = event.width >= 780
        if wide == self.wide_cards:
            return
        self.wide_cards = wide
        for card in self.cards:
            card.arrange_body(wide)

    def update_scroll_region(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def scroll(self, event):
        if isinstance(event.widget, (ttk.Treeview, ttk.Combobox, ttk.Scrollbar)):
            return
        direction = -1 if event.num == 4 or event.delta > 0 else 1
        self.canvas.yview_scroll(direction * 3, "units")

    def poll(self):
        self.poll_id = None
        while True:
            try:
                action = self.tray_actions.get_nowait()
            except Empty:
                break
            if action == "exit":
                self.close()
                return
            if action == "show":
                self.show_window()
            elif action == "hide":
                self.hide_window()
            elif action == "tray-available":
                self.tray_available = True
            elif action == "tray-unavailable":
                self.tray_available = False
                if self.root.state() == "withdrawn":
                    self.show_window()

        try:
            timestamp, hardware, data, sampled_at = self.results.popleft()
        except IndexError:
            pass
        else:
            if data is None:
                self.status.configure(text="Ошибка сбора · повторяем", style="Error.TLabel")
            else:
                self.hardware = hardware
                self.data = data
                self.timestamp = timestamp
                self.record(data, timestamp)
                if self.root.state() != "withdrawn":
                    self.render_current()
                self.status.configure(text=f"Обновлено в {sampled_at:%H:%M:%S}", style="Status.TLabel")
        self.poll_id = self.root.after(150, self.poll)

    def record(self, data, timestamp):
        values = {
            "cpu_load": data["cpu_total_usage"],
            "cpu_temp": data["cpu_temperature"],
            "ram_load": data["ram_usage"],
            "swap_load": data["swap_usage"],
            "gpu_temp": data["gpu_temperature"],
            "gpu_load": data["gpu_load"],
            "nvme_temp": data["nvme_temperature"],
            "network_download": data["network_download_speed"],
            "network_upload": data["network_upload_speed"],
        }
        for index, load in enumerate(data["cpu_usage"] or ()):
            values[index] = load

        # Сохраняем историю только для показателей с доступными сейчас или ранее данными.
        for key in self.series.keys() - values.keys():
            del self.series[key]
        for key, value in values.items():
            if key not in self.series and value is not None:
                self.series[key] = Series()
            if key in self.series:
                self.series[key].add(timestamp, value)

    def show_series(self, card, key, series, formatter):
        current = formatter(series.current) if series is not None else EMPTY
        extrema = ""
        if series is not None and series.minimum is not None:
            extrema = f"мин {formatter(series.minimum)} · макс {formatter(series.maximum)}"
        card.show(key, current, extrema)
        if key in card.charts:
            card.charts[key].update_series(series, self.timestamp)

    def render_current(self, event=None):
        if self.data is None:
            return

        hardware = self.hardware
        motherboard = " ".join(part for part in (hardware["motherboard_vendor"], hardware["motherboard_name"]) if part)
        bios = " ".join(part for part in (hardware["bios_vendor"], hardware["bios_version"]) if part)
        details = (known(hardware["os_name"]), f"Ядро {known(hardware['kernel_version'])}",
                   hardware["computer_name"], hardware["system_architecture"],
                   f"Плата {motherboard}" if motherboard else "",
                   f"BIOS {bios}" if bios else "", f"Время работы {EMPTY}")
        set_text(self.system, " · ".join(detail for detail in details if detail))

        for card, render in ((self.cpu, self.render_cpu), (self.gpu, self.render_gpu),
                             (self.ram, self.render_ram), (self.disk, self.render_disk),
                             (self.network, self.render_network)):
            if not card.collapsed:
                render()

    def render_cpu(self):
        data = self.data
        set_text(self.cpu.subtitle, known(self.hardware["cpu_name"]))
        self.cpu.show("count", f"{number(data['cpu_cores'])} / {number(data['cpu_threads'])}")
        self.show_series(self.cpu, "load", self.series.get("cpu_load"), percent)
        self.show_series(self.cpu, "temp", self.series.get("cpu_temp"), temperature)
        loads = data["cpu_usage"] or ()
        frequencies = data["cpu_frequency"] or ()
        rows = {}
        for index in range(max(len(loads), len(frequencies), data["cpu_threads"] or 0)):
            name = str(index)
            load = self.series.get(index)
            rows[name] = (
                name, percent(load.current if load else None),
                number(frequencies[index].current if index < len(frequencies) else None),
                percent(load.minimum if load else None), percent(load.maximum if load else None),
            )
        sync_table(self.cores, rows)

    def render_ram(self):
        data = self.data
        set_text(self.ram.subtitle, "Оперативная память и подкачка")
        self.ram.show("used", used_total(data["ram_used"], data["ram_total"]))
        self.ram.show("available", number(data["ram_available"], " ГиБ", 1))
        self.ram.show("swap", used_total(data["swap_used"], data["swap_total"]))
        self.show_series(self.ram, "load", self.series.get("ram_load"), percent)
        self.show_series(self.ram, "swap_load", self.series.get("swap_load"), percent)

    def render_gpu(self):
        names = self.hardware["gpu_names"]
        # Номер в списке позволяет вручную выбрать даже две карты с одинаковыми именами.
        choices = {f"GPU {index}": name for index, name in enumerate(names, start=1)}
        selected = self.gpu.select_device(choices)
        subtitle = choices.get(selected, EMPTY)
        gpu_load = self.series.get("gpu_load")
        if len(choices) > 1 and gpu_load is not None and gpu_load.current is not None:
            subtitle += "\nЗагрузка — первый доступный датчик GPU"
        set_text(self.gpu.subtitle, subtitle)
        # Исходный замер возвращает одну температуру без связи с PCI-адресом.
        sensor = self.series.get("gpu_temp") if len(choices) == 1 else None
        self.show_series(self.gpu, "temp", sensor, temperature)
        self.show_series(self.gpu, "load", gpu_load, percent)

    def render_disk(self):
        data = self.data
        choices = {disk["name"]: disk for disk in self.hardware["storage_devices"]}
        selected = self.disk.select_device(choices)
        disk = choices.get(selected, {})
        set_text(self.disk.subtitle, " · ".join(
            part for part in (disk.get("model") or selected, disk.get("type"),
                              volume(disk["size"]) if disk.get("size") is not None else "") if part
        ) or EMPTY)
        # Показываем температуру только там, где единственный NVMe можно определить по списку дисков.
        nvme = [name for name, info in choices.items() if info["type"] == "NVMe SSD"]
        sensor = self.series.get("nvme_temp") if nvme == [selected] else None
        self.show_series(self.disk, "temp", sensor, temperature)
        self.disk.show("read_total", volume(data["disk_read"]))
        self.disk.show("write_total", volume(data["disk_write"]))
        rows = {partition.mountpoint: (partition.mountpoint, EMPTY, EMPTY, EMPTY)
                for partition in data["disk_partitions"]}
        rows["/"] = ("/", *(number(data[key], " ГиБ", 1) for key in ("disk_total", "disk_used", "disk_free")))
        sync_table(self.filesystems, rows)

    def render_network(self):
        data = self.data
        names = sorted(data["network_interfaces"].keys() | data["network_stats"].keys())
        interface = self.network.select_device(names, preferred_network(data))
        set_text(self.network.subtitle, interface or EMPTY)
        self.network.show("receive_total", volume(data["network_received"]))
        self.network.show("send_total", volume(data["network_sent"]))
        self.show_series(
        self.network, 
        "receive",
        self.series.get("network_download"), rate
    )

        self.show_series(
            self.network, "send",
            self.series.get("network_upload"), rate
        )

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.render_current()

    def hide_window(self):
        if self.tray_available:
            self.root.withdraw()

    def close_window(self):
        if self.tray_available:
            self.hide_window()
        else:
            self.close()

    def stop_workers(self):
        if self.exiting:
            return
        self.exiting = True
        self.commands.put(None)
        self.tray_stopped.set_result(None)

    def close(self):
        if self.exiting:
            return
        self.stop_workers()
        if self.poll_id is not None:
            self.root.after_cancel(self.poll_id)
            self.poll_id = None
        self.root.withdraw()
        self.finish_close()

    def finish_close(self):
        # Не блокируем Tk, пока сборщик завершает уже начатый замер.
        if self.collector.is_alive() or self.tray.is_alive():
            self.root.after(50, self.finish_close)
        else:
            self.root.destroy()


def run():
    root = tk.Tk()
    dashboard = Dashboard(root)
    try:
        root.mainloop()
    finally:
        dashboard.stop_workers()
        dashboard.collector.join()
        dashboard.tray.join()


if __name__ == "__main__":
    try:
        run()
    except tk.TclError as error:
        raise SystemExit(f"Не удалось запустить Tk: {error}") from None
