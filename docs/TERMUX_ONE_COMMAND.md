# One-command Termux setup

Run inside the official Termux app (Android):

```bash
pkg install -y curl && curl -fsSL https://raw.githubusercontent.com/aiagent882520-cell/SINTU-AI-YOUTUBE-STUDIO/main/scripts/termux_one_command.sh -o "$TMPDIR/sintu-install.sh" && bash "$TMPDIR/sintu-install.sh"
```

On the first run, the installer prints the generated admin username and password once. Save them privately; the password is not printed again on later runs.

The installer is idempotent: it installs Termux packages, clones or fast-forward-updates the selected branch, creates a `.venv` that can use Termux's native Pillow/cryptography packages (avoiding Android wheel compilation), installs the repository's declared Python requirements, creates a private `.env` only when missing, checks FFmpeg/FFprobe, compiles Python modules and starts Uvicorn on `127.0.0.1:8000`. It preserves existing `.env` and project data. When the Termux `llama-cpp` package is available, it can select and download an official Qwen GGUF model based on detected RAM/free storage and start a loopback llama.cpp server; if package, network, RAM or storage checks fail, the studio install continues without it.

## Important limits

- This installs the application and available local media utilities. It also attempts to install Termux `llama-cpp` and download a Qwen GGUF model when the package is available and available RAM/storage meet safe thresholds. This optional step can be skipped when the package or network is unavailable. ComfyUI workflows and image/video models still require separate compatible setup.
- The installer also attempts the Termux `espeak` package (the Termux package name for eSpeak NG) as a free Hindi TTS fallback. It is synthetic speech, not a natural neural voice; review pronunciation before publishing. When that engine is available, the first install also creates and validates one real offline sample MP4, then copies it to `~/storage/shared/Movies/SINTU/` when Android shared-storage permission is granted.
- Ollama is not assumed to be available as a supported Termux package. The local llama.cpp server uses `127.0.0.1:8080`; SINTU detects it automatically. If the installer skips it, configure a compatible local model endpoint after verifying device compatibility.
- YouTube/Meta/TikTok publishing requires the owner's developer app credentials, OAuth consent and platform permissions. The installer never fabricates credentials or publishes without authorization.
- The generated admin password is in the new `.env`; keep it private. If the app's current auth bootstrap does not print credentials, inspect `.env` locally.
- The app is bound to localhost, not exposed to public networks.
- This bootstrap does not claim that all agent roles run as independent daemons. The production runtime remains an orchestrated worker/checker pipeline, and any incomplete integration must remain visibly unavailable rather than report a false success.

## Manual operations

```bash
cd ~/SINTU-AI-YOUTUBE-STUDIO
tail -f ~/.sintu/server.log
kill "$(cat ~/.sintu/server.pid)"
```


## Local bridge worker auto-start

The one-command installer also creates two independent random bridge credentials in the private `.env` (without printing or overwriting existing values), then starts the allowlisted Termux worker after the API health check. On rerunning the installer it reuses the existing worker process when its PID is alive. Worker output is written to `~/.sintu/bridge-worker.log`; its PID is stored in `~/.sintu/bridge-worker.pid`.

The worker runs locally and polls `127.0.0.1:8000`. This makes the phone-side worker ready for locally queued jobs; it does **not** make the Android loopback endpoint reachable from cloud ChatGPT. Remote ChatGPT Actions still require a separately configured HTTPS tunnel and the ChatGPT Action configuration described in `CHATGPT_TERMUX_BRIDGE.md`. Never publish either generated token.


## Start services now and after Android reboot

After updating the repository, run this once inside Termux:

```bash
cd ~/SINTU-AI-YOUTUBE-STUDIO
bash scripts/enable_termux_autostart.sh
```

This installs/replaces the single boot entrypoint at `~/.termux/boot/10-sintu.sh`, requests a CPU wake lock when Termux:API is available, starts the API, bridge worker, render worker, GitHub relay (if `gh` is authenticated), and watchdog, then checks the local API health endpoint. The boot script prefers `~/SINTU-AI-YOUTUBE-STUDIO` and uses the CLEAN checkout only when the primary checkout is absent.

**Required Android setup:** install the separate **Termux:Boot** add-on from the same trusted source as Termux, open Termux:Boot once, then set Termux and Termux:Boot battery usage to **Unrestricted / Don't optimize** in Android Settings. For CPU wake lock, install the Termux:API Android add-on and run `pkg install termux-api` in Termux. Reboot the phone once to verify automatic startup; inspect `~/.sintu/boot.log` if it does not start.

Manual start remains available:

```bash
cd ~/SINTU-AI-YOUTUBE-STUDIO
bash scripts/start_services.sh
```

Android vendors can still force-stop background apps, and wake locks consume battery. This is best-effort phone-local uptime, not guaranteed 24/7 hosting. The API remains bound to `127.0.0.1`; it is not exposed publicly.


## Automatic ChatGPT ↔ GitHub ↔ Termux execution

A second worker, `scripts/github_termux_relay.py`, uses GitHub Issues as a
private mailbox. This is the route for the ordinary ChatGPT app with its
connected GitHub integration: ChatGPT creates a queued command issue, the
Android worker executes a fixed allowlisted task, and the result is written
back as an issue comment for ChatGPT to read. No public HTTPS tunnel is needed.

One-time prerequisite: install/login to GitHub CLI on this Android device.
The installer attempts to install `gh`; then run `gh auth login` once and
grant repository issue read/write access. Do not share the device code or
token. Rerun `bash scripts/termux_one_command.sh`; it starts the relay and
creates the queue/result labels. The relay also starts through Termux:Boot
after reboot when the add-on is enabled.

Worker log and PID:

```bash
tail -f ~/.sintu/github-relay.log
cat ~/.sintu/github-relay.pid
```

ChatGPT queues only issues titled `SINTU-CMD: <action>`, labeled
`sintu-command-queued`, authored by the configured owner account, and
containing strict JSON such as:

```json
{"action":"full_self_test","topic":"भारत की ऐतिहासिक विरासत"}
```

The worker rejects arbitrary shell commands and unapproved actions. It claims
the issue, runs the task, posts the bounded result, and closes the issue.


Owner login requires a mobile authenticator OTP. Enroll once with `.venv/bin/python scripts/setup_owner_otp.py`, then restart SINTU using `bash scripts/termux_apply_update.sh`. See [Owner feature access and OTP setup](OWNER_FEATURE_ACCESS_CONTROL.md).
