#!/usr/bin/env bash
#
# Arch-Hyprland-Dotfiles installer
# https://github.com/syrax-dev/Arch-Hyprland-Dotfiles
#
# Installs packages and links all configs so you get the exact same
# Hyprland setup as the author's machine.
#
# Usage:
#   git clone https://github.com/syrax-dev/Arch-Hyprland-Dotfiles.git && cd Arch-Hyprland-Dotfiles
#   ./install.sh
#
#   ./install.sh --full            also install the full pkglist-full.txt (optional desktop integrations)
#   ./install.sh --no-packages     skip package installation, only install configs
#   ./install.sh --services        enable NetworkManager, Bluetooth, SDDM, reflector, tuned
#
set -euo pipefail

REPO_URL="https://github.com/syrax-dev/Arch-Hyprland-Dotfiles.git"
REPO_DIR_CLONE="$HOME/Arch-Hyprland-Dotfiles"

FULL=false
NO_PACKAGES=false
ENABLE_SERVICES=false

# ---------------------------------------------------------------------------
# Colored output helpers
# ---------------------------------------------------------------------------
C_RESET='\033[0m'
C_CYAN='\033[0;36m'
C_GREEN='\033[0;32m'
C_YELLOW='\033[1;33m'
C_RED='\033[0;31m'

info()  { echo -e "${C_CYAN}[*]${C_RESET} $*"; }
ok()    { echo -e "${C_GREEN}[+]${C_RESET} $*"; }
warn()  { echo -e "${C_YELLOW}[!]${C_RESET} $*"; }
die()   { echo -e "${C_RED}[x]${C_RESET} $*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
for arg in "$@"; do
    case "$arg" in
        --full)         FULL=true ;;
        --no-packages)  NO_PACKAGES=true ;;
        --services)     ENABLE_SERVICES=true ;;
        -h|--help)      sed -n '2,18p' "${BASH_SOURCE[0]}" ; exit 0 ;;
        *)              die "Unknown argument: $arg (run ./install.sh --help)" ;;
    esac
    shift
done

# ---------------------------------------------------------------------------
# Locate the repository directory.
# Works when run from a clone AND when piped in via curl | bash.
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -d "$SCRIPT_DIR/hypr" ]; then
    REPO_DIR="$SCRIPT_DIR"
else
    REPO_DIR="$REPO_DIR_CLONE"
    if [ ! -d "$REPO_DIR/.git" ]; then
        info "Running without a local repo, cloning to $REPO_DIR ..."
        git clone "$REPO_URL" "$REPO_DIR"
    fi
fi

CONFIG_DIR="$HOME/.config"

# ---------------------------------------------------------------------------
# Preflight checks
# ---------------------------------------------------------------------------
[ -n "${SUDO_USER:-}" ] && die "Do not run with sudo. Run as your normal user (you will be prompted for sudo)."
[ "$(id -u)" -eq 0 ]    && die "Do not run as root. Run as your normal user."

if ! grep -qEi 'ID=arch|ID=manjaro|ID=cachyos|ID=endeavouros' /etc/os-release 2>/dev/null; then
    die "This installer is written for Arch Linux and Arch-based distros only."
fi

command -v pacman >/dev/null 2>&1 || die "pacman not found. This is not an Arch-based system."

# ---------------------------------------------------------------------------
# 1. Ensure an AUR helper is present (yay preferred, paru acceptable)
# ---------------------------------------------------------------------------
ensure_aur_helper() {
    if command -v yay >/dev/null 2>&1; then
        AUR_HELPER="yay"
    elif command -v paru >/dev/null 2>&1; then
        AUR_HELPER="paru"
    else
        info "No AUR helper found. Installing yay (AUR) ..."
        sudo pacman -S --needed --noconfirm base-devel git
        mkdir -p "$HOME/.cache"
        git clone https://aur.archlinux.org/yay-bin.git "$HOME/.cache/yay-bin"
        ( cd "$HOME/.cache/yay-bin" && makepkg -si --noconfirm )
        AUR_HELPER="yay"
    fi
    ok "Using AUR helper: $AUR_HELPER"
}

install_packages() {
    local list_file="$1"
    local pkgs
    pkgs="$(grep -vE '^\s*(#|$)' "$REPO_DIR/$list_file" | tr '\n' ' ')"
    [ -z "$pkgs" ] && return 0
    info "Installing packages from $list_file ..."
    "$AUR_HELPER" -S --needed --noconfirm $pkgs
    ok "Packages installed."
}

# ---------------------------------------------------------------------------
# 2. Link configs from the repo into ~/.config
# ---------------------------------------------------------------------------
link_configs() {
    local backup_dir="${XDG_STATE_HOME:-$HOME/.local/state}/arch-hyprland-dotfiles/backups/$(date +%Y%m%d-%H%M%S)-$$"
    local source destination label
    while read -r source destination label; do
        destination="${destination/#@config/$CONFIG_DIR}"
        destination="${destination/#@local/$HOME/.local}"
        mkdir -p "$destination"
        rsync -a --backup --backup-dir="$backup_dir/$label" "$REPO_DIR/$source/" "$destination/"
    done <<'DIRECTORIES'
hypr @config/hypr hypr
waybar @config/waybar waybar
integrations/rofi @config/rofi rofi
integrations/bin @local/bin bin
DIRECTORIES

    local pair
    for pair in waybar/colors/default.css:waybar/colors/active.css \
                rofi/colors/default.rasi:rofi/colors/active.rasi \
                hypr/colors/default-hyprlock.conf:hypr/colors/hyprlock.conf; do
        source="$CONFIG_DIR/${pair%:*}"
        destination="$CONFIG_DIR/${pair#*:}"
        if [ ! -e "$destination" ]; then
            cp -- "$source" "$destination"
        fi
    done
    ok "Installed desktop configuration. Replaced files are backed up in $backup_dir."

}

# ---------------------------------------------------------------------------
# 3. Create wallpaper dir
# ---------------------------------------------------------------------------
init_wallpapers() {
    local wall_dir="$HOME/Pictures/Wallpapers"
    mkdir -p "$wall_dir"
    if [ -z "$(find "$wall_dir" -type f \( -iname '*.jpg' -o -iname '*.png' -o -iname '*.webp' \) 2>/dev/null)" ]; then
        warn "Wallpaper directory is empty: $wall_dir"
        warn "Add images under a palette folder, then use SUPER+W."
    fi
}

# ---------------------------------------------------------------------------
# 4. Optional: enable system services
# ---------------------------------------------------------------------------
enable_services() {
    local services=(
        "NetworkManager" "bluetooth" "sddm" "reflector.timer" "tuned"
    )
    for s in "${services[@]}"; do
        if systemctl cat "$s" >/dev/null 2>&1; then
            sudo systemctl enable --now "$s" 2>/dev/null && ok "Enabled service: $s" || warn "Could not enable: $s"
        fi
    done
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
echo -e "${C_CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C_RESET}"
echo -e "${C_CYAN}  Arch-Hyprland-Dotfiles installer${C_RESET}"
echo -e "${C_CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C_RESET}"

if [ "$NO_PACKAGES" != "true" ]; then
    ensure_aur_helper
    install_packages "pkglist.txt"
    [ "$FULL" = "true" ] && install_packages "pkglist-full.txt"
else
    warn "Skipping package installation (--no-packages)."
fi

info "Installing configs ..."
link_configs

init_wallpapers

if [ "$ENABLE_SERVICES" = "true" ]; then
    info "Enabling services ..."
    enable_services
fi

echo -e "${C_CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C_RESET}"
echo -e "${C_GREEN}✓ Installation complete!${C_RESET}"
echo
echo "Next steps:"
echo "  1. Start the session:  login to a TTY and run  hyprland"
echo "     (or select Hyprland in your display manager)"
echo "  2. Set a wallpaper:     add images in ~/Pictures/Wallpapers/<theme>, press SUPER+W"
echo
echo "Manual / optional extras (not installed by this script):"
echo "  - Dropbox:        install + sign in (autostart runs it)"
echo "  - Spicetify:      enable integrations/spicetify/island-lyrics.js to sync lyrics and the palette"
