# WhatsApp Voice Transcriber

Offline CLI and MCP server that finds WhatsApp voice notes on macOS and Windows and transcribes them locally with Whisper.

![CLI listing chats, finding a voice message, and transcribing a sample audio file](docs/cli-session.png)

The capture above uses temporary fixture chats and a short sample audio file. Names and numbers in the fixtures are placeholders.

The tool reads local WhatsApp storage, looks up chats by name, phone number, or time, and writes transcripts without playing the audio. An MCP server exposes the same lookup and transcription tools to assistants such as Claude Desktop and Cursor.

## Features

- Find chats and voice messages by contact or group name, phone number, direction, and timestamp
- Transcribe a voice note, a time window, or every note in a chat, with a local transcript cache
- Translate speech to English with Whisper's `translate` task
- Run from the terminal (`wa-transcribe`) or as an MCP stdio server (`wa-transcribe-mcp`)
- Transcribe a standalone `.opus`, `.ogg`, `.m4a`, or `.wav` file with `--audio-file`
- On macOS, read WhatsApp Desktop's `ChatStorage.sqlite` and downloaded `.opus` media
- On Windows, link a companion bridge once by QR code so group names, timestamps, and voice notes sync locally
- With the companion bridge: list text, image, and voice messages; extract image text; and compile a chat window into one markdown digest

## Tech stack

| Layer | Technology |
| :--- | :--- |
| CLI and MCP server | Python 3.10+ |
| Speech-to-text | `mlx-whisper` on Apple Silicon, `faster-whisper` on Intel Macs and Windows; optional `openai-whisper` or `whisper-cpp` |
| Audio decode | ffmpeg (16 kHz mono WAV, no playback) |
| macOS storage | WhatsApp Desktop `ChatStorage.sqlite` |
| Windows / optional Mac bridge | Node.js, `@whiskeysockets/baileys`, local HTTP API on `127.0.0.1` |
| Image text | Windows.Media.Ocr via `winsdk`; optional OpenAI-compatible vision endpoint |

## Quick setup

### macOS

```bash
git clone https://github.com/hanzlahsfc/Locally-WhatsApp-transcription-tool.git
cd Locally-WhatsApp-transcription-tool
brew install ffmpeg
./setup.sh
```

`setup.sh` creates `.venv`, installs the package, and installs `mlx-whisper` on Apple Silicon or `faster-whisper` on Intel.

WhatsApp Desktop stores data under `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`. If `doctor` reports `permission_denied`, grant Full Disk Access to the terminal or MCP host app, then reopen it. Enable **WhatsApp Desktop → Settings → Storage and Data → Auto-Download → Audio** so voice notes are saved without playing them.

### Windows

Python 3.10+, Node.js LTS, and ffmpeg are required.

```powershell
git clone https://github.com/hanzlahsfc/Locally-WhatsApp-transcription-tool.git
cd Locally-WhatsApp-transcription-tool
winget install Python.Python.3.12 Gyan.FFmpeg OpenJS.NodeJS.LTS
.\setup.ps1
```

If PowerShell blocks scripts, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` first.

Then link WhatsApp once. Keep this terminal open while you want new voice notes downloaded:

```powershell
.\bin\wa-bridge.cmd
```

Scan the QR code in **WhatsApp on your phone → Linked Devices → Link a Device**. Chat metadata and media are stored under `%LOCALAPPDATA%\whatsapp-voice-transcriber\bridge\`.

Optional fallback without the bridge: `--transfers-dir` or `WHATSAPP_TRANSFERS_DIR` can scan an exported audio folder or the legacy `shared\transfers` directory. `--audio-file` works on both platforms.

## Configuration

Copy [`.env.example`](.env.example) and export the variables you need. The CLI, MCP server, and bridge read the process environment.

```bash
cp .env.example .env
set -a && source .env && set +a
```

| Variable | Purpose |
| :--- | :--- |
| `WHATSAPP_DB_PATH` / `WHATSAPP_MEDIA_ROOT` | Override the macOS WhatsApp database and media folder |
| `WHATSAPP_BRIDGE_DIR` / `WHATSAPP_BRIDGE_URL` / `WHATSAPP_BRIDGE_PORT` | Companion bridge data directory and local API |
| `WHATSAPP_TRANSFERS_DIR` | Windows transfers folder or exported audio directory |
| `WA_TRANSCRIBER_CACHE_DIR` | Transcript cache location |
| `WA_TRANSCRIBER_BACKEND` / `WA_TRANSCRIBER_MODEL` | Whisper backend and model |
| `WA_WHISPER_BEAM` / `WA_WHISPER_VAD` | faster-whisper beam size and voice-activity detection |
| `WHISPER_CPP_MODEL` | Path to a whisper.cpp ggml model |
| `VISION_API_BASE` / `VISION_API_KEY` / `VISION_MODEL` | Optional vision endpoint for image text |
| `WA_BRIDGE_LOG_LEVEL` | Bridge logger level (`silent` by default) |

Do not commit `.env`, bridge auth files, chat databases, or downloaded media.

## CLI

macOS:

```bash
./bin/wa-transcribe doctor
./bin/wa-transcribe chats --query "Project Team"
./bin/wa-transcribe find --person "Project Team" --after "today 00:00"
./bin/wa-transcribe transcribe --person "Ali" --timestamp "today 3:15pm"
./bin/wa-transcribe transcribe --message-id 42 --language ur --json
./bin/wa-transcribe transcribe --audio-file ./note.opus --task translate
```

Windows:

```powershell
.\bin\wa-transcribe.cmd doctor
.\bin\wa-transcribe.cmd chats --query "Project Team"
.\bin\wa-transcribe.cmd find --person "Project Team" --after "today 00:00"
.\bin\wa-transcribe.cmd transcribe --person "Ali" --timestamp "today 3:15pm"
```

Bridge-backed commands (`messages`, `read-image`, `digest`, and `transcribe-all`) need a linked companion bridge:

```powershell
.\bin\wa-transcribe.cmd messages --person "Project Team" --after "today 00:00"
.\bin\wa-transcribe.cmd read-image --person "Project Team" --timestamp "today 2:10pm"
.\bin\wa-transcribe.cmd transcribe-all --person "Project Team" --after "today 00:00"
.\bin\wa-transcribe.cmd digest --person "Project Team" --after "today 00:00" --goal "Summarize the requests" --out .\thread-digest.md
```

`digest` writes text messages, local voice transcripts, and image OCR text in chronological order.

## MCP server

Add the server to your MCP client config (Claude Desktop `claude_desktop_config.json`, Cursor `mcp.json`, or equivalent).

macOS:

```json
{
  "mcpServers": {
    "whatsapp-voice-transcriber": {
      "command": "/path/to/Locally-WhatsApp-transcription-tool/bin/wa-transcribe-mcp",
      "args": []
    }
  }
}
```

Windows:

```json
{
  "mcpServers": {
    "whatsapp-voice-transcriber": {
      "command": "C:\\path\\to\\Locally-WhatsApp-transcription-tool\\bin\\wa-transcribe-mcp.cmd",
      "args": []
    }
  }
}
```

Tools: `check_setup`, `list_chats`, `find_voice_messages`, `transcribe_voice_message`, `list_messages`, `read_image`, `build_prompt`.

Example prompts:

- "In the Project Team group, find all voice messages from today and transcribe them."
- "Transcribe the voice message Ali sent around 3:15 PM today."
- "Translate the voice message from 2026-12-04 22:12 into English."

## Tests

ffmpeg must be on `PATH`. From the repo root:

```bash
python3 -m unittest discover -s tests -v
```

The suite builds temporary WhatsApp fixtures and uses a mock Whisper backend, so it does not need a linked WhatsApp account or a downloaded model.
