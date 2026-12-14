#!/bin/bash

cache_dir="$HOME/.cache"
index_file="$cache_dir/wallpaper-current"
transition_file="$cache_dir/wallpaper-last-transition"

mkdir -p "$cache_dir" || exit 1
exec 9>"$cache_dir/wallpaper-switcher.lock" || exit 1
flock 9 || exit 1

if (($#)); then
    wallpaper=$1
else
    theme_folder=$(python3 "$HOME/.config/waybar/desktop_themes.py") || exit 1
    [[ -n $theme_folder ]] || exit 1
    wall_dir="$HOME/Pictures/Wallpapers/$theme_folder"
    [[ -d $wall_dir ]] || exit 1
    mapfile -d '' -t wallpapers < <(
        find "$wall_dir" -type f \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' -o -iname '*.gif' \) -print0 |
            sort -z
    )
    total=${#wallpapers[@]}
    ((total)) || exit 1
    index=0
    if [[ -f $index_file ]]; then
        read -r saved_index < "$index_file"
        if [[ $saved_index =~ ^[0-9]{1,9}$ ]]; then
            index=$((10#$saved_index % total))
        fi
    fi
    wallpaper=${wallpapers[index]}
fi
[[ -f $wallpaper ]] || exit 1

wallpaper_client=swww
if ! command -v "$wallpaper_client" >/dev/null; then
    wallpaper_client=awww
fi
wallpaper_daemon="$wallpaper_client-daemon"

if ! "$wallpaper_client" query >/dev/null 2>&1; then
    pgrep -x "$wallpaper_daemon" >/dev/null || "$wallpaper_daemon" 9>&- &
    for ((attempt = 0; attempt < 15; attempt++)); do
        "$wallpaper_client" query >/dev/null 2>&1 && break
        sleep 0.1
    done
fi

effects=(fade wipe wave grow outer)
last_effect=
if [[ -f $transition_file ]]; then
    read -r last_effect < "$transition_file"
fi
choices=()
for effect in "${effects[@]}"; do
    [[ $effect == "$last_effect" ]] || choices+=("$effect")
done
effect=${choices[RANDOM % ${#choices[@]}]}

args=(--transition-type "$effect" --transition-fps 144 --transition-bezier .42,0,.58,1)
case "$effect" in
    fade)
        args+=(--transition-duration 1.1) ;;
    wipe|wave)
        angles=(25 55 115 155 205 245 300 335)
        args+=(--transition-duration 1.25 --transition-step 13
               --transition-angle "${angles[RANDOM % ${#angles[@]}]}")
        [[ $effect != wave ]] || args+=(--transition-wave 28,18) ;;
    grow|outer)
        origins=(center top-left top-right bottom-left bottom-right)
        args+=(--transition-duration 1.3 --transition-step 13
               --transition-pos "${origins[RANDOM % ${#origins[@]}]}") ;;
esac

"$wallpaper_client" img "${args[@]}" -- "$wallpaper" || exit 1
printf '%s\n' "$effect" > "$transition_file"
if (($# == 0)); then
    printf '%s\n' "$(((index + 1) % total))" > "$index_file"
fi
