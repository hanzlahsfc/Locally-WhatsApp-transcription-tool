# WhatsApp Voice Message Transcriber (macOS & Windows)

A **free, 100% offline** tool for **macOS** and **Windows** that reads WhatsApp Desktop's local storage directly from disk and transcribes voice messages into text for your AI model — **with zero audio playback**.

It provides:
- An **MCP Server** (`bin/wa-transcribe-mcp` on Mac, `bin\wa-transcribe-mcp.cmd` on Windows) so AI assistants (Antigravity, Claude Desktop, Cursor, etc.) can look up and transcribe voice notes on demand.
- A **CLI** (`bin/wa-transcribe` on Mac, `bin\wa-transcribe.cmd` on Windows) for terminal usage and scripts.

---

## macOS vs. Windows Support

| Feature | macOS (Apple Silicon / Intel) | Windows 10 / 11 (Microsoft Store WhatsApp) |
| :--- | :--- | :--- |
| **Local WhatsApp source** | Unencrypted `ChatStorage.sqlite` + `.opus` media | Unencrypted `.opus`/`.ogg`/`.m4a` files in `%LOCALAPPDATA%\Packages\5319275A.WhatsAppDesktop_*\LocalState\shared\transfers\` |
| **Lookup by** | Contact/group name, phone number, direction, and timestamp | Timestamp, date range, folder name (e.g., `2026-12` or exported chat folders), or filename |
| **Whisper engine** | `mlx-whisper` (Apple Metal GPU) / `faster-whisper` (Intel) | `faster-whisper` (`turbo` model, local CPU or NVIDIA CUDA GPU) |
| **Audio playback needed?** | **No** (enable Auto-Download → Audio) | **No** (enable Auto-Download → Audio) |

> **Why Windows uses `shared\transfers\` instead of `messages.db`:** On Windows, WhatsApp Desktop encrypts `messages.db`, while downloaded voice notes sit unencrypted under `LocalState\shared\transfers\`. You can also export chats from WhatsApp into subfolders (e.g., `Ali Khan\`) and pass `--transfers-dir`, or pass `--db` to read an unencrypted iOS/macOS `ChatStorage.sqlite` backup on Windows.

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
Requires Python 3.10+ (`winget install Python.Python.3.12`) and `ffmpeg`:
```powershell
git clone https://github.com/hanzlahsfc/Locally-WhatsApp-transcription-tool.git
cd Locally-WhatsApp-transcription-tool
winget install Gyan.FFmpeg
.\setup.ps1
```
*(If PowerShell blocks script execution, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` first.)*

---

## 2. Permissions & Auto-Download (No Playback Needed)

### macOS: Grant Full Disk Access (One-Time)
macOS protects `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`. If `doctor` reports `permission_denied`:
1. Open **System Settings → Privacy & Security → Full Disk Access**.
2. Click **`+`** and add **Antigravity** (and **Terminal** if using the CLI), then toggle it **On**.
3. Quit and reopen the app.

### Both macOS & Windows: Auto-Download Audio
In **WhatsApp Desktop → Settings → Storage and Data → Auto-Download**, enable **Audio** so incoming voice notes save to disk automatically without playing them.

---

## 3. Connect to Your AI Model (MCP Configuration)

Add the entry below to your MCP config (Antigravity: `~/.gemini/config/mcp_config.json` or `%USERPROFILE%\.gemini\config\mcp_config.json`; Claude Desktop: `claude_desktop_config.json`; Cursor: `mcp.json`):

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
- *"Transcribe the voice message Ali sent me around 3:15 PM today."* *(macOS, or Windows with named chat folders)*
- *"Find all voice notes from today between 2:00 PM and 4:00 PM and transcribe them."* *(macOS & Windows)*
- *"Translate the Urdu voice message from 2026-12-04 22:12 into English."*

---

## 4. CLI Examples

### macOS
```bash
./bin/wa-transcribe doctor
./bin/wa-transcribe chats --query "Ali"
./bin/wa-transcribe find --person "Ali" --timestamp "today 3:15pm"
./bin/wa-transcribe transcribe --person "Ali" --timestamp "today 3:15pm"
./bin/wa-transcribe transcribe --message-id 42 --language ur --json
```

### Windows (PowerShell / CMD)
```powershell
.\bin\wa-transcribe.cmd doctor
.\bin\wa-transcribe.cmd chats
.\bin\wa-transcribe.cmd find --timestamp "today 3:15pm"
.\bin\wa-transcribe.cmd transcribe --timestamp "today 3:15pm"
.\bin\wa-transcribe.cmd transcribe --message-id 12345678 --language ur --json
```
