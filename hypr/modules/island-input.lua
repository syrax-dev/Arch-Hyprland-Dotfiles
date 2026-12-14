-- Route Super scrolling to the open Island within its input bounds.
local runtime = os.getenv("XDG_RUNTIME_DIR") .. "/waybar/"
local workspace_scroll = os.getenv("HOME") .. "/.config/waybar/scripts/scroll-occupied-workspaces.py"

local function inside(x, y)
    local file = io.open(runtime .. "island-bounds")
    if not file then return false end
    local left, top, width, height = file:read("*n", "*n", "*n", "*n")
    file:close()
    if height and x >= left and x < left + width and y >= top and y < top + height then
        return y - top
    end
    return nil
end

local function send(direction)
    local file = io.open(runtime .. "island-gestures", "a")
    if file then
        file:write(direction, "\n")
        file:close()
    end
end

local function wheel(direction, fallback)
    return function()
        local cursor = hl.get_cursor_pos()
        local offset = inside(cursor.x, cursor.y)
        if offset then
            if offset < 42 and (direction == "up" or direction == "down") then
                send(direction == "up" and "left" or "right")
            else
                send(direction)
            end
        elseif fallback then
            hl.dispatch(hl.dsp.exec_cmd(workspace_scroll .. " " .. fallback))
        end
    end
end

hl.bind("SUPER + mouse_up", wheel("up", "previous"))
hl.bind("SUPER + mouse_down", wheel("down", "next"))
hl.bind("SUPER + mouse_left", wheel("left"))
hl.bind("SUPER + mouse_right", wheel("right"))
hl.bind("SUPER + SHIFT + mouse_up", wheel("left"))
hl.bind("SUPER + SHIFT + mouse_down", wheel("right"))
