#!/usr/bin/env bash
set -euo pipefail

data_dir=${XDG_DATA_HOME:-"$HOME/.local/share"}
app_dir="$data_dir/pcmonitoringlinux"
menu_file="$data_dir/applications/pcmonitoringlinux.desktop"
bin_dir=${PCMONITORINGLINUX_BIN_DIR:-"$HOME/.local/bin"}
command_file="$bin_dir/pcmonitoringlinux"

if (( EUID == 0 )) || [[ $data_dir != /* || $bin_dir != /* ]]; then
    printf '%s\n' 'Запусти uninstall.sh от обычного пользователя с абсолютными путями установки.' >&2
    exit 1
fi

if [[ -L $command_file && $(readlink -- "$command_file") == "$app_dir/pcmonitoringlinux" ]]; then
    rm -- "$command_file"
fi
if [[ ! -L $menu_file && -f $menu_file ]] && grep -Fxq 'X-PCMonitoringLinux-Managed=true' "$menu_file"; then
    rm -- "$menu_file"
fi
if [[ ! -L $app_dir && -f $app_dir/.pcmonitoringlinux-installed ]]; then
    rm -rf -- "$app_dir"
fi

printf '%s\n' 'Пользовательская установка PCMonitoringLinux удалена.'
