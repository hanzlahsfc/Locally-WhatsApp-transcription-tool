# WhatsApp Voice Message Transcriber (macOS)

A **free, 100% offline** tool for macOS that reads WhatsApp Desktop's local storage directly from disk and transcribes voice messages into text for your AI model — **with zero audio playback**.

It provides:
- An **MCP Server** (`bin/wa-transcribe-mcp`) so AI assistants (Antigravity, Claude Desktop, Cursor, etc.) can look up a person + timestamp and transcribe voice notes on demand.
- A **CLI** (`bin/wa-transcribe`) for terminal usage and scripts.

---

## 1. Quick Setup (Apple Silicon & Intel Mac)

```bash
git clone https://github.com/hanzlahsfc/Locally-WhatsApp-transcription-tool.git
cd Locally-WhatsApp-transcription-tool
brew install ffmpeg   # if not already installed
./setup.sh
```

What `setup.sh` does:
- Creates a local `.venv` with Python 3.12.
- Installs `mlx-whisper` on Apple Silicon (`arm64`) for fast Metal GPU transcription, or `faster-whisper` on Intel Macs.
- Runs `./bin/wa-transcribe doctor` to verify `ffmpeg`, the local Whisper engine, and WhatsApp database access.

*(Requires `ffmpeg` via `brew install ffmpeg` and Python 3.10+.)*

---

## 2. Grant macOS Full Disk Access (One-Time)

macOS protects `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/` where WhatsApp Desktop stores `ChatStorage.sqlite` and voice message files.

If `doctor` reports `permission_denied`:
1. Open **System Settings → Privacy & Security → Full Disk Access**.
2. Enable the app that runs the tool (e.g., **Terminal**, **iTerm2**, **Antigravity**, **Claude**, or **Cursor**).
3. Quit and reopen that app.

---

## 3. Auto-Download Voice Notes Without Playing Them

WhatsApp Desktop saves incoming voice notes as `.opus` files on disk once downloaded — **you do not need to play them**. To make sure incoming voice notes are always ready on disk:
- In **WhatsApp Desktop for Mac**: open **Settings → Storage and Data → Auto-Download** and enable **Audio**.

---

## 4. Connect to Your AI Model (MCP Configuration)

Add the following to your MCP config (for Antigravity: `~/.gemini/config/mcp_config.json`; for Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json`; for Cursor: `~/.cursor/mcp.json`):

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

### Example Prompts for Your AI Model
- *"Transcribe the voice message Ali sent me around 3:15 PM today."*
- *"Find all voice notes from +1 555 234 5678 yesterday and transcribe the first one."*
- *"Translate the Spanish voice message Maria sent me at 2026-12-04 11:20 into English."*

---

## 5. CLI Examples

```bash
# Check setup
./bin/wa-transcribe doctor

# List chats that have voice messages
./bin/wa-transcribe chats --query "Ali"

# Find voice notes from someone around a timestamp
./bin/wa-transcribe find --person "Ali" --timestamp "today 3:15pm"

# Transcribe directly by person + timestamp (no audio playback)
./bin/wa-transcribe transcribe --person "Ali" --timestamp "today 3:15pm"

# Transcribe a specific message ID as JSON
./bin/wa-transcribe transcribe --message-id 42 --json
```
