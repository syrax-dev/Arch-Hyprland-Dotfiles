#!/usr/bin/env bash

config_dir="${XDG_CONFIG_HOME:-$HOME/.config}"
message=$1
shift

rofi -dmenu -p 'Confirmation' -mesg "$message" \
    -theme "$config_dir/rofi/shared/confirm.rasi" "$@"
