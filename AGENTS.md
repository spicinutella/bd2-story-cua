# Agent Instructions for `bd2-story-cua`

When the user asks to deploy, configure, adapt, troubleshoot, or run **BD2 Story CUA** (Brown Dust 2 Vision-LLM Computer-Use Agent) on their machine, read and follow the bundled Agent Skill at:

- [`skills/bd2-story-cua/SKILL.md`](./skills/bd2-story-cua/SKILL.md)

Key rules:
1. Run `python3 skills/bd2-story-cua/scripts/detect_env.py` first to adapt the VLM backend and MaaFramework controller to the user's actual hardware.
2. Never commit `.env`, `runs/`, API keys, or hardcoded user home paths.
3. Always run unit tests, `main.py --check`, and `main.py --dry-run --max-steps 3` (with visual crosshair inspection) before sending live clicks to the game.
4. After a hotfix passes those checks, the agent owns the handoff. Identify the active gameplay run, create its `runs/<run>/reload.request`, and verify the replacement process writes new gameplay steps in the same terminal. A new run begins from the current game screen. Keep the user's launch flags and any remaining step budget. A defeat, purchase, or other manual gameplay pause still requires the player's input. Respect an intentional stop.
