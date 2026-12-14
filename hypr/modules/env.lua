-- Environment variables

-- User local bin in PATH
local local_bin = os.getenv("HOME") .. "/.local/bin"
local current_path = os.getenv("PATH") or "/usr/local/bin:/usr/bin"
if not string.find(current_path, local_bin, 1, true) then
    hl.env("PATH", local_bin .. ":" .. current_path)
end

-- Nvidia
hl.env("LIBVA_DRIVER_NAME", "nvidia")
hl.env("__GLX_VENDOR_LIBRARY_NAME", "nvidia")
hl.env("NVD_BACKEND", "direct")
hl.env("GBM_BACKEND", "nvidia-drm")
hl.env("__GL_GSYNC_ALLOWED", "1")
hl.env("__GL_VRR_ALLOWED", "1")
hl.env("WLR_NO_HARDWARE_CURSORS", "1")

-- Wayland
hl.env("XDG_SESSION_TYPE", "wayland")
hl.env("XDG_CURRENT_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_DESKTOP", "Hyprland")

-- GTK Theme
hl.env("GTK_THEME", "catppuccin-mocha-mauve-standard+default")
hl.env("GTK3_MODULES", os.getenv("HOME") .. "/.local/lib/thunar-island.so")
hl.env("XCURSOR_THEME", "Bibata-Modern-Ice")

-- Qt
hl.env("QT_QPA_PLATFORM", "wayland")
hl.env("QT_QPA_PLATFORMTHEME", "gtk3")
hl.env("QT_STYLE_OVERRIDE", "Fusion")

-- Firefox
hl.env("MOZ_ENABLE_WAYLAND", "1")
