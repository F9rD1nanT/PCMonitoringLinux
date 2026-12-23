#!/usr/bin/env bash
set -euo pipefail

source_dir=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
data_dir=${XDG_DATA_HOME:-"$HOME/.local/share"}
bin_dir=${PCMONITORINGLINUX_BIN_DIR:-"$HOME/.local/bin"}
app_dir="$data_dir/pcmonitoringlinux"
menu_file="$data_dir/applications/pcmonitoringlinux.desktop"
command_file="$bin_dir/pcmonitoringlinux"

if (( EUID == 0 )); then
    printf '%s\n' 'Запусти install.sh от обычного пользователя.' >&2
    exit 1
fi

if [[ $data_dir != /* || $bin_dir != /* ]]; then
    printf '%s\n' 'XDG_DATA_HOME и PCMONITORINGLINUX_BIN_DIR должны быть абсолютными путями.' >&2
    exit 1
fi

for dependency in python3 lscpu lsblk lspci; do
    if ! command -v "$dependency" >/dev/null; then
        printf 'Требуется команда %s. Список пакетов есть в README.md.\n' "$dependency" >&2
        exit 1
    fi
done
if ! python3 -c 'import tkinter' >/dev/null; then
    printf '%s\n' 'Для Python нужен Tkinter. Установи системный пакет из README.md.' >&2
    exit 1
fi

if [[ -L $app_dir || ( -e $app_dir && ! -f $app_dir/.pcmonitoringlinux-installed ) ]]; then
    printf 'Каталог уже занят: %s\n' "$app_dir" >&2
    exit 1
fi
if [[ -e $command_file || -L $command_file ]]; then
    if [[ ! -L $command_file || $(readlink -- "$command_file") != "$app_dir/pcmonitoringlinux" ]]; then
        printf 'Команда уже существует: %s\n' "$command_file" >&2
        exit 1
    fi
fi
if [[ -L $menu_file ]] || { [[ -e $menu_file ]] && ! grep -Fxq 'X-PCMonitoringLinux-Managed=true' "$menu_file"; }; then
    printf 'Ярлык уже существует: %s\n' "$menu_file" >&2
    exit 1
fi

mkdir -p -- "$bin_dir" "$data_dir/applications"
if [[ ! -d $app_dir ]]; then
    mkdir -- "$app_dir"
    # При ошибке первой установки убираем только что созданный каталог приложения.
    trap 'rm -rf -- "$app_dir"' EXIT
    touch -- "$app_dir/.pcmonitoringlinux-installed"
fi

python3 -m venv "$app_dir/.venv"
"$app_dir/.venv/bin/python" -m pip install -r "$source_dir/requirements.txt"
# Явный список файлов исключает рабочее окружение, резервные копии и черновики.
install -m 644 -- "$source_dir/main.py" "$source_dir/Interface.py" "$source_dir/localization.py" \
    "$source_dir/requirements.txt" "$source_dir/README.md" "$app_dir/"
install -d -- "$app_dir/locales"
install -m 644 -- "$source_dir"/locales/*.json "$app_dir/locales/"
install -m 755 -- "$source_dir/uninstall.sh" "$app_dir/"
# При обновлении графики уже находятся в Interface.py.
rm -f -- "$app_dir/monitor_charts.py"

cat > "$app_dir/pcmonitoringlinux" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail
app_dir=$(dirname -- "$(readlink -f -- "$0")")
exec "$app_dir/.venv/bin/python" "$app_dir/Interface.py" "$@"
LAUNCHER
chmod 755 -- "$app_dir/pcmonitoringlinux"

# Меню запускает команду по полному пути, даже если его PATH отличается от терминала.
python3 - "$source_dir/pcmonitoringlinux.desktop" "$app_dir/pcmonitoringlinux.desktop" "$command_file" <<'PY'
from pathlib import Path
import sys

template, destination = map(Path, sys.argv[1:3])
launcher = sys.argv[3].replace("%", "%%")
quoted = "".join("\\" + char if char in '\\"$`' else char for char in launcher)
quoted = quoted.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
destination.write_text(template.read_text(encoding="utf-8").replace(
    "Exec=pcmonitoringlinux\n", f'Exec="{quoted}"\n'
), encoding="utf-8")
PY
trap - EXIT
ln -sfn -- "$app_dir/pcmonitoringlinux" "$command_file"
install -m 644 -- "$app_dir/pcmonitoringlinux.desktop" "$menu_file"

printf 'Установлено. Запуск из меню PCMonitoringLinux или командой pcmonitoringlinux.\n'
case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) printf 'Для запуска по имени добавь %s в PATH или используй %s.\n' "$bin_dir" "$command_file" ;;
esac
