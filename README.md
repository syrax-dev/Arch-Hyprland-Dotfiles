# Arch Hyprland Dotfiles

A configurable Arch Linux desktop built around Hyprland, Waybar, and a GTK 3 Dynamic Island. The repository contains desktop configuration and integration code. Review the monitor layout, keybindings, and optional app dependencies before using it on another machine.

## What’s included

- **Dynamic Island** — a compact clock and media notch that expands into playback controls, quick settings, and a notification inbox. Timed lyrics follow playback when available, with the track title as the fallback.
- **Launcher and file vault** — favorite apps can be reordered by dragging. Drag files onto the notch to open the vault, then drag them out when needed. The vault stores file paths, so the original files stay in place.
- **Themes and transparency** — named palettes drive Waybar and the Island. App transparency and Island transparency have separate controls. Optional integrations extend the palette to other desktop apps.
- **Desktop essentials** — Hyprland workspace rules and shortcuts, a minimal Waybar spacer with an optional classic layout, Rofi menus, Kitty, SwayOSD, and related app configuration.

## Install on Arch Linux

Use a Hyprland release that supports the Lua configuration in [`hypr/`](hypr/). Review the [installer](install.sh), the [core package list](pkglist.txt), and your existing configuration before running the following commands. The installer copies the modern Hyprland, Waybar, and Rofi configuration and backs up files it replaces. Other app configuration directories in the repo can be applied individually. Use yay or paru to install packages.

```sh
git clone https://github.com/syrax-dev/Arch-Hyprland-Dotfiles.git
cd Arch-Hyprland-Dotfiles
./install.sh
```

- `--no-packages` applies the configuration with your existing packages.
- `--full` adds the optional desktop integrations in [`pkglist-full.txt`](pkglist-full.txt).
- `--services` enables system services used by the broader desktop setup. Review the installer before enabling it.

The Island can also be installed on its own in an existing Hyprland session. The following commands assume `~/.config` and preserve existing files. If you already use Waybar, review and merge the supplied files before launching.

```sh
mkdir -p ~/.config/waybar
cp -an waybar/. ~/.config/waybar/
cp -n waybar/colors/default.css ~/.config/waybar/colors/active.css
~/.config/waybar/launch.sh --dynamic
```

## Required apps and packages

Start with a working Hyprland session. The packages below cover the Island and both Waybar layouts on Arch. The full dotfiles installer uses the [core package list](pkglist.txt) for the desktop and adds [optional integrations](pkglist-full.txt) with `--full`. Choose the kernel, GPU drivers, and bootloader for your own system.

```sh
sudo pacman -S --needed hyprland waybar python python-gobject python-cairo \
  gtk3 gtk-layer-shell libsoup3 libdbusmenu-gtk3 libnotify \
  playerctl iproute2 ttf-jetbrains-mono-nerd
```

- **Window and UI runtime** — `hyprland` provides the Wayland compositor, `waybar` runs the bar, and `gtk3` plus `gtk-layer-shell` provide the Island window. `python-gobject` exposes GTK and GLib to Python, while `python-cairo` handles custom drawing. The Island imports `libsoup3` and `libdbusmenu-gtk3` on startup for its OBS client and tray.
- **Bar and desktop tools** — `playerctl` connects to MPRIS media players, `iproute2` supplies `ip` for network-speed reporting, and `libnotify` supplies `notify-send` for Island alerts. `ttf-jetbrains-mono-nerd` supplies the bar’s icon glyphs.

### Packages by feature

- **Sound and microphone** — `pipewire`, `wireplumber`, `pipewire-pulse`, and `libpulse`. The UI calls `wpctl` for volume and mute and `pactl` for device selection. Install `pavucontrol` for the Waybar mixer shortcut. Install `easyeffects` if you use the audio preset page, which reads your local presets.
- **Wi-Fi and Bluetooth** — `networkmanager` provides `nmcli`. `bluez` and `bluez-utils` provide the Bluetooth service and `bluetoothctl`. Start the corresponding system services for the pages you use.
- **Launcher, clipboard, and file opening** — `wl-clipboard` provides clipboard access for the emoji and clipboard pickers. `cliphist` provides local clipboard history and needs a session watcher to populate it. `xdg-utils` supplies `xdg-open` for opening the wallpaper directory in your file manager.
- **Power menu, lock screen, and volume overlay** — install `rofi` for the power and transparency menus, `hyprlock` for the lock action, and `swayosd` for the optional volume and brightness overlay.
- **Wallpaper transitions** — the helper supports Arch’s `awww` package and existing `swww` installations.
- **App integrations** — install only the apps you plan to connect. OBS controls require `obs-studio` with its local WebSocket server enabled. Spotify integration requires the Spotify desktop app and Spicetify. Discord themes require a Vencord-enabled client. Install Thunar, Brave, Zen, OpenRGB, or the supported editors separately if you use their optional theme integrations.
- **Native modules** — install `gcc`, `pkgconf`, and `glib2-devel` for the optional GTK and Waybar modules. The build uses the GTK 3 and Pango headers supplied by `gtk3` and `pango`.

Package references are available in the Arch Linux listings for the [Waybar runtime](https://archlinux.org/packages/extra/x86_64/waybar/), [GTK Layer Shell](https://archlinux.org/packages/extra/x86_64/gtk-layer-shell/), and [Python GObject bindings](https://archlinux.org/packages/extra/x86_64/python-gobject/).

## Using the desktop

- The launcher starts the modern minimal layout on a fresh install. It restores a saved selection on later runs. Pass `--dynamic` to select the modern layout explicitly or `--default` to use the classic bar. From the classic bar, right-click the caffeine icon to switch back.
- A full install already loads the gesture handler and appearance rules. When merging the Island into another Hyprland setup, load the [Island input module](hypr/modules/island-input.lua) through Hyprland for notch gestures. Review the [layer rules](hypr/modules/decorations.lua) for Island blur and the Rofi power menu, then merge the relevant rules into your configuration.
- The Island notification service claims `org.freedesktop.Notifications`. If you use the Island inbox, configure the session so it starts in place of another notification daemon such as SwayNC.
- Review [`hypr/modules/`](hypr/modules/) for the window rules, hardware settings, and shortcuts that apply to your checkout.

## Optional integrations

- **Rofi menus** — merge [`integrations/rofi/`](integrations/rofi/) into `~/.config/rofi/`. Copy its `colors/default.rasi` to `colors/active.rasi` for the starting palette. The power menu expects the Hyprland decorations module to return the `power-menu-backdrop` rule.
- **Wallpaper picker** — install [`wallpaper-switcher.sh`](integrations/bin/wallpaper-switcher.sh) in `~/.local/bin/`. Put your images in `~/Pictures/Wallpapers/<theme>`. The script supports `awww` and `swww` for transitions.
- **Spotify lyrics and theme** — install and enable [`island-lyrics.js`](integrations/spicetify/island-lyrics.js) as a Spicetify extension. It connects to the Island’s loopback bridge on port `41739`. The generic synchronized lyrics lookup is also available through LRCLIB.
- **Brave and Zen** — [the Brave wrapper](integrations/brave/brave) belongs in `~/.local/bin/`. Put that directory ahead of `/usr/bin` in your launcher’s path if you use the supplied desktop entry. Brave applies the palette at cold start and Zen loads the profile stylesheet at startup.
- **Thunar and GTK dialogs** — see [the GTK module and styles](integrations/gtk3/). Install the CSS in `~/.config/gtk-3.0/`, build the module with GTK 3 and GModule development files, and set `GTK3_MODULES` to its installed path. WhiteSur Dark is a separate icon theme.
- **App palettes** — [`desktop_themes.py`](waybar/desktop_themes.py) coordinates optional palette updates for editors, Kitty, SwayOSD, KDE, Vencord, Obsidian, and OpenRGB. Configure `OBSIDIAN_SNIPPET` for your vault. OpenRGB needs your own hardware profile. Vencord can load the upstream Catppuccin stylesheet or a local copy at `~/.config/Vencord/themes/IslandBase.theme.css`.

## Development

- [`waybar/island.py`](waybar/island.py) owns the layer-shell window, notch modes, expanded panels, and animations. [`waybar/island.css`](waybar/island.css) styles its GTK widgets.
- [`waybar/launch.sh`](waybar/launch.sh) selects [`config.jsonc`](waybar/config.jsonc) or [`dynamic.jsonc`](waybar/dynamic.jsonc), starts Waybar, and manages the Island processes.
- [`waybar/notifications.py`](waybar/notifications.py), [`island_launcher.py`](waybar/island_launcher.py), [`island_vault.py`](waybar/island_vault.py), and [`media_library.py`](waybar/media_library.py) contain feature-specific logic.
- [`desktop_themes.py`](waybar/desktop_themes.py) defines the named palettes and coordinates propagation. [`colors/default.css`](waybar/colors/default.css) seeds the generated `active.css`.
- The launcher builds [the text-gradient GTK module](waybar/scripts/text-gradient.c) when a compiler, pkg-config, and GTK/Pango development files are installed. [The compatibility wrapper](integrations/waybar-compat/) is optional for Waybar builds that still need legacy Hyprland dispatch translation.

Before submitting a change, check Python and shell syntax and exercise the affected behavior in Hyprland. For UI changes, include a screenshot or a short recording showing the affected state. For launcher, gesture, or theme changes, test both Waybar layouts and a restart.

```sh
python -m compileall -q waybar
bash -n waybar/launch.sh
git diff --check
```

If startup fails, look under `$XDG_RUNTIME_DIR/waybar/` for `waybar.log`, `island.log`, `inbox.log`, and `gradient-build.log`. User state such as favorites, saved file paths, and inbox history lives under `${XDG_STATE_HOME:-$HOME/.local/state}/waybar/`. Keep local app profiles, credentials, hardware state, and generated output out of contributions.
