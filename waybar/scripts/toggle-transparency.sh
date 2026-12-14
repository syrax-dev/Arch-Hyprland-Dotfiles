#!/usr/bin/env bash

config_dir="${XDG_CONFIG_HOME:-$HOME/.config}"
mode=${1:-apps}
case "$mode" in
    apps)
        enabled="$config_dir/hypr/transparency-enabled"
        title='App Transparency'
        ;;
    island)
        enabled="$config_dir/hypr/island-transparency-enabled"
        title='Island Transparency'
        ;;
    *) exit 2 ;;
esac
exec 9>"${XDG_RUNTIME_DIR:?}/island-transparency.lock" || exit 1
flock -n 9 || exit 0

if [[ ! -f $enabled ]]; then
    message="Turn on $title?"
    enabling=true
else
    message="Turn off $title?"
    enabling=false
fi

yes='󰄬'
no='󰅙'

choice=$(printf '%s\n' "$yes" "$no" | "$config_dir/rofi/shared/confirm.sh" "$message" -no-custom -selected-row 1) || exit 0
[[ $choice == "$yes" ]] || exit 0

if $enabling; then
    touch -- "$enabled" || exit 1
else
    rm -- "$enabled" || exit 1
fi

theme_config="$config_dir/waybar/desktop_themes.py"
sync_mode() {
    if [[ $mode == island ]]; then
        /usr/bin/python "$theme_config" --sync-swayosd
    else
        /usr/bin/python "$theme_config" --sync-mode
    fi
}

if ! sync_mode || ! hyprctl reload >/dev/null; then
    if $enabling; then
        rm -- "$enabled"
    else
        touch -- "$enabled"
    fi
    sync_mode
    exit 1
fi
