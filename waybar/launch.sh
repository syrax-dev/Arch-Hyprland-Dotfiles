#!/bin/bash
set -eu

config_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/waybar"
runtime_dir="${XDG_RUNTIME_DIR:?}/waybar"
mkdir -p "$state_dir" "$runtime_dir"
exec 9>"$runtime_dir/launch.lock"
flock 9

# Keep the inbox available while switching layouts or hiding the bar.
nohup flock -n "$runtime_dir/inbox.lock" /usr/bin/python "$config_dir/notifications.py" \
    >> "$runtime_dir/inbox.log" 2>&1 </dev/null 9>&- &

layout=dynamic
if [[ -f "$state_dir/layout" ]]; then
    read -r layout < "$state_dir/layout" || layout=dynamic
    case "$layout" in default|dynamic) ;; *) layout=dynamic ;; esac
fi

stop_bar() {
    if [[ -f "$runtime_dir/island.pid" ]]; then
        local pid
        read -r pid < "$runtime_dir/island.pid" || pid=
        if [[ "$pid" =~ ^[0-9]+$ ]] &&
            [[ -r "/proc/$pid/cmdline" ]] &&
            tr '\0' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$config_dir/island.py"; then
            kill "$pid" 2>/dev/null || true
            # The outgoing Island releases the Spotify palette port during shutdown.
            for ((attempt = 0; attempt < 60; attempt++)); do
                [[ -r "/proc/$pid/cmdline" ]] &&
                    grep -zFxq "$config_dir/island.py" "/proc/$pid/cmdline" 2>/dev/null || break
                sleep 0.05
            done
        fi
        rm -f "$runtime_dir/island.pid"
    fi
    pkill -u "$UID" -x waybar || true
}

case "${1:-}" in
    --toggle-layout)
        if [[ "$layout" == dynamic ]]; then layout=default; else layout=dynamic; fi
        ;;
    --default) layout=default ;;
    --dynamic) layout=dynamic ;;
    "") ;;
    *) exit 2 ;;
esac

stop_bar
printf '%s\n' "$layout" > "$state_dir/layout"
bar=/usr/bin/waybar
if [[ -x "$HOME/.local/bin/waybar" ]]; then
    bar="$HOME/.local/bin/waybar"
fi

config="$config_dir/config.jsonc"
if [[ "$layout" == dynamic ]]; then config="$config_dir/dynamic.jsonc"; fi
gradient_source="$config_dir/scripts/text-gradient.c"
gradient_module="$runtime_dir/waybar-text-gradient.so"
if [[ ! -f "$gradient_module" || "$gradient_source" -nt "$gradient_module" ]]; then
    if command -v cc >/dev/null && pkg-config --exists gtk+-3.0 pangocairo; then
        # pkg-config emits a list of compiler arguments.
        if cc -shared -fPIC -O2 -Wall -Wextra -o "$gradient_module.tmp" "$gradient_source" \
            $(pkg-config --cflags --libs gtk+-3.0 pangocairo) > "$runtime_dir/gradient-build.log" 2>&1; then
            mv -f "$gradient_module.tmp" "$gradient_module"
        fi
    fi
fi
bar_env=()
if [[ -f "$gradient_module" ]]; then
    bar_env=("GTK_MODULES=${GTK_MODULES:+$GTK_MODULES:}$gradient_module")
fi
nohup env "${bar_env[@]}" "$bar" -c "$config" -s "$config_dir/style.css" > "$runtime_dir/waybar.log" 2>&1 </dev/null 9>&- &
if [[ "$layout" == dynamic ]]; then
    nohup /usr/bin/python "$config_dir/island.py" > "$runtime_dir/island.log" 2>&1 </dev/null 9>&- &
    printf '%s\n' "$!" > "$runtime_dir/island.pid"
fi
