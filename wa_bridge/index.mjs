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
const SENT_IDS_PATH = path.join(BRIDGE_DIR, 'bridge_sent_ids.json');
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
  messages: {},
};
let rawMessages = {};
let sentIds = {};

function loadPersistedState() {
  try {
    if (fs.existsSync(STORE_PATH)) {
      const parsed = JSON.parse(fs.readFileSync(STORE_PATH, 'utf8'));
      if (parsed && typeof parsed === 'object') {
        stateData.chats = parsed.chats || {};
        stateData.contacts = parsed.contacts || {};
        stateData.voice_messages = parsed.voice_messages || {};
        stateData.messages = parsed.messages || {};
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

  try {
    if (fs.existsSync(SENT_IDS_PATH)) {
      const parsedSent = JSON.parse(fs.readFileSync(SENT_IDS_PATH, 'utf8'));
      if (parsedSent && typeof parsedSent === 'object') {
        sentIds = parsedSent;
      }
    }
  } catch (err) {
    console.error(`[bridge] Warning: failed to read bridge_sent_ids.json: ${err.message}`);
  }
}

function markSentByBridge(sent) {
  const id = sent?.key?.id;
  if (!id) return;
  const nowSec = Math.floor(Date.now() / 1000);
  sentIds[String(id)] = nowSec;
  const cutoff = nowSec - 7 * 24 * 3600;
  for (const [k, v] of Object.entries(sentIds)) {
    if (!v || v < cutoff) delete sentIds[k];
  }
  try {
    atomicWriteFile(SENT_IDS_PATH, JSON.stringify(sentIds));
  } catch (err) {
    console.error(`[bridge] Failed to save sent ids: ${err.message}`);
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
    messages: stateData.messages,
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

function unwrapMessageContent(content) {
  let cur = content;
  for (let depth = 0; depth < 8 && cur && typeof cur === 'object'; depth += 1) {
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
    if (cur.editedMessage?.message) {
      cur = cur.editedMessage.message;
      continue;
    }
    break;
  }
  return cur;
}

function unwrapAudioMessage(content) {
  const cur = unwrapMessageContent(content);
  return cur && typeof cur === 'object' && cur.audioMessage ? cur.audioMessage : null;
}

// Classify any WhatsApp message into text / media kinds. Returns null for
// system-ish messages we never want in the transcript.
function classifyMessage(content) {
  const cur = unwrapMessageContent(content);
  if (!cur || typeof cur !== 'object') return null;

  if (cur.audioMessage) {
    return { kind: 'audio', media: cur.audioMessage, text: cur.audioMessage.caption || '' };
  }
  if (cur.imageMessage) {
    return { kind: 'image', media: cur.imageMessage, text: cur.imageMessage.caption || '' };
  }
  if (cur.videoMessage) {
    return { kind: 'video', media: cur.videoMessage, text: cur.videoMessage.caption || '' };
  }
  if (cur.documentMessage) {
    return {
      kind: 'document',
      media: cur.documentMessage,
      text: cur.documentMessage.caption || '',
      file_name: cur.documentMessage.fileName || null,
    };
  }
  if (cur.stickerMessage) {
    return { kind: 'sticker', media: cur.stickerMessage, text: '' };
  }
  if (typeof cur.conversation === 'string') {
    return { kind: 'text', text: cur.conversation };
  }
  if (cur.extendedTextMessage?.text) {
    return { kind: 'text', text: cur.extendedTextMessage.text };
  }
  if (cur.buttonsResponseMessage?.selectedDisplayText) {
    return { kind: 'text', text: cur.buttonsResponseMessage.selectedDisplayText };
  }
  if (cur.templateButtonReplyMessage?.selectedDisplayText) {
    return { kind: 'text', text: cur.templateButtonReplyMessage.selectedDisplayText };
  }
  if (cur.listResponseMessage?.title) {
    return { kind: 'text', text: cur.listResponseMessage.title };
  }
  if (cur.contactMessage?.displayName) {
    return { kind: 'text', text: `[contact] ${cur.contactMessage.displayName}` };
  }
  if (cur.locationMessage) {
    return {
      kind: 'text',
      text: `[location] ${cur.locationMessage.degreesLatitude ?? ''},${cur.locationMessage.degreesLongitude ?? ''} ${cur.locationMessage.name || ''}`.trim(),
    };
  }
  // Reactions, protocol/system messages, receipts, keys, polls (metadata only) etc.
  return null;
}

function isDownloadableKind(kind) {
  return kind === 'audio' || kind === 'image' || kind === 'video' || kind === 'document' || kind === 'sticker';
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

function safeMediaFilename(waId, mimetype, kind, fileName) {
  const safeId = String(waId).replace(/[^a-zA-Z0-9._-]/g, '_');
  if (kind === 'document' && fileName) {
    const base = path
      .basename(String(fileName))
      .replace(/[^a-zA-Z0-9._-]/g, '_')
      .slice(-80);
    return `${safeId}-${base}`;
  }
  const mime = String(mimetype || '').toLowerCase();
  let ext = '.bin';
  if (mime.includes('jpeg')) ext = '.jpg';
  else if (mime.includes('png')) ext = '.png';
  else if (mime.includes('webp')) ext = '.webp';
  else if (mime.includes('gif')) ext = '.gif';
  else if (mime.includes('mp4') || mime.includes('m4a') || mime.includes('aac')) ext = '.m4a';
  else if (mime.includes('mpeg') || mime.includes('mp3')) ext = '.mp3';
  else if (mime.includes('wav')) ext = '.wav';
  else if (mime.includes('ogg') || mime.includes('opus')) ext = '.ogg';
  else if (mime.includes('pdf')) ext = '.pdf';
  else if (mime.includes('plain')) ext = '.txt';
  else if (mime.includes('zip')) ext = '.zip';
  else if (kind === 'image') ext = '.jpg';
  else if (kind === 'audio') ext = '.ogg';
  return `${safeId}${ext}`;
}

function safeAudioFilename(waId, mimetype) {
  return safeMediaFilename(waId, mimetype, 'audio', null);
}

function indexMessage(msg) {
  if (!msg || !msg.key || !msg.key.id || !msg.message) return null;
  const cls = classifyMessage(msg.message);
  if (!cls) return null;

  const waId = String(msg.key.id);
  const chatJid = String(msg.key.remoteJid || '');
  if (!chatJid || chatJid === 'status@broadcast') return null;

  const isFromMe = Boolean(msg.key.fromMe);
  const senderJid = isFromMe
    ? null
    : String(msg.key.participant || msg.participant || chatJid);
  const ts = toUnixSeconds(msg.messageTimestamp);
  const contactName = senderJid && stateData.contacts[senderJid]?.name;
  const senderName = isFromMe ? 'Me' : (msg.pushName || contactName || null);
  const mimetype = cls.media?.mimetype || null;
  const duration =
    cls.kind === 'audio' && Number.isFinite(Number(cls.media?.seconds))
      ? Number(cls.media.seconds)
      : null;

  const existing = stateData.messages[waId];
  let mediaPath = existing?.media_path || null;
  if (mediaPath && !fs.existsSync(mediaPath)) {
    mediaPath = null;
  }

  const record = {
    wa_id: waId,
    chat_jid: chatJid,
    sender_jid: senderJid,
    sender_name: senderName || existing?.sender_name || null,
    is_from_me: isFromMe,
    timestamp_unix: ts || existing?.timestamp_unix || 0,
    kind: cls.kind,
    text: cls.text ?? existing?.text ?? '',
    mimetype,
    file_name: cls.file_name || cls.media?.fileName || existing?.file_name || null,
    duration_seconds: duration,
    media_path: mediaPath,
  };

  stateData.messages[waId] = record;
  rawMessages[waId] = msg;
  upsertChat(chatJid, stateData.contacts[chatJid]?.name, record.timestamp_unix);

  if (cls.kind === 'audio') {
    stateData.voice_messages[waId] = {
      wa_id: waId,
      chat_jid: chatJid,
      sender_jid: senderJid,
      sender_name: record.sender_name,
      is_from_me: isFromMe,
      timestamp_unix: record.timestamp_unix,
      duration_seconds: duration,
      mimetype: mimetype || 'audio/ogg; codecs=opus',
      ptt: Boolean(cls.media?.ptt),
      audio_path: mediaPath,
    };
  }

  return record;
}

let activeSock = null;
let isConnected = false;
const inflightDownloads = new Map();

async function downloadMediaById(waId, { force = false } = {}) {
  let rec = stateData.messages[waId];
  if (!rec && stateData.voice_messages[waId]) {
    // Legacy voice records created by older bridge versions are not in the
    // unified message index yet - adopt them so they can still be downloaded.
    const v = stateData.voice_messages[waId];
    rec = {
      wa_id: waId,
      chat_jid: v.chat_jid,
      sender_jid: v.sender_jid || null,
      sender_name: v.sender_name || null,
      is_from_me: Boolean(v.is_from_me),
      timestamp_unix: v.timestamp_unix || 0,
      kind: 'audio',
      text: '',
      mimetype: v.mimetype || 'audio/ogg; codecs=opus',
      file_name: null,
      duration_seconds: v.duration_seconds ?? null,
      media_path: v.audio_path || null,
    };
    stateData.messages[waId] = rec;
  }
  if (!rec) {
    throw new Error(`Message '${waId}' not found in bridge index.`);
  }
  if (!isDownloadableKind(rec.kind)) {
    throw new Error(`Message '${waId}' (${rec.kind}) has no downloadable media.`);
  }
  if (!force && rec.media_path && fs.existsSync(rec.media_path)) {
    return rec.media_path;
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
    const outPath = path.join(
      MEDIA_DIR,
      safeMediaFilename(waId, rec.mimetype, rec.kind, rec.file_name),
    );
    fs.writeFileSync(outPath, buffer);
    rec.media_path = outPath;
    stateData.messages[waId] = rec;
    if (rec.kind === 'audio' && stateData.voice_messages[waId]) {
      stateData.voice_messages[waId].audio_path = outPath;
    }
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

async function downloadAudioById(waId) {
  const path_ = await downloadMediaById(waId);
  return path_;
}

const downloadQueue = [];
let activeWorkers = 0;

const AUTO_DOWNLOAD_KINDS = new Set(['audio', 'image']);

function enqueueSilentDownload(waId) {
  const rec = stateData.messages[waId] || stateData.voice_messages[waId];
  const kind = stateData.messages[waId]?.kind || 'audio';
  if (!rec || !AUTO_DOWNLOAD_KINDS.has(kind)) return;
  const already =
    (stateData.messages[waId]?.media_path || rec.audio_path) &&
    fs.existsSync(stateData.messages[waId]?.media_path || rec.audio_path);
  if (already) return;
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
    // WhatsApp terminates "Desktop"-style browser tuples with 428 before the QR
    // (known Baileys regression); the Ubuntu/Chrome tuple still pairs normally.
    browser: Browsers.ubuntu('Chrome'),
    syncFullHistory: true,
    markOnlineOnConnect: false,
  });

  activeSock = sock;
  sock.ev.on('creds.update', saveCreds);

  sock.ev.on('connection.update', async (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      try {
        fs.writeFileSync(path.join(BRIDGE_DIR, 'qr.txt'), qr, 'utf8');
      } catch (err) {
        console.error(`[bridge] Could not save qr.txt: ${err.message}`);
      }
      console.log('\n[bridge] Scan this QR code in WhatsApp -> Linked Devices -> Link a Device:\n');
      qrcode.generate(qr, { small: true });
      console.log(`[bridge] QR payload also saved to ${path.join(BRIDGE_DIR, 'qr.txt')}`);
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
      console.log(
        `[bridge] Connection closed (status=${statusCode ?? '?'}): ${
          lastDisconnect?.error?.message || 'no detail'
        }`,
      );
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
    const recentAudio = [];
    const recentImages = [];
    for (const m of messages || []) {
      const rec = indexMessage(m);
      if (!rec || rec.timestamp_unix < cutoff) continue;
      if (rec.kind === 'audio') recentAudio.push(rec.wa_id);
      else if (rec.kind === 'image') recentImages.push(rec.wa_id);
    }
    const byNewest = (a, b) =>
      (stateData.messages[b]?.timestamp_unix || 0) - (stateData.messages[a]?.timestamp_unix || 0);
    recentAudio.sort(byNewest);
    recentImages.sort(byNewest);
    for (const id of recentAudio.slice(0, 25)) {
      enqueueSilentDownload(id);
    }
    for (const id of recentImages.slice(0, 40)) {
      enqueueSilentDownload(id);
    }
    scheduleFlush();
    console.log(
      `[bridge] History sync: ${Object.keys(stateData.chats).length} chats, ` +
        `${Object.keys(stateData.messages).length} messages indexed ` +
        `(${Object.values(stateData.messages).filter((m) => m.kind === 'audio').length} voice, ` +
        `${Object.values(stateData.messages).filter((m) => m.kind === 'image').length} images).`,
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
        const all = Object.values(stateData.messages);
        const audio = all.filter((m) => m.kind === 'audio');
        const downloaded = all.filter((m) => m.media_path && fs.existsSync(m.media_path)).length;
        res.end(
          JSON.stringify({
            ok: true,
            connected: isConnected,
            bridge_dir: BRIDGE_DIR,
            chats_count: Object.keys(stateData.chats).length,
            messages_count: all.length,
            voice_messages_count: audio.length,
            image_messages_count: all.filter((m) => m.kind === 'image').length,
            downloaded_count: downloaded,
          }),
        );
        return;
      }

      if (req.method === 'GET' && req.url.startsWith('/messages')) {
        const url = new URL(req.url, 'http://127.0.0.1');
        const chat = (url.searchParams.get('chat') || '').trim().toLowerCase();
        const after = Number(url.searchParams.get('after') || 0) || 0;
        const before = Number(url.searchParams.get('before') || 0) || 0;
        const limit = Math.min(Number(url.searchParams.get('limit') || 500) || 500, 5000);
        const kinds = (url.searchParams.get('kinds') || '')
          .split(',')
          .map((k) => k.trim())
          .filter(Boolean);
        const direction = url.searchParams.get('direction') || 'all';

        let rows = Object.values(stateData.messages);
        if (chat) {
          rows = rows.filter((r) => {
            if ((r.chat_jid || '').toLowerCase().includes(chat)) return true;
            const chatName = (stateData.chats[r.chat_jid]?.name || '').toLowerCase();
            if (chatName.includes(chat)) return true;
            const senderName = (stateData.contacts[r.sender_jid]?.name || '').toLowerCase();
            return senderName.includes(chat);
          });
        }
        if (after) rows = rows.filter((r) => (r.timestamp_unix || 0) >= after);
        if (before) rows = rows.filter((r) => (r.timestamp_unix || 0) <= before);
        if (kinds.length) rows = rows.filter((r) => kinds.includes(r.kind));
        if (direction === 'incoming') rows = rows.filter((r) => !r.is_from_me);
        else if (direction === 'outgoing') rows = rows.filter((r) => r.is_from_me);

        rows.sort((a, b) => (a.timestamp_unix || 0) - (b.timestamp_unix || 0));
        if (rows.length > limit) rows = rows.slice(-limit);
        rows = rows.map((r) => ({ ...r, bridge_sent: Boolean(sentIds[r.wa_id]) }));

        res.end(JSON.stringify({ ok: true, count: rows.length, messages: rows }));
        return;
      }

      if (req.method === 'POST' && req.url === '/download-media') {
        const body = await readJsonBody(req);
        const waId = body?.wa_id;
        if (!waId) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing wa_id' }));
          return;
        }
        const mediaPath = await downloadMediaById(String(waId), { force: Boolean(body?.force) });
        res.end(
          JSON.stringify({ ok: true, wa_id: String(waId), media_path: mediaPath, audio_path: mediaPath }),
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

      if (req.method === 'POST' && req.url === '/send') {
        const body = await readJsonBody(req);
        const text = String(body?.text || '').trim();
        if (!text) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing text' }));
          return;
        }
        let jid = body?.jid ? String(body.jid) : null;
        if (!jid && body?.chat) {
          const needle = String(body.chat).trim().toLowerCase();
          const match = Object.values(stateData.chats).find(
            (c) => String(c.name || '').toLowerCase() === needle,
          ) || Object.values(stateData.chats).find(
            (c) => String(c.name || '').toLowerCase().includes(needle),
          );
          if (match) jid = match.jid;
        }
        if (!jid) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Unknown chat; pass jid' }));
          return;
        }
        if (!activeSock || !isConnected) {
          res.statusCode = 503;
          res.end(JSON.stringify({ ok: false, error: 'Bridge not connected' }));
          return;
        }
        const quoteId = body?.quote_wa_id ? String(body.quote_wa_id) : null;
        const quoted = quoteId && rawMessages[quoteId] ? rawMessages[quoteId] : undefined;
        const sent = await activeSock.sendMessage(jid, { text }, quoted ? { quoted } : undefined);
        markSentByBridge(sent);
        res.end(
          JSON.stringify({ ok: true, jid, message_id: sent?.key?.id || null, quoted: quoteId || null }),
        );
        return;
      }

      if (req.method === 'POST' && req.url === '/send-image') {
        const body = await readJsonBody(req);
        const filePath = String(body?.path || '');
        const jid = String(body?.jid || '');
        if (!filePath || !fs.existsSync(filePath)) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing or unknown file path' }));
          return;
        }
        if (!jid) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing jid' }));
          return;
        }
        if (!activeSock || !isConnected) {
          res.statusCode = 503;
          res.end(JSON.stringify({ ok: false, error: 'Bridge not connected' }));
          return;
        }
        const sent = await activeSock.sendMessage(jid, {
          image: fs.readFileSync(filePath),
          mimetype: String(body?.mimetype || 'image/png'),
          caption: body?.caption ? String(body.caption) : undefined,
        });
        markSentByBridge(sent);
        res.end(JSON.stringify({ ok: true, jid, message_id: sent?.key?.id || null }));
        return;
      }

      if (req.method === 'POST' && req.url === '/send-document') {
        const body = await readJsonBody(req);
        const filePath = String(body?.path || '');
        const jid = String(body?.jid || '');
        if (!filePath || !fs.existsSync(filePath)) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing or unknown file path' }));
          return;
        }
        if (!jid) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing jid' }));
          return;
        }
        if (!activeSock || !isConnected) {
          res.statusCode = 503;
          res.end(JSON.stringify({ ok: false, error: 'Bridge not connected' }));
          return;
        }
        const sent = await activeSock.sendMessage(jid, {
          document: fs.readFileSync(filePath),
          fileName: String(body?.fileName || path.basename(filePath)),
          mimetype: String(body?.mimetype || 'application/pdf'),
          caption: body?.caption ? String(body.caption) : undefined,
        });
        markSentByBridge(sent);
        res.end(JSON.stringify({ ok: true, jid, message_id: sent?.key?.id || null }));
        return;
      }

      if (req.method === 'POST' && req.url === '/react') {
        const body = await readJsonBody(req);
        const jid = String(body?.jid || '');
        const waId = String(body?.wa_id || body?.message_id || '');
        const emoji = String(body?.emoji || body?.text || '👍');
        if (!jid || !waId) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing jid or wa_id' }));
          return;
        }
        if (!activeSock || !isConnected) {
          res.statusCode = 503;
          res.end(JSON.stringify({ ok: false, error: 'Bridge not connected' }));
          return;
        }
        const raw = rawMessages[waId];
        const key = raw?.key
          ? { ...raw.key, remoteJid: jid, id: waId }
          : { remoteJid: jid, id: waId, fromMe: body?.from_me !== undefined ? Boolean(body.from_me) : true };
        if (body?.from_me !== undefined) key.fromMe = Boolean(body.from_me);
        const sent = await activeSock.sendMessage(jid, { react: { text: emoji, key } });
        res.end(JSON.stringify({ ok: true, jid, wa_id: waId, emoji, message_id: sent?.key?.id || null }));
        return;
      }

      if (req.method === 'POST' && (req.url === '/delete' || req.url === '/revoke')) {
        const body = await readJsonBody(req);
        const jid = String(body?.jid || '');
        const waId = String(body?.wa_id || body?.message_id || '');
        if (!jid || !waId) {
          res.statusCode = 400;
          res.end(JSON.stringify({ ok: false, error: 'Missing jid or wa_id' }));
          return;
        }
        if (!activeSock || !isConnected) {
          res.statusCode = 503;
          res.end(JSON.stringify({ ok: false, error: 'Bridge not connected' }));
          return;
        }
        const rawMsg = rawMessages[waId];
        const key = rawMsg?.key
          ? { ...rawMsg.key, remoteJid: jid, id: waId, fromMe: true }
          : { remoteJid: jid, id: waId, fromMe: true };
        await activeSock.sendMessage(jid, { delete: key });
        res.end(JSON.stringify({ ok: true, jid, wa_id: waId, deleted: true }));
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
