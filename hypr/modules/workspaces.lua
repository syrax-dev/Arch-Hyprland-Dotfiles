-- Workspace rules

-- Persistent workspaces
for id = 1, 9 do
    hl.workspace_rule({ workspace = tostring(id), persistent = true })
end

-- Special workspace
hl.workspace_rule({
    workspace   = "special:magic",
    gaps_out    = 20,
    gaps_in     = 10,
    border_size = 0,
    decorate    = true,
})
