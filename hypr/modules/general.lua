-- General window and workspace settings
local colors = require("colors.catppuccin")
local config_home = os.getenv("XDG_CONFIG_HOME") or (os.getenv("HOME") .. "/.config")
local palette = io.open(config_home .. "/waybar/colors/active.css", "r")
local border_gradient = { colors = { colors.lavender, "rgb(b4befe)" }, angle = 0 }
if palette then
    local css = palette:read("*a")
    palette:close()
    local accent = css:match("@define%-color mauve #(%x%x%x%x%x%x);")
    local highlight = css:match("@define%-color lavender #(%x%x%x%x%x%x);")
    if accent and highlight then
        border_gradient.colors = { "#" .. accent, "#" .. highlight }
    end
end

hl.config({
    general = {
        gaps_in = 2,
        gaps_out = 3,
        border_size = 0,

        col = {
            active_border = border_gradient,
            inactive_border = border_gradient,
        },

        layout = "dwindle",
        allow_tearing = false,

        resize_on_border = true,
        extend_border_grab_area = 15,
        hover_icon_on_border = true,

        no_focus_fallback = false,
    }
})
