-- Main Hyprland configuration (Lua)
-- Sourcing modular configurations

require("modules.env")
require("modules.monitors")
require("modules.general")
require("modules.decorations")
require("modules.animations")
require("modules.input")
require("modules.layouts")
require("modules.misc")
require("modules.workspaces")
require("modules.windowrules")
require("modules.keybindings")
require("modules.autostart")

-- Optional per-device Lua settings live outside the tracked configuration.
local config_home = os.getenv("XDG_CONFIG_HOME") or (os.getenv("HOME") .. "/.config")
local overrides = config_home .. "/hypr/local.lua"
local local_config = io.open(overrides, "r")
if local_config then
    local_config:close()
    dofile(overrides)
end
