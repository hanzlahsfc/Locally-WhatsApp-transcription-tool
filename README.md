# WhatsApp Voice Message Transcriber (macOS & Windows)

A **free, 100% offline transcription** tool for **macOS** and **Windows** that lets your AI model look up WhatsApp chats/groups (e.g., *"in the Project Team group, find all voice messages today and transcribe them"*) and transcribe voice notes into text — **with zero audio playback**.

It provides:
- An **MCP Server** (`bin/wa-transcribe-mcp` on Mac, `bin\wa-transcribe-mcp.cmd` on Windows) so AI assistants (Antigravity, Claude Desktop, Cursor, etc.) can search chats, groups, timestamps, and transcribe voice notes on demand.
- A **CLI** (`bin/wa-transcribe` on Mac, `bin\wa-transcribe.cmd` on Windows) for terminal usage and scripts.
- A **Zero-CGO Companion Bridge** (`bin\wa-bridge.cmd`) for Windows (optional on Mac) so Windows users with the encrypted WebView2 WhatsApp Desktop build get **full macOS parity**: group/contact names, timestamps, and automatic silent voice-note download.

---

## macOS vs. Windows Support

| Feature | macOS (Apple Silicon / Intel) | Windows 10 / 11 (Full Parity via Bridge) |
| :--- | :--- | :--- |
| **Local WhatsApp source** | Reads macOS WhatsApp Desktop's unencrypted `ChatStorage.sqlite` + `.opus` media directly | Built-in **Companion Bridge** (`.\bin\wa-bridge.cmd`, pure Node.js — no C++/MinGW compiler) links once via QR code |
| **Lookup by** | Contact/group name, phone number, direction, and timestamp | Contact/group name, phone number, direction, and timestamp |
| **Voice download** | Automatic via WhatsApp Desktop | Automatic & silent on demand (no playback or manual Save As needed) |
| **Whisper engine** | `mlx-whisper` (Apple Metal GPU) / `faster-whisper` (Intel) | `faster-whisper` (`turbo` model, local CPU or NVIDIA CUDA GPU) |

*(Optional Windows fallback: if you prefer not to link a companion device, `--transfers-dir` / `WHATSAPP_TRANSFERS_DIR` can scan an exported audio folder or legacy `shared\transfers` directory, and `--audio-file` works everywhere.)*

---

## 1. Quick Setup

### macOS
```bash
git clone https://github.com/hanzlahsfc/Locally-WhatsApp-transcription-tool.git
cd Locally-WhatsApp-transcription-tool
brew install ffmpeg   # if not already installed
./setup.sh
```

### Windows (PowerShell)
Requires Python 3.10+, Node.js LTS (for the companion bridge), and `ffmpeg`:
```powershell
git clone https://github.com/hanzlahsfc/Locally-WhatsApp-transcription-tool.git
cd Locally-WhatsApp-transcription-tool
winget install Python.Python.3.12 Gyan.FFmpeg OpenJS.NodeJS.LTS
.\setup.ps1
```
*(If PowerShell blocks script execution, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` first.)*

Then link your WhatsApp once (keep this terminal open whenever you want new voice notes downloaded automatically):
```powershell
.\bin\wa-bridge.cmd
```
Scan the QR code in **WhatsApp on your phone → Linked Devices → Link a Device**. Your chats, group names, and voice notes will sync automatically into `%LOCALAPPDATA%\whatsapp-voice-transcriber\bridge\`.

---

## 2. Permissions & Auto-Download (macOS)

### macOS: Grant Full Disk Access (One-Time)
macOS protects `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`. If `doctor` reports `permission_denied`:
1. Open **System Settings → Privacy & Security → Full Disk Access**.
2. Click **`+`** and add **Antigravity** (and **Terminal** if using the CLI), then toggle it **On**.
3. Quit and reopen the app.

### macOS Auto-Download Audio
In **WhatsApp Desktop → Settings → Storage and Data → Auto-Download**, enable **Audio** so incoming voice notes save to disk automatically without playing them.

---

## 3. Connect to Your AI Model (MCP Configuration)

Add the entry below to your MCP config (Antigravity: `~/.gemini/config/mcp_config.json` or `C:\Users\<You>\.gemini\config\mcp_config.json`; Claude Desktop: `claude_desktop_config.json`; Cursor: `mcp.json`):

### macOS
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

### Windows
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

### Example Prompts for Your AI Model
- *"In the Project Team group, find all voice messages from today and transcribe them in Hinglish."*
- *"Transcribe the voice message Ali sent me around 3:15 PM today."*
- *"Translate the Urdu voice message from 2026-12-04 22:12 into English."*

---

## 4. CLI Examples

### macOS
```bash
./bin/wa-transcribe doctor
./bin/wa-transcribe chats --query "Project Team"
./bin/wa-transcribe find --person "Project Team" --after "today 00:00"
./bin/wa-transcribe transcribe --person "Ali" --timestamp "today 3:15pm"
./bin/wa-transcribe transcribe --message-id 42 --language ur --json
```

### Windows (PowerShell / CMD)
```powershell
.\bin\wa-transcribe.cmd doctor
.\bin\wa-transcribe.cmd chats --query "Project Team"
.\bin\wa-transcribe.cmd find --person "Project Team" --after "today 00:00"
.\bin\wa-transcribe.cmd transcribe --person "Ali" --timestamp "today 3:15pm"
.\bin\wa-transcribe.cmd transcribe --message-id 12345678 --language ur --json
```

---

## 5. Text + Images → One Agent Prompt (extended build)

Besides voice notes, this build indexes **text messages** and **images** from the
linked WhatsApp account, and can turn any time window into a single prompt
document for an AI agent (e.g. "apply everything the client asked for on the
website").

### Read the whole thread (text, images, voice)
```powershell
.\bin\wa-transcribe.cmd messages --person "Project Team" --after "today 00:00"
.\bin\wa-transcribe.cmd messages --person "Client Name" --kinds text,image --limit 50
```

### Extract the text from an image / screenshot (offline OCR)
```powershell
.\bin\wa-transcribe.cmd read-image --person "Client Name" --timestamp "today 2:10pm"
.\bin\wa-transcribe.cmd read-image --message-id 12345678
```
Uses **Windows.Media.Ocr** (via `winsdk`, installed by `setup.ps1`). If your Windows
build has no OCR language pack, add one in *Settings → Time & language → Language &
region*, or point `VISION_API_BASE` / `VISION_API_KEY` / `VISION_MODEL` at any
OpenAI-compatible vision endpoint and pass `--prefer-vision`.

### Build the prompt
```powershell
.\bin\wa-transcribe.cmd digest --person "Project Team" --after "2026-12-10 00:00" `
  --goal "Fix the website issues the client reported" `
  --out "C:\Users\You\Desktop\client-requests.md"
```
The digest contains, in chronological order:
- text messages verbatim,
- voice notes transcribed locally (cached by audio hash),
- image captions plus OCR text of every screenshot,
- a header with the chat, window, counts, and the stated goal.

Drop that file into your AI coding agent as the task brief.

### MCP tools added in this build
`list_messages`, `read_image`, `build_prompt` — the same three capabilities, so
an MCP-connected assistant can pull a client's WhatsApp thread, read their
screenshots, and act on the website without copy/paste.

