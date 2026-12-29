# Contributing to AirLift Studio

Thank you for your interest in contributing to **AirLift Studio**! Contributions,
bug reports, documentation improvements, and feature ideas are warmly welcome.

Official repository: `https://github.com/Ramanand-Shirbhate/AirLift-Studio`

## Reporting Bugs & Requesting Features

Please open an issue on GitHub Issues with:

- **Environment:** OS version (Windows/Linux/macOS), source vs. packaged executable, board FQBN (e.g., `esp32:esp32:esp32`, `esp8266:esp8266:nodemcuv2`), and Arduino Core version.
- **Steps to reproduce:** Clear minimal steps or sample sketch snippet (with no Wi-Fi passwords or tokens!).
- **Logs:** Copy the relevant lines from the IDE **Output** panel.

## Submitting Pull Requests

1. **Fork** `https://github.com/Ramanand-Shirbhate/AirLift-Studio` on GitHub.
2. **Create a feature branch** from `main` (e.g., `git checkout -b fix/my-improvement`).
3. **Make focused, clean changes** following the existing modular layout (`backend/`, `frontend/`, `index.js`, `tests/`). See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the quick onboarding guide and task-to-file map.
4. **Never commit secrets or local user data:** Keep `.env`, API keys, OAuth secrets, `airlift_db.json`, `airlift_prefs.json`, and `secrets.*` out of git.
5. **Run checks before opening your PR:**
   ```bash
   python -W error::SyntaxWarning -m py_compile app.py AirLift-Installer.py backend/*.py backend/routes/*.py
   node --check index.js
   python tests/test_security_and_transfer.py
   ```
   *(If you modified `install.sh`, keep LF line endings and run `bash -n install.sh`.)*
6. **Open a Pull Request** describing what changed, why, and how you tested it.

## Contributor License Agreement

> By submitting a Pull Request to AirLift Studio, you agree that your
> contributions will be licensed under the project's **GNU AGPL-3.0** license
> (see [`LICENSE`](LICENSE)).

## Branding & Trademarks

Please respect [`TRADEMARKS.md`](TRADEMARKS.md): if you publish your own fork or
modified release, use your own distinct name and logo while retaining the
[`NOTICE`](NOTICE) file.

## Questions

Reach out via GitHub Issues or contact **Ramanand Shirbhate** at
`mr.ramanand.no.1@gmail.com`.
