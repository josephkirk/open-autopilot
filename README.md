# Open Autopilot

Autopilot is a continually learning real-time general playtesting system. Autopilot learns your game, explores your levels, and improves its gameplay run after run.

This project is a fork of [ramenvr/autopilot](https://github.com/ramenvr/autopilot). It replaces the hosted decision model with [Imajev](https://github.com/mohit67890/imajev) running locally, and supports local Codex and Claude Code agent sessions.

## Local setup

This checkout uses the locally hosted Imajev decision model and does not require a hosted decision-model account or API key. The original downloadable releases are separate builds; use this checkout to pick up these changes.

1. Install Python 3.12 and `uv`, then run `uv venv --python 3.12` and `uv pip install --python .venv/Scripts/python.exe -e '.[dev,codex]'` from this folder on Windows.
2. Follow [the local Imajev setup](docs/local-imajev.md) to download the model from Hugging Face and start its server on port 18765.
3. Add the plugin from `plugin/unreal/Autopilot` to your Unreal project's `Plugins/` folder and build it. The other engine plugins are under `plugin/`.
4. In this checkout, run `.venv/Scripts/autopilot.exe serve` and connect the editor's Autopilot plugin.
5. Run `.venv/Scripts/autopilot.exe connect codex` or `.venv/Scripts/autopilot.exe connect claude` to register its MCP tools with your local coding agent. Start a new agent session and ask it to use Autopilot.

Run recordings and Autopilot memory stay on this computer. A coding agent can still send the information it reads to its own model provider, according to that agent's configuration.

## Things to Know

An Autopilot prompt is one of 4 types:

- **Exploration**, e.g. "Explore the crafting system in Lvl_Main."
- **Testing**, e.g. "Go through the currently open level and tell me everything that looks wrong."
- **Verification**, e.g. "Verify that the tree shakes when you hit it with an axe."
- **Goal**, "Kill the boss while keeping your health above 20% of its maximum value."

For every prompt, Autopilot will automatically launch a PIE window and start reading your project's source code, probe PIE, and start playing according to your prompt. Autopilot plays by using an LLM coding agent to craft harnesses for a decision model according to what it knows about your game, and requests decisions (action choices) from the decision model during gameplay. Once Autopilot is done, the PIE window will close automatically, and Autopilot generates a report for you.

Your first few runs allow Autopilot to learn about your game as it gradually populates its memory. Expect some suboptimal behavior for the first few harness attempts. **Autopilot visibly improves the more it plays your game**, and later harness attempts and runs both take a shorter time to complete a given task, as well as exhibit more intelligent behavior (e.g. faster dodging, equipping better weapons, playing smarter strategies, better aiming).

## Uninstallation

To do a clean uninstall of Autopilot, do the following steps:

1. In Autopilot, go to **Settings** and click **Uninstall**. By default, Autopilot keeps your project's memories; you can choose to delete memories instead (this is a destructive action).
2. Remove the plugin from each project:
   - **Unreal**: Close the editor and delete `Plugins/Autopilot/`.
   - **Unity**: Remove the Autopilot package in the Package Manager.
   - **Godot**: Disable Autopilot in **Project > Project Settings > Plugins**, then delete `addons/autopilot/`.
   - **Roblox Studio**: Delete `Autopilot.rbxmx` from your Roblox Studio Plugins folder.

## Contributing

Contributions are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to set up a development environment, run the tests, and add support for a new engine. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

[Apache License 2.0](LICENSE). The plugins bundle fonts under the SIL Open Font License; see each font's `OFL` file.
