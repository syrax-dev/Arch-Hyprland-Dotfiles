-- Window decorations

hl.config({
    decoration = {
        rounding = 10,

        active_opacity = 1.0,
        inactive_opacity = 1.0,
        fullscreen_opacity = 1.0,

        dim_inactive = false,
        dim_strength = 0.05,
        dim_special = 0.5,

        shadow = {
            enabled = false,
            range = 20,
            render_power = 3,
            color = "rgba(000000aa)",
            offset = "0 0",
            scale = 1.0,
        },

        blur = {
            enabled = true,
            size = 7,
            passes = 3,
            new_optimizations = true,
            xray = true,
            ignore_opacity = true,
            noise = 0.02,
            contrast = 1.0,
            brightness = 1.0,
            vibrancy = 0.1696,
            vibrancy_darkness = 0.0,
            special = false,
            popups = true,
            popups_ignorealpha = 0.2,
        },
    }
})

local config_home = os.getenv("XDG_CONFIG_HOME") or (os.getenv("HOME") .. "/.config")
local transparency_enabled = io.open(config_home .. "/hypr/transparency-enabled", "r")
if transparency_enabled then
    transparency_enabled:close()
end

local island_glass = io.open(config_home .. "/hypr/island-transparency-enabled", "r")
if island_glass then
    island_glass:close()
end

hl.layer_rule({
    name = "island-wallpaper-glass",
    enabled = island_glass ~= nil,
    match = { namespace = "^waybar-island$" },
    blur = true,
    -- Keep this just below the glass fill alpha to exclude antialiased edges.
    ignore_alpha = 0.33,
    xray = false,
})

hl.layer_rule({
    name = "swayosd-wallpaper-glass",
    enabled = island_glass ~= nil,
    match = { namespace = "^swayosd$" },
    blur = true,
    ignore_alpha = 0.33,
    xray = false,
})

hl.layer_rule({
    name = "rofi-glass-backdrop",
    enabled = transparency_enabled ~= nil,
    match = { namespace = "^rofi$" },
    blur = true,
    ignore_alpha = 0.85,
    xray = false,
})

-- The fullscreen power menu blurs its dimmed backdrop in either mode.
return hl.layer_rule({
    name = "power-menu-backdrop",
    enabled = false,
    match = { namespace = "^rofi$" },
    blur = true,
    ignore_alpha = 0.05,
    xray = false,
})
