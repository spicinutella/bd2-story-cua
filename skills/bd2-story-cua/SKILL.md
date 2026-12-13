---
name: bd2-story-cua
description: >-
  Help deploy, configure, verify or troubleshoot MAA Story (BD2 Story CUA),
  the macOS app and Python assistant for Brown Dust 2 (棕色尘埃2) story
  progression and treasure hunting. Use for PlayCover MaaTools, MFABD2,
  vision model setup, dry-run calibration, deployment and platform questions.
---

# MAA Story deployment

Work in the user's language. Treat setup as a check-only task unless the user also requests gameplay. Never start a second controller against the same game.

## 1. Locate the project and probe first

A separately installed Skill contains instructions and a detector. The App also needs the [full project](https://github.com/spicinutella/bd2-story-cua/releases/latest). Look for `main.py`, `gui_control.py`, `config.py` and `tests/` together. If the user needs a copy, use the release ZIP named `MAA-Story-…-macOS-arm64.zip` in a fresh writable directory. Keep the entire folder. GitHub's automatic source archives require a local build.

From the trusted project root run this standard-library detector before configuring anything.

```bash
python3 skills/bd2-story-cua/scripts/detect_env.py
```

If only the Skill is present, run its own `scripts/detect_env.py` and locate the full project before proceeding. Do not assume the Skill installation directory is the project root. If Python is missing, report that prerequisite. Summarize available and missing components without dumping paths, keys or the raw environment.

- Check macOS 14+, Apple Silicon and the MaaTools edition of [PlayCover](https://github.com/hguandl/PlayCover). Check the game window's actual address. The probe only checks port 1717. Keep the game visible, in Simplified Chinese, with tap-to-move enabled. The App's interface language can differ.
- Windows, Linux and Android require controller development. Report the gap and consult the [adaptation guide](references/adaptation-guide.md) for porting requests. Do not declare support based on a successful GPU or model probe.
- Inspect `python_runtimes`, `game_environment` and `local_vlm_servers`. Check custom paths and project `.venv` separately. Model lists and memory tiers are hints. Confirm image input and JSON output during calibration.

## 2. Select a runtime and a model

Explain the proposed setup and resolve any missing authorization before installing dependencies, changing configuration or sending screenshots to a service. Preserve existing `.env`, model choices, `runs/atlas/` and learned guides. Never print secrets, request a key in chat, commit a private file or change global Python packages.

1. Prefer a working [MFABD2](https://github.com/sunyink/MFABD2) Python with `requests`, `PIL`, `numpy` and `maa`. The App can use `BD2_CUA_PYTHON` and `MFABD2_ROOT` in the project's `.env`. Verify the interpreter under Settings → Project & Connections. Treasure hunting needs local OCR and template resources.
2. For story mode without MFABD2, use a project virtual environment. Reuse an existing environment when suitable. For a fresh one run the following.

   ```bash
   python3 -m venv .venv
   .venv/bin/python3 -m pip install -r requirements.txt maafw
   ```

3. Prefer a running loopback vision model. Common base URLs are oMLX `http://127.0.0.1:1109/v1`, Ollama `http://127.0.0.1:11434/v1`, LM Studio `http://127.0.0.1:1234/v1` and vLLM `http://127.0.0.1:8000/v1`. Use the actual model ID. Consider a smaller quantized model if memory is tight. Disable `OMLX_SEND_THINKING_KWARG` when unsupported.
4. App users can open Models & API (⇧⌘M) → Primary model → Local model, load the list, select a vision model and save. For a compatible API, have the user enter secrets locally in the App. The App uses Keychain and does not write these choices back to `.env`. For Project settings or CLI use `.env.example` as a reference. Create `.env` only if absent. Set `OMLX_BASE_URL`, `OMLX_MODEL`, and if needed `PLAYCOVER_ADDRESS` and `PLAYCOVER_BUNDLE_ID`. Avoid placeholder keys.
5. Leave the expert off for initial local checks. A remote primary can still receive screenshots with `--no-expert`. If requested, configure the project DeepSeek expert or a separate compatible vision endpoint with `EXPERT_PROVIDER=openai` and its own `EXPERT_BASE_URL`, `EXPERT_MODEL` and `EXPERT_API_KEY`. Story and hunt expert toggles are independent. Custom experts and hunts do not use web search.

## 3. Verify without game input

Use the same interpreter, game connection, model and expert policy intended for gameplay. Ensure other controllers are idle. If the App is configured through Keychain, validate through **Check Only / 仅检查** (⇧⌘K). It runs unit tests, connectivity checks and a three-step simulation. Inspect the annotated actions in Step History. Never substitute CLI results for different App settings.

For a prebuilt App use `open dist/MAAStory.app`. For source builds with a suitable Swift toolchain use `./script/build_and_run.sh --build-only` first. Do not replace an App in use. Run `swift test --package-path macOS` for Swift changes. Do not disable macOS security controls.

For CLI or Project settings, assign the verified Python executable to `PY` in the shell and run these checks in order. The example assumes a local primary and disabled expert. If the user enabled an expert, match that selection in both model checks. Include the same hunt scope and profile when testing a hunt.

```bash
"$PY" -m unittest discover -s tests -v
"$PY" main.py --check --no-expert
"$PY" main.py --dry-run --max-steps 3 --no-expert
```

- Stop on failure. Confirm active services, capture dimensions and three simulated steps in the new `runs/<timestamp>/trace.jsonl`. Note skipped replay tests separately.
- Open the corresponding `step_*.jpg` files. Check that the crosshairs match the intended controls and swipe endpoints. Red indicates the primary, blue the expert, green fast recognition and orange a guardrail. All waits, repeated-target pauses, grey captures or missing action images are inconclusive even with exit code zero. Ask the player to bring up a clear quest target if needed and repeat Check Only.
- Report what is ready, missing or unverified, and how to reopen the App. Stop here for deployment. **Start Story, Auto Hunt, Scan All and Rescan send real game input after checks.** The separate `run_cua.command` launcher also starts gameplay by default.

## 4. Only for requested gameplay

After successful verification and visual inspection, start with a bounded budget such as 15 steps. The App defaults to 15, the CLI defaults to unlimited. For a local CLI story run use `"$PY" main.py --no-expert --max-steps 15`. For reading with manual battles add `--story-mode read --battle-mode pause`. Match the verified configuration.

In the App use ⌃P to pause or resume and ⌘. to stop. Wait for the takeover state before acting. Terminal runs stay in their own terminal. Respect intentional stops and human decisions on defeat, spending, draws and other sensitive screens. Never weaken safeguards. Follow the project's AGENTS.md for hotfix handoffs only when a gameplay run is active.

For a stuck run inspect the latest step, pause reason and local help files. Do not publish logs, screenshots or player data. For atlas migration back up the entire profile folder under `runs/atlas/`.
