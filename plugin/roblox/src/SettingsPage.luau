--!strict
-- The dock's Settings page (as Godot's ui/settings_page.gd): its header (Settings, Back to runs), then at most 640 px
-- wide: the Account plate (the local agent: the keys saved on this computer, the agent service's line, Rerun setup),
-- this place's runs and their bills, Run data (kept on this computer), Bug
-- detectors, the Research agent, the Design brief, Instructions for Autopilot, Show Policy Log, and Autopilot in Claude
-- Code & Codex (the commands that set it up).
-- Uninstall isn't here: a Roblox plugin can't run programs, and the agent service takes no such request.
local M = require(script.Parent.RunModel)
local Settings = require(script.Parent.Settings)
local T = require(script.Parent.Theme)

local C = T.C

local SettingsPage = {}

local MAX_WIDTH = 640
local DETECTORS = "During gameplay, Autopilot watches for potential bugs and reports them. You can enable/disable this "
	.. "per-project."
-- (under the Bug detectors switch, and the status line when it is flipped: an agent service that can't turn them off)
local DETECTORS_OLDER = "The agent service in use is older than this plugin and can't turn them off."
local ASSISTANTS_TITLE = "Autopilot in Claude Code & Codex"
local ASSISTANTS_INTRO = "One-time CLI setup to run Autopilot through Claude Code or Codex using your Claude or "
	.. "ChatGPT subscriptions, respectively."
local ASSISTANTS_COMMANDS = { "autopilot connect claude", "autopilot connect codex" }
local BRIEF_TEXT = "How the game is meant to work: its design, the rules players are told (e.g. “the player has three "
	.. "lives; each coin is worth 10 points”). Explorations report what differs from it as a bug. Sent with every run."
local INSTRUCTIONS_TEXT = "How to play this game: pitfalls to avoid, the steps needed to do basic things. Autopilot's "
	.. "agent runs (verify, goal, explore) follow them; play, run and regress don't. Autopilot never edits them. Kept "
	.. "for this project by the agent service (its workflows/all.md); saved when you leave the box."
-- (under the box: an agent service older than this plugin, which can't read or save them)
-- (under the box: not connected; and typed, not saved yet)
local INSTRUCTIONS_AWAY = "Connect to the agent service to edit these instructions."
local INSTRUCTIONS_UNSAVED = "Not saved yet: leave the box to save."
local INSTRUCTIONS_OLDER = "Update Autopilot to edit these instructions here: the agent service in use is older than "
	.. "this plugin."
local POLICY_TEXT = "The Policy log tab: every step the agent took in the game (the action it chose, how likely each "
	.. "was, what changed). Asked of the agent service at once."
local RESEARCH = "Enabling the research agent allows Autopilot to achieve more difficult goals with fewer attempts, "
	.. "but at a higher cost."
local AGENT_NAMES = { claude = "Claude Code", codex = "Codex", opencode = "OpenCode" }
local LLM_NAMES = { anthropic = "Anthropic", openai = "OpenAI", opencode = "OpenCode Zen", openrouter = "OpenRouter",
	deepseek = "DeepSeek", google = "Gemini" }

SettingsPage.AGENT_NAMES = AGENT_NAMES
SettingsPage.LLM_NAMES = LLM_NAMES

-- 8000 as "8,000"
local function commas(n: number): string
	local s = tostring(math.floor(n))
	while true do
		local k
		s, k = string.gsub(s, "^(%d+)(%d%d%d)", "%1,%2")
		if k == 0 then
			return s
		end
	end
end

-- A setting's plate: its title (mono caps), what it does, then the control that changes it.
local function settingCard(parent: Instance, title: string, subtitle: string): Frame
	local v = T.plate(parent, { gap = 6, name = title })
	T.label(v, title, "caps", { wrap = false })
	T.label(v, subtitle, "small")
	local gap = Instance.new("Frame")
	gap.BackgroundTransparency = 1
	gap.Size = UDim2.new(1, 0, 0, 2)
	gap.LayoutOrder = T.nextOrder()
	gap.Parent = v
	return v
end

-- A button that changes the account: not while a run is going (it would lose its connection).
local function whileIdle(d: any, b: TextButton)
	if d.active ~= nil or d.mirror then -- (the mirror of a playtest: once it stops)
		T.disable(b, true)
	end
end

local function rerun(d: any, parent: Instance, variant: string)
	local b = T.button(parent, "Rerun setup", variant, function()
		d:openSetup()
	end, true)
	whileIdle(d, b)
end

-- The agent service's line under the account: a status dot, its state and its address.
local function serviceLine(d: any, v: Instance)
	local ed = d.editor
	local row = T.row(v, 8, true)
	if ed:connected() then
		T.dot(row, C.success)
		T.label(row, "Agent service: running", "small", { wrap = false })
		T.label(row, tostring(ed.link.url), "monoDim", { wrap = false })
	else
		T.dot(row, C.muted)
		T.label(row, "Agent service: run " .. d.SERVE_COMMAND .. " in a terminal", "small", { wrap = false,
			color = C.muted })
	end
end

local function accountCard(d: any, parent: Instance)
	local ed = d.editor
	local acc = ed.account or {}
	local v = T.plate(parent, { border = C.rule, name = "Account" })
	local head = T.row(v, 8, true)
	T.label(head, "Account", "caps", { wrap = false })
	T.tag(head, "Local", "mut")
	T.label(v, "Local agent", "title")
	local keys = if type(acc.keys) == "table" then acc.keys else {}
	if type(keys.llm) == "string" then
		local agent = tostring(acc.coding_agent or "opencode")
		local provider = tostring(acc.llm_provider or "anthropic")
		T.label(v, string.format("Saved on this computer: %s (%s) %s", AGENT_NAMES[agent] or agent,
			LLM_NAMES[provider] or provider, keys.llm), "mono")
	end
	serviceLine(d, v)
	-- (the buttons under a rule)
	local foot = T.col(v, 10)
	T.rule(foot)
	local buttons = T.row(foot, 6, true)
	rerun(d, buttons, "default")
end

-- This place's runs: "This project · N runs", what Aura billed for them, then each run, newest first.
local function runsList(d: any, parent: Instance)
	local with = {}
	for _, r in ipairs(d.runs) do
		if (type(r.usage) == "table" and #r.usage > 0) or M.billed(r.bill) >= 0 then
			table.insert(with, r)
		end
	end
	if #with == 0 then
		local e = T.plate(parent, { gap = 6, name = "Runs" })
		T.label(e, "This project", "caps", { wrap = false })
		T.label(e, "No usage yet.", "dim")
		return
	end
	local p = T.plate(parent, { pad = { 0, 0, 0, 0 }, gap = 0, name = "Runs" })
	local head = T.row(p, 10)
	T.pad(head, 14, 9, 14, 9)
	T.label(head, string.format("This project · %d run%s", #with, if #with == 1 then "" else "s"), "caps",
		{ wrap = false, fill = true })
	local total, n = 0, 0
	for _, r in ipairs(with) do
		local b = M.billed(r.bill)
		if b >= 0 then
			total += b
			n += 1
		end
	end
	if n > 0 then
		T.label(head, "Billed by Aura", "body", { wrap = false, size = 12, color = C.text })
		T.label(head, M.money(total), "mono", { wrap = false, size = 12, color = C.text })
	end
	T.rule(p)
	local body = T.col(p, 0)
	T.pad(body, 8, 4, 8, 8)
	local function gridRow(a: string, b: string, c: string, title: boolean, billedNow: boolean?)
		local h = T.row(body, 8)
		T.pad(h, 8, if title then 6 else 7, 8, if title then 6 else 7)
		local style = if title then "caps" else "mono"
		local l1 = T.label(h, a, style, { wrap = false, truncate = true })
		l1.Size = UDim2.fromOffset(100, 16)
		local l2 = T.label(h, b, if title then "caps" else "body", { wrap = false, fill = true, size = if title then nil
			else 13, color = if title then nil else C.text })
		local _ = l2
		local l3 = T.label(h, c, style, { wrap = false, truncate = true, align = "right",
			color = if title then nil elseif billedNow then C.text else C.muted })
		l3.Size = UDim2.fromOffset(90, 16)
	end
	gridRow("Time", "Prompt", "Billed", true)
	for _, r in ipairs(with) do
		local b = M.billed(r.bill)
		gridRow(M.when(r.started), r:shownPrompt(), if b >= 0 then M.money(b) else "—", false, b >= 0)
	end
end

function SettingsPage.render(d: any, frame: Frame)
	if T.focused and T.focused:IsDescendantOf(frame) then
		-- (built again once the box is left)
		if not d.settingsDirty then
			d.settingsDirty = true
			local box = T.focused :: TextBox
			box.FocusLost:Once(function()
				task.defer(function()
					if d.settingsDirty and d.page == "settings" then
						SettingsPage.render(d, frame)
					end
				end)
			end)
		end
		return
	end
	d.settingsDirty = false
	local keep = if frame:FindFirstChild("Scroll") then (frame:FindFirstChild("Scroll") :: ScrollingFrame).CanvasPosition
		else nil
	T.clear(frame)
	if frame:FindFirstChildOfClass("UIListLayout") == nil then
		T.list(frame, 0)
	end
	local _, hi = T.bar(frame, { pad = { 16, 12, 16, 12 }, horizontal = true, name = "Head" })
	T.label(hi, "Settings", "title", { wrap = false, fill = true })
	T.button(hi, "Back to runs", "quiet", function()
		d.settingsOpen = false
		d:render()
	end, true)
	local sc = T.scroll(frame, "Scroll")
	sc.Size = UDim2.new(1, 0, 0, 0)
	T.fill(sc)
	T.list(sc, 0)
	local v = T.column(sc, MAX_WIDTH, { 20, 18, 20, 18 }, 12)
	accountCard(d, v)
	runsList(d, v)
	local share = settingCard(v, "Run data", "Run recordings and memories stay on this computer.")
	T.label(share, "Data sharing off", "body")
	-- Research agent: the hello's `research`, once flipped (until then the switch shows the agent service's own
	-- default, on)
	local chosen = Settings.get(d.plugin, "research")
	local research = if type(chosen) == "boolean" then chosen else true
	local rc = settingCard(v, "Research agent", RESEARCH .. " Applies from the next run.")
	T.switch(rc, research, "Research agent on", "Research agent off", function()
		Settings.set(d.plugin, "research", not research)
		d.editor:helloChanged()
		research = not research
	end, { disabled = d.mirror })
	-- Bug detectors: this project's (memory_state's "detectors", sent as {"type": "detectors"}); as last told, and not
	-- changed, while not connected. Connected to an agent service older than this plugin, which can't turn them off
	-- (its welcome's features without "detectors"): on (it runs them) and not changed, a line under it saying why.
	-- (After Research agent, as in the other plugins.)
	local dc = settingCard(v, "Bug detectors", DETECTORS)
	local fixedOn = d.editor:detectorsFixedOn()
	T.switch(dc, fixedOn or d.editor.detectors ~= false, "Bug detectors on", "Bug detectors off", function(on)
		if d.editor:detectorsFixedOn() then
			d.editor:status(DETECTORS_OLDER)
		elseif d.editor:setDetectors(on) then
			return
		end
		SettingsPage.render(d, frame) -- (not sent: the switch shows the setting as it is)
	end, { disabled = d.mirror or not d.editor:connected() or fixedOn })
	if fixedOn then
		T.label(dc, DETECTORS_OLDER, "small")
	end
	-- Design brief: sent with every run the dock starts (the start's `design_brief`)
	local bc = settingCard(v, "Design brief", BRIEF_TEXT)
	local brief = T.input(bc, { multiline = true, height = 84, name = "DesignBrief", placeholder = "Optional",
		text = Settings.get(d.plugin, "design_brief") or "" })
	brief.TextEditable = not d.mirror
	brief:GetPropertyChangedSignal("Text"):Connect(function()
		Settings.set(d.plugin, "design_brief", brief.Text)
	end)
	-- Instructions for Autopilot: this project's workflows/all.md, read and saved through the agent service (an
	-- `instructions` frame; read again when the page opens), saved when the box is left if its words changed. What was
	-- typed and not saved stays in the box (a refused save too, with why). Not connected, or not read yet: as last
	-- read, not editable. Connected to an agent service older than this plugin (its welcome's features without
	-- "instructions"): not editable, a line under it saying to update Autopilot.
	local ed = d.editor
	local told = ed.instructions
	local older = ed:instructionsOlder()
	local ic = settingCard(v, "Instructions for Autopilot", INSTRUCTIONS_TEXT)
	local box = T.input(ic, { multiline = true, height = 120, name = "AutopilotInstructions", placeholder = "Optional",
		text = ed.instructionsDraft or told.text })
	box.TextEditable = not d.mirror and ed:connected() and not older and told.known
	local count = T.label(ic, "", "small")
	local function counted()
		count.Text = commas(utf8.len(box.Text) or #box.Text) .. " / " .. commas(told.limit) .. " characters"
	end
	counted()
	box:GetPropertyChangedSignal("Text"):Connect(function()
		counted()
		if box.TextEditable then
			ed:typedInstructions(box.Text)
		end
	end)
	box.FocusLost:Connect(function()
		if box.TextEditable then
			ed:setInstructions(box.Text)
		end
	end)
	if older then
		T.label(ic, INSTRUCTIONS_OLDER, "small")
	elseif not ed:connected() then
		T.label(ic, INSTRUCTIONS_AWAY, "small")
	elseif told.message then
		T.label(ic, "Not saved: " .. told.message, "small")
	elseif ed.instructionsDraft ~= nil then
		T.label(ic, INSTRUCTIONS_UNSAVED, "small")
	elseif told.path ~= "" then
		T.label(ic, "Saved in " .. told.path, "small")
	end
	-- Show Policy Log: the Policy log tab, and the hello's `inspect`
	local policy = Settings.get(d.plugin, "show_policy_log") ~= false
	local pc = settingCard(v, "Show Policy Log", POLICY_TEXT)
	T.switch(pc, policy, "Policy log shown", "Policy log hidden", function()
		Settings.set(d.plugin, "show_policy_log", not policy)
		d.editor:helloChanged()
		policy = not policy
	end, { disabled = d.mirror })
	-- Autopilot in Claude Code & Codex: the commands that set it up (to select and copy)
	local ac = settingCard(v, ASSISTANTS_TITLE, ASSISTANTS_INTRO)
	for _, command in ipairs(ASSISTANTS_COMMANDS) do
		local s = T.selectable(ac, command, { height = 28, color = C.text })
		local _ = s
	end
	if keep then
		task.defer(function()
			sc.CanvasPosition = keep
		end)
	end
end

return SettingsPage
