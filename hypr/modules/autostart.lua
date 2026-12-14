-- Autostart processes

local autostart_commands = {
    -- Environment & DBus
    "dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP QT_QPA_PLATFORM QT_QPA_PLATFORMTHEME QT_STYLE_OVERRIDE GTK_THEME",
    "gnome-keyring-daemon --start --components=secrets",
    "/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1",

    -- Clipboard
    "wl-paste --type text --watch cliphist store",
    "wl-paste --type image --watch cliphist store",

    -- Wallpaper
    "sh -c 'command -v swww-daemon >/dev/null && exec swww-daemon; exec awww-daemon'",

    -- Tray & Bar
    "nm-applet",
    "blueman-applet",
    os.getenv("HOME") .. "/.config/waybar/launch.sh",

    -- Idle
    "hypridle",

    -- RGB
    "python3 " .. os.getenv("HOME") .. "/.config/waybar/desktop_themes.py --sync-openrgb",

    -- Cloud & Tools
    "dropbox",
    "kdeconnectd",
    "kdeconnect-indicator",
    "swayosd-server",


    -- OmniRoute
    "omniroute",
}

hl.on("hyprland.start", function()
    for _, cmd in ipairs(autostart_commands) do
        local executable = cmd:match("^%S+")
        local found = os.execute("command -v " .. string.format("%q", executable) .. " >/dev/null 2>&1")
        if found == true or found == 0 then
            hl.exec_cmd(cmd)
        end
    end
end)
