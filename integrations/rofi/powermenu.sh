#!/usr/bin/env bash

## Rofi Powermenu Script (WORKING)

dir="$HOME/.config/rofi"
theme="powermenu"

# -----------------------------
# Info
# -----------------------------
uptime="$(uptime -p | sed 's/up //g')"
host="$USER"
distro="$(
  if [[ -r /etc/os-release ]]; then
    . /etc/os-release
  elif [[ -r /usr/lib/os-release ]]; then
    . /usr/lib/os-release
  fi
  printf '%s' "${NAME:-Linux}"
)"

# -----------------------------
# Icons (Nerd Font)
# -----------------------------
shutdown='󰐥'
reboot='󰜉'
lock='󰌾'
suspend='󰤄'
logout='󰍃'
yes='󰄬'
no='󰅙'

# -----------------------------
# Rofi main menu
# -----------------------------
rofi_cmd() (
  if hyprctl eval 'require("modules.decorations"):set_enabled(true)' >/dev/null 2>&1; then
    disable_power_blur() {
      hyprctl eval 'require("modules.decorations"):set_enabled(false)' >/dev/null 2>&1
    }
    trap disable_power_blur EXIT
  fi

  local escaped_distro distro_theme
  escaped_distro=${distro//\\/\\\\}
  escaped_distro=${escaped_distro//\"/\\\"}
  printf -v distro_theme 'textbox-prompt-colon { str: "%s"; }' "$escaped_distro"

  rofi -dmenu \
    -p "$host" \
    -mesg "Uptime: $uptime" \
    -theme "${dir}/${theme}.rasi" \
    -theme-str "$distro_theme"
)

# -----------------------------
# Confirmation menu
# -----------------------------
confirm_exit() {
  printf '%s\n' "$yes" "$no" | "${dir}/shared/confirm.sh" "$1"
}

# -----------------------------
# Show menu
# -----------------------------
run_rofi() {
  echo -e "$lock\n$suspend\n$logout\n$reboot\n$shutdown" | rofi_cmd
}

# -----------------------------
# Execute actions
# -----------------------------
run_cmd() {
  local prompt selected
  case "$1" in
    --shutdown) prompt="Shut down this computer?" ;;
    --reboot)   prompt="Restart this computer?" ;;
    --suspend)  prompt="Put this computer to sleep?" ;;
    --logout)   prompt="Log out of your session?" ;;
    *)          return 1 ;;
  esac
  selected="$(confirm_exit "$prompt")"

  if [[ "$selected" != "$yes" ]]; then
    exit 0
  fi

  case "$1" in
    --shutdown)
      systemctl poweroff
      ;;
    --reboot)
      systemctl reboot
      ;;
    --suspend)
      wpctl set-mute @DEFAULT_AUDIO_SINK@ 1
      systemctl suspend
      ;;
    --logout)
      if [[ "${XDG_CURRENT_DESKTOP:-}" == "Hyprland" || -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
        hyprctl dispatch exit
      elif [[ "$DESKTOP_SESSION" == "openbox" ]]; then
        openbox --exit
      elif [[ "$DESKTOP_SESSION" == "bspwm" ]]; then
        bspc quit
      elif [[ "$DESKTOP_SESSION" == "i3" ]]; then
        i3-msg exit
      elif [[ "$DESKTOP_SESSION" == "plasma" ]]; then
        qdbus org.kde.ksmserver /KSMServer logout 0 0 0
      fi
      ;;
  esac
}

# -----------------------------
# Handle selection
# -----------------------------
if [[ "${1:-}" == "--logout" ]]; then
  run_cmd --logout
  exit 0
fi

chosen="$(run_rofi)"

case "$chosen" in
  $shutdown)
    run_cmd --shutdown
    ;;
  $reboot)
    run_cmd --reboot
    ;;
 $lock)
  if command -v hyprlock >/dev/null; then
    hyprlock
  elif command -v swaylock >/dev/null; then
    swaylock
  elif command -v i3lock >/dev/null; then
    i3lock
  fi
  ;;
  $suspend)
    run_cmd --suspend
    ;;
  $logout)
    run_cmd --logout
    ;;
esac
