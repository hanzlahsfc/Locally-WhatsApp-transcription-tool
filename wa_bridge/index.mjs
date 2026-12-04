import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import makeWASocket, {
  Browsers,
  BufferJSON,
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} from '@whiskeysockets/baileys';
import pino from 'pino';
import qrcode from 'qrcode-terminal';

const makeSock = typeof makeWASocket === 'function' ? makeWASocket : makeWASocket.default;

function getBridgeDir() {
  if (process.env.WHATSAPP_BRIDGE_DIR) {
    return path.resolve(process.env.WHATSAPP_BRIDGE_DIR);
  }
  if (process.platform === 'win32') {
    const localAppData = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
    return path.join(localAppData, 'whatsapp-voice-transcriber', 'bridge');
  }
  return path.join(os.homedir(), '.cache', 'whatsapp-voice-transcriber', 'bridge');
}

const BRIDGE_DIR = getBridgeDir();
const AUTH_DIR = path.join(BRIDGE_DIR, 'auth');
const MEDIA_DIR = path.join(BRIDGE_DIR, 'media');
const STORE_PATH = path.join(BRIDGE_DIR, 'store.json');
const RAW_MESSAGES_PATH = path.join(BRIDGE_DIR, 'raw_messages.json');
const BRIDGE_PORT = Number(process.env.WHATSAPP_BRIDGE_PORT || 8765);

if (process.argv.includes('--reset-auth')) {
  fs.rmSync(AUTH_DIR, { recursive: true, force: true });
  console.log(`[bridge] Cleared auth state at ${AUTH_DIR}`);
}

fs.mkdirSync(AUTH_DIR, { recursive: true });
fs.mkdirSync(MEDIA_DIR, { recursive: true });

const logger = pino({ level: process.env.WA_BRIDGE_LOG_LEVEL || 'silent' });

const stateData = {
  chats: {},
  contacts: {},
  voice_messages: {},
};
let rawMessages = {};

function loadPersistedState() {
  try {
    if (fs.existsSync(STORE_PATH)) {
      const parsed = JSON.parse(fs.readFileSync(STORE_PATH, 'utf8'));
      if (parsed && typeof parsed === 'object') {
        stateData.chats = parsed.chats || {};
        stateData.contacts = parsed.contacts || {};
        stateData.voice_messages = parsed.voice_messages || {};
      }
    }
  } catch (err) {
    console.error(`[bridge] Warning: failed to read store.json: ${err.message}`);
  }

  try {
    if (fs.existsSync(RAW_MESSAGES_PATH)) {
      const parsedRaw = JSON.parse(fs.readFileSync(RAW_MESSAGES_PATH, 'utf8'), BufferJSON.reviver);
      if (parsedRaw && typeof parsedRaw === 'object') {
        rawMessages = parsedRaw;
      }
    }
  } catch (err) {
    console.error(`[bridge] Warning: failed to read raw_messages.json: ${err.message}`);
  }
}

function atomicWriteFile(targetPath, content) {
  const tmpPath = `${targetPath}.tmp`;
  fs.writeFileSync(tmpPath, content, 'utf8');
  fs.renameSync(tmpPath, targetPath);
}

let flushTimer = null;
function flushStoreNow() {
  if (flushTimer) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  const payload = {
    updated_at: new Date().toISOString(),
    chats: stateData.chats,
    contacts: stateData.contacts,
    voice_messages: stateData.voice_messages,
  };
  atomicWriteFile(STORE_PATH, JSON.stringify(payload, null, 2));
  atomicWriteFile(RAW_MESSAGES_PATH, JSON.stringify(rawMessages, BufferJSON.replacer));
}

function scheduleFlush() {
  if (flushTimer) return;
  flushTimer = setTimeout(() => {
    flushTimer = null;
    try {
      flushStoreNow();
    } catch (err) {
      console.error(`[bridge] Failed to flush store: ${err.message}`);
    }
  }, 500);
}

function toUnixSeconds(ts) {
  if (ts === null || ts === undefined) return 0;
  let val = ts;
  if (typeof val === 'bigint') {
    val = Number(val);
  } else if (typeof val === 'object') {
    if (typeof val.toNumber === 'function') {
      val = val.toNumber();
    } else if (typeof val.low === 'number') {
      val = val.low;
    }
  } else if (typeof val === 'string') {
    val = Number(val);
  }
  if (!Number.isFinite(val) || val <= 0) return 0;
  if (val > 1e12) val = Math.floor(val / 1000);
  return val;
}

function unwrapAudioMessage(content) {
  let cur = content;
  for (let depth = 0; depth < 6 && cur && typeof cur === 'object'; depth += 1) {
    if (cur.audioMessage) {
      return cur.audioMessage;
    }
    if (cur.ephemeralMessage?.message) {
      cur = cur.ephemeralMessage.message;
      continue;
    }
    if (cur.viewOnceMessage?.message) {
      cur = cur.viewOnceMessage.message;
      continue;
    }
    if (cur.viewOnceMessageV2?.message) {
      cur = cur.viewOnceMessageV2.message;
      continue;
    }
    if (cur.viewOnceMessageV2Extension?.message) {
      cur = cur.viewOnceMessageV2Extension.message;
      continue;
    }
    if (cur.documentWithCaptionMessage?.message) {
      cur = cur.documentWithCaptionMessage.message;
      continue;
    }
    break;
  }
  return null;
}

function upsertChat(jid, name, lastTs) {
  if (!jid) return;
  const existing = stateData.chats[jid] || { jid, name: '', last_ts: 0 };
  const cleanName = typeof name === 'string' && name.trim() ? name.trim() : existing.name;
  const ts = Math.max(existing.last_ts || 0, toUnixSeconds(lastTs));
  stateData.chats[jid] = {
    jid,
    name: cleanName || existing.name || jid,
    last_ts: ts,
  };
}

function upsertContact(jid, name) {
  if (!jid) return;
  const cleanName = typeof name === 'string' && name.trim() ? name.trim() : '';
  if (!cleanName) return;
  stateData.contacts[jid] = { jid, name: cleanName };
  if (stateData.chats[jid] && (!stateData.chats[jid].name || stateData.chats[jid].name === jid)) {
    stateData.chats[jid].name = cleanName;
  }
}

function safeAudioFilename(waId, mimetype) {
  const safeId = String(waId).replace(/[^a-zA-Z0-9._-]/g, '_');
  const mime = String(mimetype || '').toLowerCase();
  let ext = '.ogg';
  if (mime.includes('mp4') || mime.includes('m4a') || mime.includes('aac')) {
    ext = '.m4a';
  } else if (mime.includes('mpeg') || mime.includes('mp3')) {
    ext = '.mp3';
  } else if (mime.includes('wav')) {
    ext = '.wav';
  }
  return `${safeId}${ext}`;
}

function indexMessage(msg) {
  if (!msg || !msg.key || !msg.key.id || !msg.message) return null;
  const audio = unwrapAudioMessage(msg.message);
  if (!audio) return null;

  const waId = String(msg.key.id);
  const chatJid = String(msg.key.remoteJid || '');
  if (!chatJid || chatJid === 'status@broadcast') return null;

  const isFromMe = Boolean(msg.key.fromMe);
  const senderJid = isFromMe
    ? null
    : String(msg.key.participant || msg.participant || chatJid);
  const ts = toUnixSeconds(msg.messageTimestamp);
  const contactName = senderJid && stateData.contacts[senderJid]?.name;
  const senderName = isFromMe
    ? 'Me'
    : (msg.pushName || contactName || null);
  const duration = Number.isFinite(Number(audio.seconds)) ? Number(audio.seconds) : null;
  const mimetype = audio.mimetype || 'audio/ogg; codecs=opus';

  const existing = stateData.voice_messages[waId];
  let audioPath = existing?.audio_path || null;
  if (audioPath && !fs.existsSync(audioPath)) {
    audioPath = null;
  }

  const record = {
    wa_id: waId,
    chat_jid: chatJid,
    sender_jid: senderJid,
    sender_name: senderName || existing?.sender_name || null,
    is_from_me: isFromMe,
    timestamp_unix: ts || existing?.timestamp_unix || 0,
    duration_seconds: duration,
    mimetype,
    ptt: Boolean(audio.ptt),
    audio_path: audioPath,
  };

  stateData.voice_messages[waId] = record;
  rawMessages[waId] = msg;
  upsertChat(chatJid, stateData.contacts[chatJid]?.name, record.timestamp_unix);
  return record;
}

let activeSock = null;
let isConnected = false;
const inflightDownloads = new Map();

async function downloadAudioById(waId) {
  const rec = stateData.voice_messages[waId];
  if (!rec) {
    throw new Error(`Voice message '${waId}' not found in bridge index.`);
  }
  if (rec.audio_path && fs.existsSync(rec.audio_path)) {
    return rec.audio_path;
  }
  if (inflightDownloads.has(waId)) {
    return inflightDownloads.get(waId);
  }

  const task = (async () => {
    const rawMsg = rawMessages[waId];
    if (!rawMsg) {
      throw new Error(`No raw media metadata cached for '${waId}'.`);
    }
    if (!activeSock || !isConnected) {
      throw new Error('WhatsApp bridge is not connected. Wait for connection or re-scan QR.');
    }
    const buffer = await downloadMediaMessage(
      rawMsg,
      'buffer',
      {},
      {
        logger,
        reuploadRequest: activeSock.updateMediaMessage,
      },
    );
    const outPath = path.join(MEDIA_DIR, safeAudioFilename(waId, rec.mimetype));
    fs.writeFileSync(outPath, buffer);
    rec.audio_path = outPath;
    stateData.voice_messages[waId] = rec;
    flushStoreNow();
    return outPath;
  })();

  inflightDownloads.set(waId, task);
  try {
    return await task;
  } finally {
    inflightDownloads.delete(waId);
  }
}

const downloadQueue = [];
let activeWorkers = 0;

function enqueueSilentDownload(waId) {
  const rec = stateData.voice_messages[waId];
  if (!rec || (rec.audio_path && fs.existsSync(rec.audio_path))) return;
  if (!downloadQueue.includes(waId)) {
    downloadQueue.push(waId);
  }
  pumpDownloadQueue();
}

function pumpDownloadQueue() {
  while (activeWorkers < 2 && downloadQueue.length > 0 && isConnected) {
    const waId = downloadQueue.shift();
    activeWorkers += 1;
    downloadAudioById(waId)
      .then((saved) => {
        console.log(`[bridge] Downloaded voice note ${waId} -> ${path.basename(saved)}`);
      })
      .catch((err) => {
        console.error(`[bridge] Auto-download skipped for ${waId}: ${err.message}`);
      })
      .finally(() => {
        activeWorkers -= 1;
        pumpDownloadQueue();
      });
  }
}

async function syncParticipatingGroups(sock) {
  try {
    const groups = await sock.groupFetchAllParticipating();
    let count = 0;
    for (const [jid, meta] of Object.entries(groups || {})) {
      upsertChat(jid, meta?.subject, 0);
      count += 1;
      for (const p of meta?.participants || []) {
        if (p?.id && p?.notify) {
          upsertContact(p.id, p.notify);
        }
      }
    }
    flushStoreNow();
    return count;
  } catch (err) {
    console.error(`[bridge] Group sync error: ${err.message}`);
    return 0;
  }
}

async function startSocket() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  const sock = makeSock({
    version,
    logger,
    auth: state,
    browser: Browsers.macOS('Desktop'),
    syncFullHistory: true,
    markOnlineOnConnect: false,
  });

  activeSock = sock;
  sock.ev.on('creds.update', saveCreds);

  sock.ev.on('connection.update', async (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      console.log('\n[bridge] Scan this QR code in WhatsApp -> Linked Devices -> Link a Device:\n');
      qrcode.generate(qr, { small: true });
    }
    if (connection === 'open') {
      isConnected = true;
      console.log(`[bridge] Connected to WhatsApp! Store: ${STORE_PATH}`);
      const groupCount = await syncParticipatingGroups(sock);
      console.log(`[bridge] Synced ${groupCount} group names. Ready for AI queries & transcription.`);
      pumpDownloadQueue();
    } else if (connection === 'close') {
      isConnected = false;
      const statusCode = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = statusCode === DisconnectReason.loggedOut;
      if (loggedOut) {
        console.error(
          `[bridge] WhatsApp session logged out. Delete '${AUTH_DIR}' or run with --reset-auth and scan QR again.`,
        );
        return;
      }
      console.log('[bridge] Connection closed; reconnecting in 3s...');
      setTimeout(() => {
        startSocket().catch((err) => console.error(`[bridge] Reconnect failed: ${err.message}`));
      }, 3000);
    }
  });

  sock.ev.on('messaging-history.set', ({ chats, contacts, messages }) => {
    for (const c of chats || []) {
      upsertChat(c.id, c.name || c.subject, c.conversationTimestamp);
    }
    for (const ct of contacts || []) {
      upsertContact(ct.id, ct.name || ct.notify || ct.verifiedName);
    }
    const cutoff = Math.floor(Date.now() / 1000) - 3 * 24 * 3600;
    const recentIds = [];
    for (const m of messages || []) {
      const rec = indexMessage(m);
      if (rec && rec.timestamp_unix >= cutoff) {
        recentIds.push(rec.wa_id);
      }
    }
    recentIds.sort((a, b) => (stateData.voice_messages[b]?.timestamp_unix || 0) - (stateData.voice_messages[a]?.timestamp_unix || 0));
    for (const id of recentIds.slice(0, 25)) {
      enqueueSilentDownload(id);
    }
    scheduleFlush();
    console.log(
      `[bridge] History sync: ${Object.keys(stateData.chats).length} chats, ${Object.keys(stateData.voice_messages).length} voice messages indexed.`,
    );
  });

  sock.ev.on('chats.upsert', (chats) => {
    for (const c of chats || []) {
      upsertChat(c.id, c.name || c.subject, c.conversationTimestamp);
    }
    scheduleFlush();
  });

  sock.ev.on('chats.update', (updates) => {
    for (const c of updates || []) {
      upsertChat(c.id, c.name || c.subject, c.conversationTimestamp);
    }
    scheduleFlush();
  });

  sock.ev.on('groups.upsert', (groups) => {
    for (const g of groups || []) {
      upsertChat(g.id, g.subject, 0);
    }
    scheduleFlush();
  });

  sock.ev.on('groups.update', (groups) => {
    for (const g of groups || []) {
      upsertChat(g.id, g.subject, 0);
    }
    scheduleFlush();
  });

  sock.ev.on('contacts.upsert', (contacts) => {
    for (const ct of contacts || []) {
      upsertContact(ct.id, ct.name || ct.notify || ct.verifiedName);
    }
    scheduleFlush();
  });

  sock.ev.on('contacts.update', (contacts) => {
    for (const ct of contacts || []) {
      upsertContact(ct.id, ct.name || ct.notify || ct.verifiedName);
    }
    scheduleFlush();
  });

  sock.ev.on('messages.upsert', ({ messages }) => {
    let added = false;
    for (const m of messages || []) {
      const rec = indexMessage(m);
      if (rec) {
        added = true;
        enqueueSilentDownload(rec.wa_id);
      }
    }
    if (added) {
      scheduleFlush();
    }
  });
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += chunk;
      if (raw.length > 1024 * 1024) {
        reject(new Error('Request body too large'));
      }
    });
    req.on('end', () => {
      try {
        resolve(raw ? JSON.parse(raw) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
}

function startHttpServer() {
  const server = http.createServer(async (req, res) => {
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    try {
      if (req.method === 'GET' && req.url === '/health') {
        const allVoices = Object.values(stateData.voice_messages);
        const downloaded = allVoices.filter((v) => v.audio_path && fs.existsSync(v.audio_path)).length;
        res.end(
          JSON.stringify({
            ok: true,
            connected: isConnected,
            bridge_dir: BRIDGE_DIR,
            chats_count: Object.keys(stateData.chats).length,
            voice_messages_count: allVoices.length,
            downloaded_count: downloaded,
          }),
        );
        return;
      }

      if (req.method === 'POST' && req.url === '/download') {
        const body = await readJsonBody(req);
        const waId = body?.wa_id;
        if (!waId) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing wa_id' }));
          return;
        }
        const audioPath = await downloadAudioById(String(waId));
        res.end(JSON.stringify({ ok: true, wa_id: String(waId), audio_path: audioPath }));
        return;
      }

      if (req.method === 'POST' && req.url === '/sync-groups') {
        if (!activeSock || !isConnected) {
          res.statusCode = 503;
          res.end(JSON.stringify({ ok: false, error: 'Bridge not connected' }));
          return;
        }
        const count = await syncParticipatingGroups(activeSock);
        res.end(JSON.stringify({ ok: true, chats_count: count }));
        return;
      }

      res.statusCode = 404;
      res.end(JSON.stringify({ ok: false, error: 'Not found' }));
    } catch (err) {
      res.statusCode = 500;
      res.end(JSON.stringify({ ok: false, error: err.message }));
    }
  });

  server.listen(BRIDGE_PORT, '127.0.0.1', () => {
    console.log(`[bridge] Local API listening at http://127.0.0.1:${BRIDGE_PORT}`);
  });
}

loadPersistedState();
startHttpServer();
startSocket().catch((err) => {
  console.error(`[bridge] Fatal startup error: ${err.message}`);
  process.exit(1);
});
