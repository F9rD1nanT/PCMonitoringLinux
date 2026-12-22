# PCMonitoringLinux

[English](#english) · [Русский](#русский)

## English

PCMonitoringLinux is a real-time system resource monitor for Linux, built with Python and Tkinter. It brings CPU, GPU, memory, storage, and network metrics together in one desktop window.

### Features

| Area | Measurements and information |
| --- | --- |
| CPU | Overall and per-thread utilization, per-thread frequency, physical core and logical processor counts, and temperature where available. |
| GPU | Detected graphics card models, utilization from an available driver counter, and temperature where available. |
| Memory and swap | RAM utilization, used, total, and available RAM, plus swap utilization and capacity. |
| Storage | Detected drive models and capacities, space usage for the root filesystem, NVMe temperature where available, and total bytes read and written across drives. |
| Network | Live receive and transmit rates, total bytes received and sent, and automatic or manual network interface selection. |
| System information | Linux distribution, kernel version, CPU architecture, motherboard model, and BIOS details where available. |

- **Live charts** show up to 90 samples from the last 90 seconds. Hover over a point to see its value and when it was recorded.
- **Current, minimum, and maximum values** are shown for charted metrics with available data. Minimum and maximum values cover the current application session. The refresh interval can be set to **1, 2, or 5 seconds**.
- **Background monitoring** keeps collecting measurements and updating chart history while the window is hidden in the KDE Plasma system tray.

### System Requirements

- **Linux** with a graphical session that provides X11 or XWayland. The application and tray were tested on **EndeavourOS with KDE Plasma 6 on Wayland**.
- **Python 3.10 or later** with Tkinter (Tk 8.6), `venv`, and `pip`.
- **Bash**, `lscpu` and `lsblk` from `util-linux`, and `lspci` from `pciutils`. Git is required to clone and update the repository.
- **Python dependencies** from [requirements.txt](requirements.txt) are installed automatically. They are `psutil>=7.0,<8` and `dbus-next>=0.2.3,<0.3`. Installation requires access to PyPI or a local package index.
- **System tray** support requires a D-Bus session and a StatusNotifierItem host, such as the Plasma system tray.

### Installation

1. Clone the repository and enter the project directory. If Git is missing on EndeavourOS, install it first with `sudo pacman -S --needed git`.

   ```bash
   git clone https://github.com/F9rD1nanT/PCMonitoringLinux.git
   cd PCMonitoringLinux
   ```

2. Install the system dependencies on EndeavourOS. `xorg-xwayland` provides XWayland for the Tkinter window in a Wayland session. [Arch Linux package information](https://archlinux.org/packages/extra/x86_64/xorg-xwayland/)

   ```bash
   sudo pacman -S --needed python python-pip tk util-linux pciutils xorg-xwayland
   ```

3. Run the installer as your regular user. If your copy of the script lacks execute permission, first run `chmod +x install.sh`.

   ```bash
   ./install.sh
   ```

The installer creates a private Python virtual environment, installs the dependencies, and adds a launcher to your application menu.

### Launching the Application

Open **PCMonitoringLinux** from the application menu or run the following command in a terminal:

```bash
pcmonitoringlinux
```

The launcher uses the installed virtual environment automatically. If the shell cannot find the command, use `~/.local/bin/pcmonitoringlinux` or add `$HOME/.local/bin` to your `PATH`.

### Background Mode

- **Hide** closes the window from view while monitoring continues. The window’s close button has the same effect when the tray is available.
- **Show** restores the window with the latest readings and chart history. Clicking the tray icon also restores the window.
- **Exit** stops monitoring and quits the application.

If the icon is in the hidden items list, you can adjust its visibility in the Plasma system tray settings. When the tray is unavailable, the window’s close button quits the application.

### Updating

Quit the running application using **Exit** in the tray, or close the window if the tray is unavailable. Then run these commands from your existing checkout:

```bash
git pull --ff-only
./install.sh
```

The installer updates the existing per-user installation and installs any required dependencies. If you set a custom `XDG_DATA_HOME` or `PCMONITORINGLINUX_BIN_DIR` during installation, use the same values when updating.

### Uninstallation

From the project directory, run:

```bash
./uninstall.sh
```

The script removes the managed application directory, including its virtual environment, the launcher symlink, and the application menu entry. The default locations are:

- `~/.local/share/pcmonitoringlinux/`
- `~/.local/bin/pcmonitoringlinux`
- `~/.local/share/applications/pcmonitoringlinux.desktop`

The checkout stays in place. If you used custom installation paths, pass the same `XDG_DATA_HOME` and `PCMONITORINGLINUX_BIN_DIR` values to the uninstaller.

### Technologies

- **Python and Tkinter** for the desktop interface and canvas charts.
- **psutil, Linux sysfs, and system utilities** for resource measurements and hardware information.
- **dbus-next, D-Bus, StatusNotifierItem, and DBusMenu** for the tray icon and menu.
- **Bash and freedesktop desktop entries** for per-user installation and desktop integration.

### Known Limitations

- **Sensor availability depends on the hardware and drivers.** CPU temperature comes from `k10temp`, GPU temperature from `amdgpu`, and drive temperature from an NVMe sensor. The interface displays temperature for a single detected graphics card or a single identifiable NVMe drive, respectively. Missing readings are shown as **Недоступно** (*Unavailable*).
- **GPU utilization comes from the first detected `gpu_busy_percent` file.** Selecting another card changes the displayed model. The utilization source remains the same. GPU clock speeds, VRAM usage, and fan speeds are currently unavailable. If the utilization file exists but cannot be read, the application reports a sampling error and retries.
- **Network rates and totals are system-wide.** The interface selector changes the displayed interface. The charts continue to use aggregate counters. A rate is calculated after two valid samples. Until then, or when counters are unavailable, the displayed rate is zero.
- **Storage measurements are limited.** Space usage is available for the root filesystem (`/`). Read and write totals combine all drives, and live disk transfer rates are currently unavailable.
- **Chart history is kept in memory** and starts over when the application restarts. System uptime is currently unavailable.

## Русский

PCMonitoringLinux — приложение для мониторинга системных ресурсов Linux в реальном времени, разработанное на Python и Tkinter. В одном окне собраны показатели процессора, видеокарты, памяти, накопителей и сети.

### Возможности

| Раздел | Показатели и сведения |
| --- | --- |
| Процессор | Общая загрузка и загрузка каждого логического процессора, частоты логических процессоров, число физических ядер и логических процессоров, температура при наличии датчика. |
| Видеокарта | Модели обнаруженных видеокарт, загрузка по доступному счётчику драйвера и температура при наличии датчика. |
| Память и подкачка | Загрузка оперативной памяти, занятый, общий и доступный объёмы RAM, а также загрузка и объём подкачки. |
| Накопители | Модели и объёмы обнаруженных накопителей, использование места на корневой файловой системе, температура NVMe при наличии датчика и суммарный объём прочитанных и записанных данных. |
| Сеть | Текущая скорость приёма и передачи, суммарный объём принятого и переданного трафика, автоматический и ручной выбор сетевого интерфейса. |
| Сведения о системе | Дистрибутив Linux, версия ядра, архитектура процессора, модель материнской платы и сведения о BIOS при их наличии. |

- **Графики в реальном времени** показывают до 90 замеров за последние 90 секунд. Наведи курсор на точку, чтобы увидеть значение и время замера.
- **Текущие, минимальные и максимальные значения** отображаются для показателей с графиками, по которым есть данные. Минимум и максимум считаются за текущий сеанс приложения. Интервал обновления можно установить на **1, 2 или 5 секунд**.
- **Фоновый мониторинг** продолжает сбор данных и обновление истории графиков, пока окно скрыто в системном лотке KDE Plasma.

### Системные требования

- **Linux** с графическим сеансом X11 или XWayland. Приложение и системный лоток проверены в **EndeavourOS с KDE Plasma 6 под Wayland**.
- **Python 3.10 или новее** с Tkinter (Tk 8.6), `venv` и `pip`.
- **Bash**, `lscpu` и `lsblk` из пакета `util-linux`, а также `lspci` из `pciutils`. Для клонирования и обновления репозитория нужен Git.
- **Зависимости Python** из [requirements.txt](requirements.txt) устанавливаются автоматически. Это `psutil>=7.0,<8` и `dbus-next>=0.2.3,<0.3`. Для установки нужен доступ к PyPI или локальному индексу пакетов.
- **Системный лоток** требует сеанса D-Bus и поддержки StatusNotifierItem, например системного лотка Plasma.

### Установка

1. Клонируй репозиторий и перейди в папку проекта. Если в EndeavourOS ещё нет Git, сначала установи его командой `sudo pacman -S --needed git`.

   ```bash
   git clone https://github.com/F9rD1nanT/PCMonitoringLinux.git
   cd PCMonitoringLinux
   ```

2. Установи системные зависимости в EndeavourOS. Пакет `xorg-xwayland` позволяет открыть окно Tkinter в сеансе Wayland. [Сведения о пакете в Arch Linux](https://archlinux.org/packages/extra/x86_64/xorg-xwayland/)

   ```bash
   sudo pacman -S --needed python python-pip tk util-linux pciutils xorg-xwayland
   ```

3. Запусти установщик под обычной учётной записью. Если у копии скрипта нет права на выполнение, сначала выполни `chmod +x install.sh`.

   ```bash
   ./install.sh
   ```

Установщик создаёт отдельное виртуальное окружение Python, устанавливает зависимости и добавляет ярлык в меню приложений.

### Запуск приложения

Открой **PCMonitoringLinux** из меню приложений или выполни в терминале:

```bash
pcmonitoringlinux
```

Команда запуска автоматически использует установленное виртуальное окружение. Если оболочка не находит команду, запусти `~/.local/bin/pcmonitoringlinux` или добавь `$HOME/.local/bin` в `PATH`.

### Фоновый режим

- **Hide** скрывает окно и продолжает мониторинг. Если лоток доступен, кнопка закрытия окна действует так же.
- **Show** возвращает окно с последними показаниями и историей графиков. Окно также можно открыть щелчком по значку в лотке.
- **Exit** останавливает мониторинг и завершает приложение.

Если значок оказался в списке скрытых элементов, его видимость можно изменить в настройках системного лотка Plasma. Если лоток недоступен, кнопка закрытия окна завершает приложение.

### Обновление

Заверши работу приложения через **Exit** в лотке. Если лоток недоступен, закрой окно. Затем выполни следующие команды из папки уже клонированного проекта:

```bash
git pull --ff-only
./install.sh
```

Установщик обновляет существующую пользовательскую установку и устанавливает необходимые зависимости. Если при установке были заданы свои значения `XDG_DATA_HOME` или `PCMONITORINGLINUX_BIN_DIR`, используй их и при обновлении.

### Удаление

Из папки проекта выполни:

```bash
./uninstall.sh
```

Скрипт удаляет каталог установленного приложения вместе с виртуальным окружением, символическую ссылку для запуска и ярлык из меню приложений. Пути по умолчанию:

- `~/.local/share/pcmonitoringlinux/`
- `~/.local/bin/pcmonitoringlinux`
- `~/.local/share/applications/pcmonitoringlinux.desktop`

Клонированный репозиторий остаётся на месте. Если при установке использовались свои пути, передай скрипту удаления те же значения `XDG_DATA_HOME` и `PCMONITORINGLINUX_BIN_DIR`.

### Используемые технологии

- **Python и Tkinter** для графического интерфейса и графиков на Canvas.
- **psutil, Linux sysfs и системные утилиты** для сбора показателей и сведений об оборудовании.
- **dbus-next, D-Bus, StatusNotifierItem и DBusMenu** для значка и меню системного лотка.
- **Bash и ярлыки формата freedesktop** для пользовательской установки и интеграции с рабочим столом.

### Известные ограничения

- **Доступность датчиков зависит от оборудования и драйверов.** Температура CPU берётся из `k10temp`, температура GPU — из `amdgpu`, температура накопителя — из датчика NVMe. Интерфейс показывает температуру для одной обнаруженной видеокарты или одного однозначно определённого диска NVMe соответственно. Отсутствующие показания отображаются как **Недоступно**.
- **Загрузка GPU берётся из первого найденного файла `gpu_busy_percent`.** Выбор другой видеокарты меняет отображаемую модель. Источник данных о загрузке остаётся прежним. Частоты GPU, использование VRAM и скорость вентиляторов пока недоступны. Если файл загрузки существует, но его не удаётся прочитать, приложение сообщает об ошибке и повторяет замер.
- **Скорости и объёмы трафика рассчитываются по всей системе.** Выбор интерфейса меняет отображаемый интерфейс. Графики продолжают использовать суммарные счётчики. Для расчёта скорости нужны два действительных замера. До их получения или при недоступности счётчиков отображается нулевая скорость.
- **Показатели накопителей ограничены.** Данные об использовании места доступны для корневой файловой системы (`/`). Объёмы чтения и записи суммируются по всем накопителям. Текущие скорости чтения и записи пока недоступны.
- **История графиков хранится в памяти** и начинается заново после перезапуска приложения. Время работы системы пока недоступно.
