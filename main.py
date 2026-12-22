import psutil
from pathlib import Path
import platform
import json
import subprocess
import time

previous_recv = None
previous_sent = None
previous_time = None

def get_sensor_data():
    """Выполняет один исходный замер для интерфейса."""

    global previous_recv, previous_sent, previous_time
    # ==================== CPU ====================

    # Загрузка каждого логического процессора
    cpu_usage = psutil.cpu_percent(interval=1, percpu=True)

    # Общая загрузка CPU за тот же замер
    cpu_total_usage = sum(cpu_usage) / len(cpu_usage) if cpu_usage else None

    # Количество физических ядер
    cpu_cores = psutil.cpu_count(logical=False)

    # Количество логических процессоров
    cpu_threads = psutil.cpu_count(logical=True)

    # Частота каждого логического процессора
    try:
        cpu_frequency = psutil.cpu_freq(percpu=True)
    except OSError:
        cpu_frequency = None

    # Получение всех температурных датчиков
    temperature = psutil.sensors_temperatures()

    # Температура процессора
    cpu_temperature = temperature["k10temp"][0].current if temperature.get("k10temp") else None


    # ==================== RAM ====================

    # Получение данных оперативной памяти
    ram = psutil.virtual_memory()

    # Общий объём оперативной памяти
    ram_total = ram.total / 1024**3

    # Используемая оперативная память
    ram_used = ram.used / 1024**3

    # Доступная оперативная память
    ram_available = ram.available / 1024**3

    # Загрузка оперативной памяти в процентах
    ram_usage = ram.percent


    # ==================== SWAP ====================

    swap = psutil.swap_memory()

    swap_total = swap.total / 1024**3
    swap_used = swap.used / 1024**3
    swap_free = swap.free / 1024**3
    swap_usage = swap.percent


    # ==================== GPU ====================

    # Температура видеокарты AMD
    gpu_temperature = temperature["amdgpu"][0].current if temperature.get("amdgpu") else None
    drm_path = Path("/sys/class/drm")
    gpu_paths = drm_path.glob("card*/device/gpu_busy_percent")
    gpu_load = None
    for i in gpu_paths:
        gpu_load= int(i.read_text().strip())
        break
   

    # ==================== SSD ====================

    # Температура NVMe SSD
    nvme_temperature = temperature["nvme"][0].current if temperature.get("nvme") else None

    # Список разделов накопителей
    disk_partitions = psutil.disk_partitions()

    # Использование системного раздела
    disk = psutil.disk_usage("/")

    disk_total = disk.total / 1024**3
    disk_used = disk.used / 1024**3
    disk_free = disk.free / 1024**3
    disk_usage = disk.percent

    # Статистика чтения и записи
    disk_io = psutil.disk_io_counters()

    disk_read = disk_io.read_bytes if disk_io is not None else None
    disk_write = disk_io.write_bytes if disk_io is not None else None


    # ==================== NETWORK ====================

    # Сетевые интерфейсы
    try:
        network_interfaces = psutil.net_if_addrs()
    except OSError:
        network_interfaces = {}

    # Статистика сетевых интерфейсов
    try:
        network_stats = psutil.net_if_stats()
    except OSError:
        network_stats = {}

    # Полученные и отправленные данные
    network = psutil.net_io_counters()

    network_received = network.bytes_recv if network is not None else None
    network_sent = network.bytes_sent if network is not None else None

    # Текущее время измерения
    current_time = time.monotonic()

    # Скорость приёма и передачи
    network_download_speed = 0
    network_upload_speed = 0

    if (
    previous_recv is not None
    and previous_sent is not None
    and previous_time is not None
    and network_received is not None
    and network_sent is not None
    ):
        elapsed_time = current_time - previous_time

        if elapsed_time > 0:
            network_download_speed = max(
                0, network_received - previous_recv
            ) / elapsed_time

            network_upload_speed = max(
                0, network_sent - previous_sent
            ) / elapsed_time

    previous_recv = network_received
    previous_sent = network_sent
    previous_time = current_time


    # ==================== SYSTEM ====================

    # # Время запуска операционной системы
    # boot_time = psutil.boot_time()

    # mein_command = subprocess.run(args=["lscpu", "--json"], capture_output=True, text=True)


    # name_von_cpu = json.loads(mein_command.stdout)


    # for item in name_von_cpu["lscpu"]:
    #     if item["field"] == "Model name:":
    #         a = item["data"]
    #     break

    return {
        "cpu_usage": cpu_usage,
        "cpu_total_usage": cpu_total_usage,
        "cpu_cores": cpu_cores,
        "cpu_threads": cpu_threads,
        "cpu_frequency": cpu_frequency,
        "temperature": temperature,
        "cpu_temperature": cpu_temperature,
        "ram_total": ram_total,
        "ram_used": ram_used,
        "ram_available": ram_available,
        "ram_usage": ram_usage,
        "swap_total": swap_total,
        "swap_used": swap_used,
        "swap_free": swap_free,
        "swap_usage": swap_usage,
        "gpu_temperature": gpu_temperature,
        "gpu_load": gpu_load,
        "nvme_temperature": nvme_temperature,
        "disk_partitions": disk_partitions,
        "disk_total": disk_total,
        "disk_used": disk_used,
        "disk_free": disk_free,
        "disk_usage": disk_usage,
        "disk_read": disk_read,
        "disk_write": disk_write,
        "network_interfaces": network_interfaces,
        "network_stats": network_stats,
        "network_received": network_received,
        "network_sent": network_sent,
        "network_download_speed": network_download_speed,
        "network_upload_speed": network_upload_speed,
    }


def read_dmi_value(path):
    # На некоторых компьютерах файлы DMI отсутствуют или закрыты для чтения.
    try:
        return path.read_text().strip()
    except OSError:
        return None


def get_hardware_info():
    """Передаёт интерфейсу характеристики из исходных команд."""
    # ================= CPU INFORMATION =================

    # Выполняем системную команду lscpu.
    # Получаем информацию о процессоре в формате JSON.
    cpu_command = subprocess.run(
        args=["env", "LC_ALL=C", "lscpu", "--json"],
        capture_output=True,
        text=True
    )

    # Преобразуем текст JSON в словарь Python.
    cpu_info = json.loads(cpu_command.stdout)

    # Значение по умолчанию, если модель не найдена.
    cpu_name = "Unknown"

    # Перебираем список словарей внутри ключа "lscpu".
    for item in cpu_info["lscpu"]:

        # Проверяем, содержит ли поле название процессора.
        if item["field"] == "Model name:":

            # Извлекаем название процессора.
            cpu_name = item["data"]

            # Завершаем цикл после нахождения модели.
            break

    # Выводим название процессора для проверки.
    if __name__ == "__main__":
        print(cpu_name)


    # ================= GPU INFORMATION =================

    # Получаем список устройств, подключённых через PCI.
    gpu_command = subprocess.run(
        args=["env", "LC_ALL=C", "lspci"],
        capture_output=True,
        text=True
    )

    # Создаём список для хранения названий видеокарт.
    gpu_names = []

    # Перебираем каждую строку вывода команды.
    for item in gpu_command.stdout.splitlines():

        # Проверяем, относится ли устройство к видеокартам.
        if any(category in item for category in (
            "VGA compatible controller:",
            "3D controller:",
            "Display controller:"
        )):

            # Извлекаем название видеокарты.
            gpu_name = item.split(": ", 1)[1]

            # Добавляем видеокарту в список.
            gpu_names.append(gpu_name)



    # ================= MOTHERBOARD INFORMATION =================

    # Директория с информацией об оборудовании.
    dmi_path = Path("/sys/class/dmi/id")

    # Производитель материнской платы.
    motherboard_vendor = read_dmi_value(dmi_path / "board_vendor")

    # Модель материнской платы.
    motherboard_name = read_dmi_value(dmi_path / "board_name")

    # Версия BIOS.
    bios_version = read_dmi_value(dmi_path / "bios_version")

    # Производитель BIOS.
    bios_vendor = read_dmi_value(dmi_path / "bios_vendor")


    # ================= STORAGE INFORMATION =================

    # Получаем информацию обо всех физических накопителях.
    storage_command = subprocess.run(
        args=[
            "lsblk", "--json", "--nodeps", "--bytes",
            "--output", "NAME,MODEL,SIZE,ROTA,TRAN,TYPE"
        ],
        capture_output=True,
        text=True
    )

    # Преобразуем JSON в словарь Python.
    storage_info = json.loads(storage_command.stdout)

    # Список обнаруженных накопителей.
    storage_devices = []

    # Перебираем обнаруженные устройства.
    for item in storage_info["blockdevices"]:

        # Пропускаем устройства, не являющиеся дисками.
        if item["type"] != "disk":
            continue

        # Определяем тип накопителя.
        if item["tran"] == "nvme":
            storage_type = "NVMe SSD"
        elif item["rota"]:
            storage_type = "HDD"
        else:
            storage_type = "SSD"

        # Формируем словарь с характеристиками накопителя.
        storage_device = {
            "name": item["name"],
            "model": item["model"],
            "type": storage_type,
            "size": item["size"],
            "connection": item["tran"]
        }

        # Добавляем накопитель в общий список.
        storage_devices.append(storage_device)


    # ================= OS INFORMATION =================

    # Получаем информацию о дистрибутиве Linux.
    try:
        os_info = platform.freedesktop_os_release()
    except OSError:
        os_info = {}

    # Название дистрибутива.
    os_name = os_info.get("PRETTY_NAME", "Unknown")

    # Версия ядра Linux.
    kernel_version = platform.release()

    # Архитектура системы.
    system_architecture = platform.machine()

    # Имя компьютера.
    computer_name = platform.node()

    return {
        "cpu_name": cpu_name,
        "gpu_names": gpu_names,
        "motherboard_vendor": motherboard_vendor,
        "motherboard_name": motherboard_name,
        "bios_version": bios_version,
        "bios_vendor": bios_vendor,
        "storage_devices": storage_devices,
        "os_name": os_name,
        "kernel_version": kernel_version,
        "system_architecture": system_architecture,
        "computer_name": computer_name,
    }

    
    


if __name__ == "__main__":
    get_sensor_data()
    get_hardware_info()
