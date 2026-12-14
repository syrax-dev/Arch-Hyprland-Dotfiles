-- Environment variables

-- User local bin in PATH
local local_bin = os.getenv("HOME") .. "/.local/bin"
local current_path = os.getenv("PATH") or "/usr/local/bin:/usr/bin"
if not string.find(current_path, local_bin, 1, true) then
    hl.env("PATH", local_bin .. ":" .. current_path)
end

-- Wayland
hl.env("XDG_SESSION_TYPE", "wayland")
hl.env("XDG_CURRENT_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_DESKTOP", "Hyprland")

-- Use the optional theme and palette module when installed.
local function exists(path)
    local file = io.open(path, "r")
    if not file then return false end
    file:close()
    return true
end

local theme = "catppuccin-mocha-mauve-standard+default"
if exists("/usr/share/themes/" .. theme .. "/gtk-3.0/gtk.css") then
    hl.env("GTK_THEME", theme)
else
    hl.env("GTK_THEME", "Adwaita:dark")
end

local gtk_module = os.getenv("HOME") .. "/.local/lib/thunar-island.so"
if exists(gtk_module) then
    hl.env("GTK3_MODULES", gtk_module)
end
local cursor = "/usr/share/icons/Bibata-Modern-Ice/index.theme"
if exists(cursor) then
    hl.env("XCURSOR_THEME", "Bibata-Modern-Ice")
end

-- Qt
hl.env("QT_QPA_PLATFORM", "wayland")
hl.env("QT_QPA_PLATFORMTHEME", "gtk3")
hl.env("QT_STYLE_OVERRIDE", "Fusion")

-- Firefox
hl.env("MOZ_ENABLE_WAYLAND", "1")
