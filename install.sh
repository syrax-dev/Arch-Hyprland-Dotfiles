#!/usr/bin/env bash
#
# Arch-Hyprland-Dotfiles installer
# https://github.com/syrax-dev/Arch-Hyprland-Dotfiles
#
# Installs a portable Hyprland and Dynamic Island desktop on Arch Linux.
#
# Usage:
#   git clone https://github.com/syrax-dev/Arch-Hyprland-Dotfiles.git && cd Arch-Hyprland-Dotfiles
#   ./install.sh
#
#   ./install.sh --full            install the complete desktop profile (the default)
#   ./install.sh --core-only       install only the core desktop packages
#   ./install.sh --no-packages     skip package installation, only install configs
#   ./install.sh --services        enable NetworkManager, Bluetooth, and the SwayOSD input backend
#   ./install.sh --dry-run         show planned work without installing anything
#
set -euo pipefail

FULL=true
NO_PACKAGES=false
ENABLE_SERVICES=false
DRY_RUN=false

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
        --core-only)    FULL=false ;;
        --no-packages)  NO_PACKAGES=true ;;
        --services)     ENABLE_SERVICES=true ;;
        --dry-run)      DRY_RUN=true ;;
        -h|--help)      sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d'; exit 0 ;;
        *)              die "Unknown argument: $arg (run ./install.sh --help)" ;;
    esac
done

# ---------------------------------------------------------------------------
# Locate the checked-out files.
# ---------------------------------------------------------------------------
REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="$HOME/.config"
[ -f "$REPO_DIR/pkglist.txt" ] && [ -d "$REPO_DIR/waybar" ] ||
    die "Run install.sh from a complete checkout of the repository."

# ---------------------------------------------------------------------------
# Preflight checks
# ---------------------------------------------------------------------------
[ -n "${SUDO_USER:-}" ] && die "Do not run with sudo. Run as your normal user (you will be prompted for sudo)."
[ "$(id -u)" -eq 0 ]    && die "Do not run as root. Run as your normal user."

if ! grep -qE '^ID="?arch"?$|^ID="?((cachyos|endeavouros|manjaro))"?$|^ID_LIKE="?([^"]* )?arch( |"|$)' /etc/os-release 2>/dev/null; then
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
    local -a packages aur_packages desktop_packages
    mapfile -t packages < <(awk 'NF && $1 !~ /^#/ && $1 != "whitesur-icon-theme" {print $1}' "$REPO_DIR/pkglist.txt")
    mapfile -t aur_packages < <(awk '$1 == "whitesur-icon-theme" {print $1}' "$REPO_DIR/pkglist.txt")
    sudo pacman -Syu --needed "${packages[@]}"
    if "$FULL"; then
        mapfile -t desktop_packages < <(awk 'NF && $1 !~ /^#/ {print $1}' "$REPO_DIR/pkglist-full.txt")
        aur_packages+=("${desktop_packages[@]}")
    fi
    if (( ${#aur_packages[@]} )); then
        ensure_aur_helper
        "$AUR_HELPER" -S --needed "${aur_packages[@]}"
    fi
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
        rsync -a --exclude=__pycache__/ --exclude='/colors/active.css' \
            --exclude='/colors/active.rasi' --exclude='/colors/hyprlock.conf' \
            --exclude='/hyprtoolkit.conf' --exclude='/local.lua' \
            --backup --backup-dir="$backup_dir/$label" "$REPO_DIR/$source/" "$destination/"
    done <<'DIRECTORIES'
hypr @config/hypr hypr
waybar @config/waybar waybar
integrations/rofi @config/rofi rofi
kitty @config/kitty kitty
swayosd @config/swayosd swayosd
integrations/spicetify @config/spicetify/Extensions spicetify
integrations/fontconfig @config/fontconfig/conf.d fontconfig
integrations/bin @local/bin bin
DIRECTORIES

    local pair
    for pair in waybar/colors/default.css:waybar/colors/active.css \
                rofi/colors/default.rasi:rofi/colors/active.rasi \
                hypr/colors/default-hyprlock.conf:hypr/colors/hyprlock.conf \
                kitty/themes/default.conf:kitty/themes/theme.conf \
                kitty/default-transparency.conf:kitty/transparency.conf; do
        source="$CONFIG_DIR/${pair%:*}"
        destination="$CONFIG_DIR/${pair#*:}"
        if [ ! -e "$destination" ]; then
            cp -- "$source" "$destination"
        fi
    done
    if command -v cc >/dev/null && command -v pkg-config >/dev/null &&
        pkg-config --exists gtk+-3.0 gmodule-2.0; then
        local module
        mkdir -p "$HOME/.local/lib" "$CONFIG_DIR/gtk-3.0"
        module="$(mktemp "$HOME/.local/lib/.thunar-island.XXXXXX")"
        if cc -shared -fPIC -O2 -o "$module" "$REPO_DIR/integrations/gtk3/thunar-island.c" \
            $(pkg-config --cflags --libs gtk+-3.0 gmodule-2.0) -lm; then
            rsync -a --backup --backup-dir="$backup_dir/gtk-3.0" \
                "$REPO_DIR"/integrations/gtk3/*.css "$CONFIG_DIR/gtk-3.0/"
            if [ -f "$HOME/.local/lib/thunar-island.so" ]; then
                mkdir -p "$backup_dir/lib"
                cp -p -- "$HOME/.local/lib/thunar-island.so" "$backup_dir/lib/"
            fi
            chmod 755 "$module"
            mv -f -- "$module" "$HOME/.local/lib/thunar-island.so"
        else
            rm -f -- "$module"
            warn "GTK palette module could not be built."
        fi
    fi
    local state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/waybar"
    mkdir -p "$state_dir"
    if [ ! -e "$state_dir/launcher-pins" ]; then
        cp -- "$REPO_DIR/waybar/default-launcher-pins" "$state_dir/launcher-pins"
    fi

    if "$FULL"; then
        local preset_dir="${XDG_DATA_HOME:-$HOME/.local/share}/easyeffects/output"
        mkdir -p "$preset_dir"
        rsync -a --ignore-existing "$REPO_DIR/integrations/easyeffects/" "$preset_dir/"
    fi

    if "$FULL" && command -v /usr/bin/brave >/dev/null; then
        rsync -a --backup --backup-dir="$backup_dir/bin" \
            "$REPO_DIR/integrations/brave/brave" "$HOME/.local/bin/"
        mkdir -p "$HOME/.local/share/applications"
        rsync -a --backup --backup-dir="$backup_dir/applications" \
            "$REPO_DIR/integrations/brave/brave-browser.desktop" "$HOME/.local/share/applications/"
    fi
    local gtk
    for gtk in gtk-3.0 gtk-4.0; do
        if [ -f "$CONFIG_DIR/$gtk/settings.ini" ]; then
            mkdir -p "$backup_dir/$gtk"
            cp -p -- "$CONFIG_DIR/$gtk/settings.ini" "$backup_dir/$gtk/"
        fi
    done
    local -a icon_command=(python3 "$CONFIG_DIR/waybar/desktop_themes.py" --sync-folder-icons)
    if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]; then
        icon_command=(dbus-run-session -- "${icon_command[@]}")
    fi
    if ! "${icon_command[@]}"; then
        warn "Could not activate the WhiteSur icon theme."
    fi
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
        "NetworkManager.service" "bluetooth.service" "swayosd-libinput-backend.service"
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

if "$DRY_RUN"; then
    printf 'Configuration destination: %s\nInstall packages: %s\nFull desktop profile: %s\nEnable network and Bluetooth services: %s\n' \
        "$CONFIG_DIR" "$([ "$NO_PACKAGES" = true ] && echo no || echo yes)" "$FULL" "$ENABLE_SERVICES"
    exit 0
fi

if "$NO_PACKAGES"; then
    warn "Skipping package installation (--no-packages)."
else
    install_packages
fi
command -v rsync >/dev/null || die "Install rsync or run the installer without --no-packages."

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
echo "Finish account and app setup after signing in:"
echo "  - Sign in to Spotify, Dropbox, Discord, and your browsers as needed."
echo "  - See the README for the first-run Spicetify, Discord, and OBS setup."
