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
from dbus_next.service import ServiceInterface, dbus_property, method, signal
from dbus_next.signature import Variant

from localization import Localization

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError as error:
    if __name__ == "__main__":
        raise SystemExit(f"{Localization().text('tk_import_error')}: {error}") from None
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

    def __init__(self, actions, text):
        super().__init__("org.kde.StatusNotifierItem")
        self.actions = actions
        self.text = text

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
        return [TRAY_ICON, [], "PCMonitoringLinux", self.text("tray_description")]

    @signal()
    def NewToolTip(self):
        pass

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

    labels = {1: "show", 2: "hide", 3: "exit"}

    def __init__(self, actions, text):
        super().__init__("com.canonical.dbusmenu")
        self.actions = actions
        self.text = text
        self.revision = 1
        self.items = {0: {"children-display": Variant("s", "submenu")}}
        self.items.update({
            item: {"label": Variant("s", text(f"tray_{label}")), "enabled": Variant("b", True), "visible": Variant("b", True)}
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
            raise DBusError("org.freedesktop.DBus.Error.InvalidArgs", self.text("tray_invalid_item"))
        children = [
            Variant("(ia{sv}av)", [item, self.item_properties(item, names), []])
            for item in self.labels
        ] if parent_id == 0 and depth != 0 else []
        return [self.revision, [parent_id, self.item_properties(parent_id, names), children]]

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
            self.actions.put(self.labels[item])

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


    @signal()
    @dbus_signature("a(ia{sv})", "a(ias)", output="a(ia{sv})a(ias)")
    def ItemsPropertiesUpdated(self, updated, removed):
        return [updated, removed]

    @signal()
    @dbus_signature("u", "i", output="ui")
    def LayoutUpdated(self, revision: int, parent_id: int):
        return [revision, parent_id]

    def retranslate(self):
        changed = []
        for item, action in self.labels.items():
            label = Variant("s", self.text(f"tray_{action}"))
            self.items[item]["label"] = label
            changed.append([item, {"label": label}])
        self.revision += 1
        self.ItemsPropertiesUpdated(changed, [])
        self.LayoutUpdated(self.revision, 0)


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


async def serve_tray(actions, stopped, text):
    bus = MessageBus()
    await asyncio.wait_for(bus.connect(), timeout=3)
    item = TrayItem(actions, text)
    menu = TrayMenu(actions, text)
    bus.export(TRAY_ITEM_PATH, item)
    bus.export(TRAY_MENU_PATH, menu)
    loop = asyncio.get_running_loop()

    def update_language():
        menu.retranslate()
        item.NewToolTip()

    def request_translation():
        try:
            loop.call_soon_threadsafe(update_language)
        except RuntimeError:
            pass  # The tray connection has already closed.

    actions.put(request_translation)
    update_language()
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


def run_tray(actions, stopped, text):
    try:
        asyncio.run(serve_tray(actions, stopped, text))
    except Exception as error:
        logging.warning("%s: %s", text("tray_error"), error)
    finally:
        actions.put("tray-unavailable")


def set_text(widget, text):
    if widget.cget("text") != text:
        widget.configure(text=text)


class Formats:
    def __init__(self, text):
        self.text = text

    def known(self, value):
        return value if value and value != "Unknown" else self.text("unavailable")

    def number(self, value, suffix="", precision=0):
        if value is None:
            return self.text("unavailable")
        return f"{value:.{precision}f}".replace(".", self.text("decimal")) + suffix

    def percent(self, value):
        return self.number(value, "%", 1)

    def temperature(self, value):
        return self.number(value, " °C", 1)

    def gib(self, value):
        return self.number(value, " " + self.text("gib"), 1)

    def volume(self, value):
        return self.gib(value / 1024**3 if value is not None else None)

    def rate(self, value):
        if value is None:
            return self.text("unavailable")
        for unit in ("bytes_sec", "kib_sec", "mib_sec", "gib_sec"):
            if abs(value) < 1024 or unit == "gib_sec":
                return self.number(value, " " + self.text(unit), 1 if value else 0)
            value /= 1024

    def uptime(self, value):
        if value is None:
            return self.text("unavailable")
        days, minutes = divmod(int(value) // 60, 1440)
        hours, minutes = divmod(minutes, 60)
        return self.text("uptime_duration", days=days, hours=hours, minutes=minutes)

    def used_total(self, used, total):
        if used is None and total is None:
            return self.text("unavailable")
        return f"{self.gib(used)} / {self.gib(total)}"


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
    style.configure("Active.Navigation.TButton", background=INSET, foreground=GREEN)
    style.configure("Caption.TLabel", background=PANEL, foreground=MUTED)
    style.configure("Extrema.TLabel", background=PANEL, foreground=MUTED,
                    font=("TkDefaultFont", 9))
    style.configure("Metric.TLabel", background=PANEL, foreground=TEXT,
                    font=("TkDefaultFont", 14, "bold"))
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

    def __init__(self, parent, color, formats, kind, limits=None):
        super().__init__(parent, background=PLOT_BACKGROUND, width=1, height=108,
                         highlightthickness=0, borderwidth=0)
        self.color = color
        self.text = formats.text
        self.formatter = getattr(formats, kind)
        self.kind = kind
        self.limits = limits
        self.series = None
        self.timestamp = None
        self.plot_bounds = None
        self.points = []
        self.pointer = None
        self.plot_items = {}
        self.visible_plot_items = set()
        self.cursor_items = {}
        self.visible_cursor_items = set()
        self.last_size = None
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

    def paint_item(self, items, visible, name, kind, coords, **options):
        item = items.get(name)
        if item is None:
            item = getattr(self, f"create_{kind}")(*coords, **options)
            items[name] = item
        else:
            self.coords(item, *coords)
            self.itemconfigure(item, state="normal", **options)
        self.tag_raise(item)
        visible.add(name)
        return item

    def draw(self, event=None):
        size = (self.winfo_width(), self.winfo_height())
        if event is not None and event.type == tk.EventType.Configure and size == self.last_size:
            return
        self.last_size = size
        previous = self.visible_plot_items
        self.visible_plot_items = set()
        self.points.clear()
        self.plot_bounds = None
        self.draw_plot(*size)
        for name in previous - self.visible_plot_items:
            self.itemconfigure(self.plot_items[name], state="hidden")
        self.draw_pointer()

    def plot(self, name, kind, *coords, **options):
        return self.paint_item(self.plot_items, self.visible_plot_items, name, kind, coords, **options)

    def cursor(self, name, kind, *coords, **options):
        return self.paint_item(self.cursor_items, self.visible_cursor_items, name, kind, coords,
                               tags="cursor", **options)

    def draw_plot(self, width, height):
        left, top, right, bottom = 67, 13, width - 16, height - 25
        if right <= left or bottom <= top:
            return

        samples = []
        if self.series is not None and self.timestamp is not None:
            start = self.timestamp - self.WINDOW
            samples = [(time, value) for time, value in self.series.samples if time >= start]
        values = [value for _, value in samples if value is not None]

        if not values:
            self.plot("unavailable", "text", width / 2, height / 2, text=self.text("unavailable"), fill=MUTED)
            return

        if self.limits is not None:
            low, high = self.limits
        elif self.kind == "temperature":
            low = 2 * floor(min(values) / 2)
            high = max(low + 4, 2 * ceil(max(values) / 2))
        else:
            low = floor(min(values))
            high = max(low + 1, ceil(max(values)))
            if high == max(values):
                high += (high - low) * 0.1

        axis_labels = []
        for fraction in (0, 0.5, 1):
            axis_value = low + fraction * (high - low)
            label = f"{axis_value:.0f}%" if self.kind == "percent" else self.formatter(axis_value)
            axis_labels.append((fraction, label))
        axis_font = ("TkDefaultFont", 8)
        left = max(left, 18 + max(self.tk.call("font", "measure", axis_font, label) for _, label in axis_labels))
        if right <= left:
            return
        for fraction, label in axis_labels:
            y = bottom - fraction * (bottom - top)
            self.plot(("horizontal", fraction), "line", left, y, right, y, fill=GRID)
            self.plot(("y_label", fraction), "text", left - 9, y, text=label, anchor="e", fill=MUTED,
                      font=axis_font)
        for index, anchor in enumerate(("sw", "s", "s", "se")):
            fraction = index / 3
            remaining = round(self.WINDOW * (1 - fraction))
            label = "−" + self.text("seconds", value=remaining) if remaining else self.text("now")
            x = left + fraction * (right - left)
            self.plot(("vertical", index), "line", x, top, x, bottom, fill=GRID, dash=(2, 4))
            self.plot(("x_label", index), "text", x, height - 5, text=label, anchor=anchor,
                      fill=MUTED, font=axis_font)

        self.plot_bounds = (left, top, right, bottom)
        points = []
        segment = 0
        previous_time = None
        for time, value in samples:
            # Пропуски датчика или пауза сбора прерывают линию графика.
            # В обычном режиме между замерами может пройти до пяти секунд.
            if points and (value is None or (previous_time is not None and time - previous_time > 8)):
                self.draw_segment(segment, points, bottom)
                segment += 1
                points = []
            if value is not None:
                x = right - (self.timestamp - time) / self.WINDOW * (right - left)
                y = bottom - (value - low) / (high - low) * (bottom - top)
                y = min(bottom, max(top, y))
                points.extend((x, y))
                self.points.append((x, y, time, value))
            previous_time = time
        self.draw_segment(segment, points, bottom)
        if self.points:
            x, y, _, _ = self.points[-1]
            self.plot("latest", "oval", x - 3, y - 3, x + 3, y + 3, fill=self.color, outline=PLOT_BACKGROUND)

    def draw_segment(self, segment, points, bottom):
        if len(points) >= 4:
            self.plot(("area", segment), "polygon", points[0], bottom, *points, points[-2], bottom,
                      fill=self.area_color, outline="")
            self.plot(("line", segment), "line", *points, fill=self.color, width=2)
        elif points:
            x, y = points
            self.plot(("dot", segment), "oval", x - 2, y - 2, x + 2, y + 2, fill=self.color, outline="")

    def move_pointer(self, event):
        self.pointer = (event.x, event.y)
        self.draw_pointer()

    def clear_pointer(self, event):
        self.pointer = None
        self.draw_pointer()

    def draw_pointer(self):
        previous = self.visible_cursor_items
        self.visible_cursor_items = set()
        self.draw_cursor()
        for name in previous - self.visible_cursor_items:
            self.itemconfigure(self.cursor_items[name], state="hidden")

    def draw_cursor(self):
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
        elapsed = self.text("seconds_ago", value=seconds_ago) if seconds_ago else self.text("now")
        self.cursor("guide", "line", x, top, x, bottom, fill=MUTED, dash=(3, 3))
        self.cursor("point", "oval", x - 4, y - 4, x + 4, y + 4, fill=self.color, outline=TEXT)
        # Подсказка открывается с той стороны, где больше места.
        anchor = "nw" if x < (left + right) / 2 else "ne"
        label = self.cursor("label", "text", x + (9 if anchor == "nw" else -9), top + 3,
                            text=f"{self.formatter(value)}  ·  {elapsed}", anchor=anchor,
                            fill=TEXT, font=("TkDefaultFont", 9))
        x1, y1, x2, y2 = self.bbox(label)
        background = self.cursor("background", "rectangle", x1 - 5, y1 - 3, x2 + 5, y2 + 3,
                                 fill=PANEL, outline=BORDER)
        self.tag_lower(background, label)


class MonitorCard(ttk.Frame):
    def __init__(self, parent, title, metrics, ui, charts=(), on_select=None,
                 selector_label="device", automatic=False):
        super().__init__(parent, style="Card.TFrame", padding=(13, 9))
        self.columnconfigure(0, weight=1)
        self.metrics = {}
        self.charts = {}
        self.title = title
        self.text = ui.text
        self.label_text = ui.label_text
        self.automatic_label = self.text("automatic")
        self.table_headings = ()
        self.collapsed = False
        self.on_expand = None
        self.table_section = None
        header = ttk.Frame(self, style="Panel.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        self.toggle_button = ttk.Button(header, text=f"▾ {self.text(title)}", style="Section.TButton",
                                        command=self.toggle)
        self.toggle_button.pack(side="left")

        self.selector = None
        self.device_choices = None
        self.automatic = automatic
        if on_select is not None:
            self.selector = ttk.Combobox(header, state="disabled", width=13, justify="center")
            self.selector.pack(side="right")
            self.selector.set(self.text("unavailable"))
            self.selector.bind("<<ComboboxSelected>>", on_select)
            ttk.Label(header, textvariable=self.label_text(selector_label), style="Caption.TLabel").pack(side="right", padx=(4, 5))

        self.body = ttk.Frame(self, style="Panel.TFrame")
        self.body.grid(row=1, column=0, sticky="ew")
        self.body.columnconfigure(0, weight=1)
        self.subtitle = ttk.Label(self.body, style="Caption.TLabel")
        self.subtitle.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(3, 10))
        self.subtitle.bind("<Configure>", self.wrap_label)

        self.readings = ttk.Frame(self.body, style="Panel.TFrame")
        columns = min(3 if title == "overview" else 2, len(metrics))
        for index, (key, title) in enumerate(metrics):
            row, column = divmod(index, columns)
            self.readings.columnconfigure(column, weight=1, uniform="metrics")
            group = ttk.Frame(self.readings, style="Panel.TFrame")
            group.grid(row=row, column=column, sticky="new", padx=(0, 8), pady=(0, 7))
            caption = ttk.Label(group, textvariable=self.label_text(title), style="Caption.TLabel", wraplength=155)
            caption.pack(fill="x")
            caption.bind("<Configure>", self.wrap_label)
            value = ttk.Label(group, text=self.text("unavailable"), style="Unavailable.Metric.TLabel", wraplength=155)
            value.pack(fill="x")
            value.bind("<Configure>", self.wrap_label)
            extrema = ttk.Label(group, style="Extrema.TLabel")
            extrema.pack(fill="x")
            extrema.bind("<Configure>", self.wrap_label)
            self.metrics[key] = (value, extrema)

        self.plots = ttk.Frame(self.body, style="Panel.TFrame")
        for key, title, color, kind, limits in charts:
            group = ttk.Frame(self.plots, style="Panel.TFrame")
            group.pack(fill="x", pady=(0, 8))
            ttk.Label(group, textvariable=self.label_text(title), style="Subheading.TLabel").pack(anchor="w", pady=(0, 4))
            chart = Chart(group, color, ui.formats, kind, limits)
            chart.pack(fill="x")
            self.charts[key] = chart
        self.arrange_body(wide=False)

    def arrange_body(self, wide):
        wide = wide and bool(self.charts)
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

    def update_title(self):
        arrow = "▸" if self.collapsed else "▾"
        set_text(self.toggle_button, f"{arrow} {self.text(self.title)}")

    def retranslate(self, previous_unavailable):
        self.update_title()
        if self.selector is not None:
            automatic = self.text("automatic")
            selected = self.selector.get()
            if selected == previous_unavailable:
                self.selector.set(self.text("unavailable"))
            elif self.automatic and selected == self.automatic_label:
                self.selector.set(automatic)
            if self.automatic and self.device_choices:
                self.device_choices = (automatic, *self.device_choices[1:])
                self.selector.configure(values=self.device_choices)
            self.automatic_label = automatic
        for label, _ in self.metrics.values():
            if label.cget("text") == previous_unavailable:
                set_text(label, self.text("unavailable"))
        if self.table_section is not None:
            for key, message, _ in self.table_headings:
                self.table.heading(key, text=self.text(message))

    def toggle(self):
        self.collapsed = not self.collapsed
        self.update_title()
        if self.collapsed:
            self.body.grid_remove()
        else:
            self.body.grid()
            if self.on_expand is not None:
                self.on_expand()

    def select_device(self, devices, preferred=None):
        selector = self.selector
        if selector is None:
            return ""
        choices = tuple(devices)
        if self.automatic and choices:
            choices = (self.automatic_label, *choices)
        if self.device_choices != choices:
            selector.configure(values=choices, state="readonly" if choices else "disabled")
            self.device_choices = choices
        selected = selector.get()
        if selected not in choices:
            selected = choices[0] if choices else self.text("unavailable")
            if selected != selector.get():
                selector.set(selected)
        if not choices:
            return ""
        if self.automatic and selected == self.automatic_label:
            return preferred if preferred in devices else choices[1]
        return selected

    def show(self, key, text, extrema=""):
        value, summary = self.metrics[key]
        if value.cget("text") != text:
            style = "Unavailable.Metric.TLabel" if text == self.text("unavailable") else "Metric.TLabel"
            value.configure(text=text, style=style)
        set_text(summary, extrema)

    def add_table(self, title, columns, height):
        section = ttk.Frame(self.body, style="Panel.TFrame")
        section.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.table_section = section
        section.columnconfigure(0, weight=1)
        ttk.Label(section, textvariable=self.label_text(title), style="Subheading.TLabel").grid(row=0, column=0, sticky="w",
                                                                      pady=(0, 3))
        table = ttk.Treeview(section, columns=tuple(column[0] for column in columns),
                             show="headings", height=height)
        for key, text, width in columns:
            table.heading(key, text=self.text(text))
            table.column(key, width=width, minwidth=35, anchor="w")
        scrollbar = ttk.Scrollbar(section, orient="vertical", command=table.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")

        def update_scrollbar(first, last):
            scrollbar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scrollbar.grid_remove()
            elif not scrollbar.winfo_manager():
                scrollbar.grid()

        table.configure(yscrollcommand=update_scrollbar)
        table.grid(row=1, column=0, sticky="ew")
        self.table = table
        self.table_headings = columns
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


def collect_in_background(results, commands, text):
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
            logging.exception(text("sample_error"))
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
    def __init__(self, root, localization=None):
        self.root = root
        self.localization = localization if localization is not None else Localization()
        self.text = self.localization.text
        self.formats = Formats(self.text)
        self.translated_labels = {}
        self.tray_translation = None
        self.status_message = "first_sample"
        self.last_updated = ""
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

        container = ttk.Frame(root, padding=(14, 10, 14, 5))
        container.pack(fill="x")
        container.columnconfigure(0, weight=1)
        ttk.Label(container, text="PCMonitoringLinux", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.controls = ttk.Frame(container)
        self.controls.grid(row=1, column=0, columnspan=2, sticky="e", pady=(5, 0))
        self.wide_header = False
        language = ttk.Combobox(self.controls, values=tuple(self.localization.languages.values()),
                                state="readonly", width=9)
        language.set(self.localization.languages[self.localization.language])
        language.pack(side="right")
        language.bind("<<ComboboxSelected>>", self.change_language)
        self.language = language
        ttk.Label(self.controls, textvariable=self.label_text("language")).pack(side="right", padx=(8, 4))
        refresh = ttk.Combobox(self.controls, state="readonly", width=4, justify="center")
        refresh.pack(side="right")
        ttk.Label(self.controls, textvariable=self.label_text("interval")).pack(side="right", padx=(4, 4))
        refresh.bind("<<ComboboxSelected>>", self.change_interval)
        self.refresh = refresh
        self.intervals = (1, 2, 5)
        self.update_intervals(0)
        self.add_tooltip(refresh, "interval_tip")
        self.add_tooltip(language, "language_tip")
        self.status = ttk.Label(root, style="Status.TLabel", padding=(14, 0, 14, 2))
        self.status.pack(fill="x")
        self.settings_notice = ttk.Label(root, style="Error.TLabel", padding=(14, 0, 14, 4))
        self.update_status()
        self.system = ttk.Label(root, style="System.TLabel", padding=(14, 0, 14, 7))
        self.system.pack(fill="x")
        self.system.bind("<Configure>", lambda event: self.system.configure(wraplength=max(1, event.width - 36)))

        self.navigation = ttk.Frame(root, padding=(12, 0, 12, 7))
        self.navigation.pack(fill="x")
        self.navigation_buttons = []
        self.navigation_columns = 0
        viewport = ttk.Frame(root, padding=(8, 0, 8, 7))
        viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(viewport, background=BACKGROUND, highlightthickness=0, yscrollincrement=12)
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(self.canvas)
        self.content.columnconfigure(0, weight=1)
        self.content_window = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.content.bind("<Configure>", self.update_scroll_region)
        self.canvas.bind("<Configure>", self.resize_cards)

        load_chart = ("load", "load", GREEN, "percent", (0, 100))
        temp_chart = ("temp", "temperature", ORANGE, "temperature", None)
        self.overview = MonitorCard(self.content, "overview", (
            ("cpu_load", "cpu_load"), ("gpu_load", "gpu_load"), ("ram", "ram_load"),
            ("cpu_temp", "cpu_temp"), ("gpu_temp", "gpu_temp"), ("disk", "root_usage"),
            ("receive", "receive_rate"), ("send", "send_rate"),
        ), self)
        set_text(self.overview.subtitle, self.text("overview_caption"))

        self.cpu = MonitorCard(self.content, "cpu", (
            ("load", "cpu_load"), ("temp", "temperature"), ("count", "cores_threads"),
        ), self, (load_chart, temp_chart))
        self.cores = self.cpu.add_table("logical_processors", (
            ("cpu", "cpu_id", 37), ("load", "load", 90), ("clock", "mhz", 65),
            ("min", "min", 58), ("max", "max", 58),
        ), height=4)

        self.gpu = MonitorCard(self.content, "gpu", (
            ("load", "gpu_load"), ("temp", "temperature"), ("clock", "core_clock"),
            ("vram", "vram"), ("vram_usage", "vram_usage"), ("fan", "fans"), ("memory_clock", "memory_clock"),
        ), self, (load_chart, temp_chart), on_select=self.render_current, selector_label="card")

        self.ram = MonitorCard(self.content, "memory", (
            ("load", "ram_load"), ("used", "used_total"), ("available", "free_memory"),
            ("swap_load", "swap_load"), ("swap", "swap_used_total"),
        ), self, (load_chart, ("swap_load", "swap", TEAL, "percent", (0, 100))))

        self.disk = MonitorCard(self.content, "storage", (
            ("temp", "temperature"), ("read", "read_speed"), ("write", "write_speed"),
            ("read_total", "read_total"), ("write_total", "write_total"),
        ), self, (temp_chart,
                  ("read", "read_speed", GREEN, "rate", None),
                  ("write", "write_speed", TEAL, "rate", None)),
            on_select=self.render_current, selector_label="disk")
        self.filesystems = self.disk.add_table("filesystems", (
            ("mount", "mount", 147), ("total", "total", 80),
            ("used", "used", 88), ("free", "free", 72),
        ), height=3)

        self.network = MonitorCard(self.content, "network", (
            ("receive", "receive_rate"), ("send", "send_rate"),
            ("receive_total", "receive_total"), ("send_total", "send_total"),
        ), self, (
            ("receive", "receive", GREEN, "rate", None), ("send", "send", TEAL, "rate", None),
        ), on_select=self.render_current, selector_label="interface", automatic=True)

        self.cards = (self.overview, self.cpu, self.gpu, self.ram, self.disk, self.network)
        for row, card in enumerate(self.cards):
            card.grid(row=row, column=0, padx=4, pady=(0, 9), sticky="ew")
            card.on_expand = self.render_current
            button = ttk.Button(self.navigation, textvariable=self.label_text(card.title),
                                style="Navigation.TButton", width=-1,
                                command=lambda selected=card: self.show_card(selected))
            self.navigation_buttons.append(button)
        self.arrange_navigation(root.winfo_reqwidth())
        self.active_section = self.navigation_buttons[0]
        self.active_section.configure(style="Active.Navigation.TButton")
        self.bind_page_scroll(root)
        root.protocol("WM_DELETE_WINDOW", self.close_window)
        self.collector = Thread(target=collect_in_background, args=(self.results, self.commands, self.text),
                                name="pcmonitoringlinux-sensors")
        self.tray = Thread(target=run_tray, args=(self.tray_actions, self.tray_stopped, self.text),
                           name="pcmonitoringlinux-tray")
        self.collector.start()
        self.tray.start()
        self.poll_id = root.after(150, self.poll)

    def label_text(self, key):
        if key not in self.translated_labels:
            self.translated_labels[key] = tk.StringVar(self.root, self.text(key))
        return self.translated_labels[key]

    def update_status(self):
        style = "Error.TLabel" if self.status_message == "sample_error" else "Status.TLabel"
        self.status.configure(text=self.text(self.status_message, value=self.last_updated), style=style)

    def update_intervals(self, selected):
        self.refresh.configure(values=tuple(self.text("seconds", value=value) for value in self.intervals))
        self.refresh.current(selected)

    def change_interval(self, event=None):
        selected = self.refresh.current()
        if selected >= 0:
            self.commands.put(self.intervals[selected])

    def change_language(self, event=None):
        selected = self.language.current()
        if selected < 0:
            return
        language = tuple(self.localization.languages)[selected]
        if language == self.localization.language:
            return
        previous_unavailable = self.text("unavailable")
        saved = self.localization.choose(language)
        for key, label in self.translated_labels.items():
            label.set(self.text(key))
        self.update_status()
        self.update_intervals(max(0, self.refresh.current()))
        if saved:
            self.settings_notice.pack_forget()
        else:
            set_text(self.settings_notice, self.text("settings_error"))
            self.settings_notice.pack(fill="x", after=self.status)
        for card in self.cards:
            card.retranslate(previous_unavailable)
            for chart in card.charts.values():
                if chart.winfo_ismapped():
                    chart.draw()
        set_text(self.overview.subtitle, self.text("overview_caption"))
        self.render_current()
        if self.tray_translation is not None:
            self.tray_translation()

    def add_tooltip(self, widget, key):
        timer = None
        window = None

        def show():
            nonlocal timer, window
            timer = None
            window = tk.Toplevel(self.root)
            window.wm_overrideredirect(True)
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 5
            window.wm_geometry(f"+{x}+{y}")
            ttk.Label(window, textvariable=self.label_text(key), padding=(8, 5),
                      style="Caption.TLabel", wraplength=250).pack()
            window.update_idletasks()
            right = self.root.winfo_rootx() + self.root.winfo_width()
            window.wm_geometry(f"+{min(x, right - window.winfo_reqwidth())}+{y}")

        def hide(event=None):
            nonlocal timer, window
            if timer is not None:
                self.root.after_cancel(timer)
                timer = None
            if window is not None:
                window.destroy()
                window = None

        def schedule(event):
            nonlocal timer
            hide()
            timer = self.root.after(500, show)

        widget.bind("<Enter>", schedule, add="+")
        widget.bind("<Leave>", hide, add="+")
        widget.bind("<Unmap>", hide, add="+")
        widget.bind("<ButtonPress>", hide, add="+")

    def arrange_navigation(self, width):
        columns = 6 if width >= 725 else 3
        if columns == self.navigation_columns:
            return
        self.navigation_columns = columns
        for column in range(6):
            active = column < columns
            self.navigation.columnconfigure(column, weight=int(active), uniform="navigation" if active else "")
        for index, button in enumerate(self.navigation_buttons):
            row, column = divmod(index, columns)
            button.grid(row=row, column=column, sticky="ew", padx=(0, 4), pady=(0, 3))

    def show_card(self, card):
        if card.collapsed:
            card.toggle()
        self.root.update_idletasks()
        region = self.canvas.bbox(self.content_window)
        if region and region[3] > region[1]:
            self.canvas.yview_moveto(card.winfo_y() / (region[3] - region[1]))
        card.toggle_button.focus_set()
        self.active_section.configure(style="Navigation.TButton")
        self.active_section = self.navigation_buttons[self.cards.index(card)]
        self.active_section.configure(style="Active.Navigation.TButton")

    def resize_cards(self, event):
        self.canvas.itemconfigure(self.content_window, width=event.width)
        self.arrange_navigation(event.width)
        wide_header = event.width >= 640
        if wide_header != self.wide_header:
            self.wide_header = wide_header
            self.controls.grid(row=0 if wide_header else 1, column=1 if wide_header else 0,
                               columnspan=1 if wide_header else 2, pady=0 if wide_header else (5, 0))
        wide = event.width >= 780
        if wide == self.wide_cards:
            return
        self.wide_cards = wide
        for card in self.cards:
            card.arrange_body(wide)

    def update_scroll_region(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def bind_page_scroll(self, root):
        # Собственный тег идёт первым и предотвращает прокрутку таблицы классом Treeview.
        tag = "PCMonitoringLinuxPageScroll"
        for sequence in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
            root.bind_class(tag, sequence, self.scroll)
        widgets = [root]
        while widgets:
            widget = widgets.pop()
            widget.bindtags((tag, *widget.bindtags()))
            widgets.extend(widget.winfo_children())

    def scroll(self, event):
        if event.num in (4, 5):
            steps = -1 if event.num == 4 else 1
        elif event.delta:
            steps = (-1 if event.delta > 0 else 1) * max(1, abs(event.delta) // 120)
        else:
            return "break"
        self.canvas.yview_scroll(steps * 3, "units")
        return "break"

    def poll(self):
        self.poll_id = None
        while True:
            try:
                action = self.tray_actions.get_nowait()
            except Empty:
                break
            if callable(action):
                self.tray_translation = action
            elif action == "exit":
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
                self.status_message = "sample_error"
            else:
                self.hardware = hardware
                self.data = data
                self.timestamp = timestamp
                self.record(data, timestamp)
                if self.root.state() != "withdrawn":
                    self.render_current()
                self.status_message = "updated"
                self.last_updated = f"{sampled_at:%H:%M:%S}"
            self.update_status()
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

        for disk in self.hardware["storage_devices"]:
            name = disk["name"]
            speeds = data["disk_speeds"].get(name, {})
            for operation in ("read", "write"):
                values["disk", name, operation] = speeds.get(operation)

        addresses = self.hardware["gpu_addresses"]
        for address in addresses:
            gpu = data["gpu_data"].get(address, {})
            gpu_temperature = gpu.get("temperature")
            if gpu_temperature is None and len(addresses) == 1:
                gpu_temperature = data["gpu_temperature"]
            values["gpu", address, "temperature"] = gpu_temperature
            values["gpu", address, "load"] = gpu.get("load")

        # Сохраняем историю только для показателей с доступными сейчас или ранее данными.
        for key in self.series.keys() - values.keys():
            del self.series[key]
        for key, value in values.items():
            if key not in self.series and value is not None:
                self.series[key] = Series()
            if key in self.series:
                self.series[key].add(timestamp, value)

    def show_series(self, card, key, series, formatter):
        current = formatter(series.current) if series is not None else self.text("unavailable")
        extrema = ""
        if series is not None and series.minimum is not None:
            extrema = self.text("extrema", minimum=formatter(series.minimum), maximum=formatter(series.maximum))
        card.show(key, current, extrema)
        if key in card.charts:
            card.charts[key].update_series(series, self.timestamp)

    def render_current(self, event=None):
        if self.data is None:
            return

        hardware = self.hardware
        motherboard = " ".join(part for part in (hardware["motherboard_vendor"], hardware["motherboard_name"]) if part)
        bios = " ".join(part for part in (hardware["bios_vendor"], hardware["bios_version"]) if part)
        details = (self.formats.known(hardware["os_name"]),
                   self.text("kernel", value=self.formats.known(hardware["kernel_version"])),
                   hardware["computer_name"], hardware["system_architecture"],
                   self.text("board", value=motherboard) if motherboard else "",
                   f"BIOS {bios}" if bios else "", self.text("uptime", value=self.formats.uptime(self.data["uptime"])))
        set_text(self.system, " · ".join(detail for detail in details if detail))

        for card, render in ((self.overview, self.render_overview), (self.cpu, self.render_cpu),
                             (self.gpu, self.render_gpu), (self.ram, self.render_ram),
                             (self.disk, self.render_disk), (self.network, self.render_network)):
            if not card.collapsed:
                render()

    def render_overview(self):
        data = self.data
        formats = self.formats
        for key, value, formatter in (
            ("cpu_load", data["cpu_total_usage"], formats.percent),
            ("gpu_load", data["gpu_load"], formats.percent),
            ("ram", data["ram_usage"], formats.percent),
            ("cpu_temp", data["cpu_temperature"], formats.temperature),
            ("gpu_temp", data["gpu_temperature"] if len(self.hardware["gpu_names"]) == 1 else None,
             formats.temperature),
            ("disk", data["disk_usage"], formats.percent),
            ("receive", data["network_download_speed"], formats.rate),
            ("send", data["network_upload_speed"], formats.rate),
        ):
            self.overview.show(key, formatter(value))

    def render_cpu(self):
        data = self.data
        formats = self.formats
        set_text(self.cpu.subtitle, formats.known(self.hardware["cpu_name"]))
        self.cpu.show("count", f"{formats.number(data['cpu_cores'])} / {formats.number(data['cpu_threads'])}")
        self.show_series(self.cpu, "load", self.series.get("cpu_load"), formats.percent)
        self.show_series(self.cpu, "temp", self.series.get("cpu_temp"), formats.temperature)
        loads = data["cpu_usage"] or ()
        frequencies = data["cpu_frequency"] or ()
        rows = {}
        for index in range(max(len(loads), len(frequencies), data["cpu_threads"] or 0)):
            name = str(index)
            load = self.series.get(index)
            rows[name] = (
                name, formats.percent(load.current if load else None),
                formats.number(frequencies[index].current if index < len(frequencies) else None),
                formats.percent(load.minimum if load else None), formats.percent(load.maximum if load else None),
            )
        sync_table(self.cores, rows)

    def render_ram(self):
        data = self.data
        formats = self.formats
        set_text(self.ram.subtitle, self.text("memory_caption"))
        self.ram.show("used", formats.used_total(data["ram_used"], data["ram_total"]))
        self.ram.show("available", formats.gib(data["ram_available"]))
        self.ram.show("swap", formats.used_total(data["swap_used"], data["swap_total"]))
        self.show_series(self.ram, "load", self.series.get("ram_load"), formats.percent)
        self.show_series(self.ram, "swap_load", self.series.get("swap_load"), formats.percent)

    def render_gpu(self):
        names = self.hardware["gpu_names"]
        addresses = self.hardware["gpu_addresses"]
        choices = {f"GPU {index}": (name, address)
                   for index, (name, address) in enumerate(zip(names, addresses), start=1)}
        selected = self.gpu.select_device(choices)
        subtitle, address = choices.get(selected, (self.text("unavailable"), None))
        set_text(self.gpu.subtitle, subtitle)

        formats = self.formats
        gpu = self.data["gpu_data"].get(address, {})
        temp_series = self.series.get(("gpu", address, "temperature"))
        load_series = self.series.get(("gpu", address, "load"))
        if not choices:
            load_series = self.series.get("gpu_load")
        self.show_series(self.gpu, "temp", temp_series, formats.temperature)
        self.show_series(self.gpu, "load", load_series, formats.percent)

        mhz = " " + self.text("mhz")
        self.gpu.show("clock", formats.number(gpu.get("core_clock"), mhz))
        self.gpu.show("memory_clock", formats.number(gpu.get("memory_clock"), mhz))
        vram_used, vram_total = gpu.get("vram_used"), gpu.get("vram_total")
        self.gpu.show("vram", formats.used_total(
            vram_used / 1024**3 if vram_used is not None else None,
            vram_total / 1024**3 if vram_total is not None else None,
        ))
        self.gpu.show("vram_usage", formats.percent(gpu.get("vram_usage")))
        self.gpu.show("fan", formats.number(gpu.get("fan_rpm"), " " + self.text("rpm")))

    def render_disk(self):
        data = self.data
        formats = self.formats
        unavailable = self.text("unavailable")
        choices = {disk["name"]: disk for disk in self.hardware["storage_devices"]}
        selected = self.disk.select_device(choices)
        disk = choices.get(selected, {})
        set_text(self.disk.subtitle, " · ".join(
            part for part in (disk.get("model") or selected, disk.get("type"),
                              formats.volume(disk["size"]) if disk.get("size") is not None else "") if part
        ) or unavailable)
        # Показываем температуру только там, где единственный NVMe можно определить по списку дисков.
        nvme = [name for name, info in choices.items() if info["type"] == "NVMe SSD"]
        sensor = self.series.get("nvme_temp") if nvme == [selected] else None
        self.show_series(self.disk, "temp", sensor, formats.temperature)
        for operation in ("read", "write"):
            self.show_series(self.disk, operation, self.series.get(("disk", selected, operation)), formats.rate)
        self.disk.show("read_total", formats.volume(data["disk_read"]))
        self.disk.show("write_total", formats.volume(data["disk_write"]))
        rows = {partition.mountpoint: (partition.mountpoint, unavailable, unavailable, unavailable)
                for partition in data["disk_partitions"]}
        rows["/"] = ("/", formats.gib(data["disk_total"]), formats.gib(data["disk_used"]), formats.gib(data["disk_free"]))
        sync_table(self.filesystems, rows)

    def render_network(self):
        data = self.data
        formats = self.formats
        names = sorted(data["network_interfaces"].keys() | data["network_stats"].keys())
        interface = self.network.select_device(names, preferred_network(data))
        set_text(self.network.subtitle, interface or self.text("unavailable"))
        self.network.show("receive_total", formats.volume(data["network_received"]))
        self.network.show("send_total", formats.volume(data["network_sent"]))
        self.show_series(self.network, "receive", self.series.get("network_download"), formats.rate)
        self.show_series(self.network, "send", self.series.get("network_upload"), formats.rate)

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
        raise SystemExit(f"{Localization().text('tk_start_error')}: {error}") from None
