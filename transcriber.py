#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
transcriber.py — локальный транскрибатор аудио и видео через Deepgram.
Запуск: python3 transcriber.py
"""

import http.server
import urllib.request
import urllib.parse
import json
import threading
import webbrowser
import os
import sys
import time
import datetime

# ─── КЛЮЧ DEEPGRAM ────────────────────────────────────────────────────────────
DEEPGRAM_API_KEY = ""   # Можно вписать сюда напрямую

KEY_FILE  = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deepgram_key.txt")
USAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage.json")
HISTORY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "transcriptions")

PORT = 8000

# ─── ЗАГРУЗКА / СОХРАНЕНИЕ КЛЮЧА ─────────────────────────────────────────────
def get_api_key():
    key = DEEPGRAM_API_KEY.strip()
    if key:
        return key
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE, "r", encoding="utf-8") as f:
            key = f.read().strip()
        if key:
            return key
    print("\n" + "="*60)
    print("  Deepgram API-ключ не найден.")
    print("  Получить бесплатный ключ ($200 кредита):")
    print("  1. Зайдите на https://deepgram.com и зарегистрируйтесь")
    print("  2. Откройте раздел «API Keys»")
    print("  3. Нажмите «Create a New API Key»")
    print("  4. Скопируйте ключ и вставьте его ниже")
    print("="*60)
    key = input("  Введите ваш Deepgram API-ключ: ").strip()
    if not key:
        print("Ключ не введён. Завершение.")
        sys.exit(1)
    with open(KEY_FILE, "w", encoding="utf-8") as f:
        f.write(key)
    print(f"  Ключ сохранён в {KEY_FILE}\n")
    return key

# ─── УЧЁТ РАСХОДА ─────────────────────────────────────────────────────────────
def load_usage():
    if os.path.exists(USAGE_FILE):
        with open(USAGE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"total_seconds": 0.0, "total_cost": 0.0}

def save_usage(data):
    with open(USAGE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def add_usage(seconds):
    data = load_usage()
    data["total_seconds"] += seconds
    data["total_cost"] = (data["total_seconds"] / 60.0) * 0.0043
    save_usage(data)
    return data

# ─── ИСТОРИЯ ──────────────────────────────────────────────────────────────────
def ensure_history_dir():
    os.makedirs(HISTORY_DIR, exist_ok=True)

def save_history(filename, result_json):
    ensure_history_dir()
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = "".join(c if c.isalnum() or c in "._- " else "_" for c in filename)
    path = os.path.join(HISTORY_DIR, f"{ts}_{safe_name}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result_json, f, ensure_ascii=False, indent=2)
    return path

def load_history_list():
    ensure_history_dir()
    items = []
    for fname in sorted(os.listdir(HISTORY_DIR), reverse=True):
        if fname.endswith(".json"):
            fpath = os.path.join(HISTORY_DIR, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                items.append({
                    "file": fname,
                    "original_name": data.get("original_name", fname),
                    "date": data.get("date", ""),
                    "duration": data.get("duration", 0),
                })
            except Exception:
                pass
    return items

def load_history_item(fname):
    fpath = os.path.join(HISTORY_DIR, fname)
    with open(fpath, "r", encoding="utf-8") as f:
        return json.load(f)

# ─── ФОРМАТИРОВАНИЕ ВРЕМЕНИ ───────────────────────────────────────────────────
def fmt_time(seconds, force_hours=False):
    seconds = float(seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h > 0 or force_hours:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

def fmt_time_ms(seconds):
    seconds = float(seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int(round((seconds - int(seconds)) * 1000))
    return f"{m:02d}:{s:02d}.{ms:03d}"

# ─── ОБРАБОТКА ОТВЕТА DEEPGRAM ────────────────────────────────────────────────
def process_deepgram_response(dg_json, original_name):
    try:
        meta = dg_json.get("metadata", {})
        duration = float(meta.get("duration", 0))

        results = dg_json.get("results", {})
        channels = results.get("channels", [])
        if not channels:
            return None, "Речь не распознана (пустой ответ Deepgram)"

        alt = channels[0].get("alternatives", [{}])[0]
        utterances = results.get("utterances", [])
        words = alt.get("words", [])

        # ── Сегменты ──────────────────────────────────────────────────────────
        use_hours = duration >= 3600
        segments = []

        if utterances:
            for i, utt in enumerate(utterances):
                start = float(utt.get("start", 0))
                end   = float(utt.get("end", 0))
                text  = utt.get("transcript", "").strip()
                if not text:
                    continue
                # Пауза перед этим сегментом?
                if i > 0:
                    prev_end = float(utterances[i-1].get("end", 0))
                    gap = start - prev_end
                    if gap > 2.0:
                        t1 = fmt_time(prev_end, use_hours)
                        t2 = fmt_time(start, use_hours)
                        segments.append({
                            "type": "pause",
                            "text": f"[пауза {gap:.1f}с — {t1} → {t2}]"
                        })
                segments.append({
                    "type": "segment",
                    "start": start,
                    "end": end,
                    "text": f"[{fmt_time(start, use_hours)}] {text}"
                })
        else:
            # Fallback: весь текст одним куском
            full_text = alt.get("transcript", "").strip()
            if full_text:
                segments.append({"type": "segment", "start": 0, "end": duration, "text": f"[00:00] {full_text}"})

        # ── Пословный список ─────────────────────────────────────────────────
        word_lines = []
        for w in words:
            pw = w.get("punctuated_word", w.get("word", ""))
            ws = float(w.get("start", 0))
            we = float(w.get("end", 0))
            word_lines.append(f"[{fmt_time_ms(ws)} — {fmt_time_ms(we)}] {pw}")

        result = {
            "original_name": original_name,
            "date": datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
            "duration": duration,
            "segments": segments,
            "word_lines": word_lines,
        }
        return result, None
    except Exception as e:
        return None, f"Ошибка обработки ответа: {e}"

# ─── HTML-СТРАНИЦА ────────────────────────────────────────────────────────────
HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Транскрибатор</title>
<style>
  :root {
    --bg: #0f1117;
    --surface: #181c27;
    --surface2: #1e2333;
    --border: #2a3050;
    --accent: #5b7fff;
    --accent2: #a78bfa;
    --text: #e8eaf6;
    --muted: #7a84a8;
    --pause: #f59e42;
    --green: #34d399;
    --red: #f87171;
    --radius: 14px;
    --font: 'Inter', system-ui, sans-serif;
    --mono: 'JetBrains Mono', 'Fira Code', monospace;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: var(--font);
    min-height: 100vh;
    padding: 32px 16px 64px;
  }
  a { color: var(--accent); }

  .container { max-width: 800px; margin: 0 auto; }

  header { margin-bottom: 36px; }
  .logo {
    font-size: 22px; font-weight: 700; letter-spacing: -0.5px;
    background: linear-gradient(90deg, var(--accent), var(--accent2));
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    display: inline-block;
  }
  .tagline { color: var(--muted); font-size: 13px; margin-top: 4px; }

  .usage-bar {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 16px;
    font-size: 13px;
    color: var(--muted);
    margin-bottom: 24px;
    display: flex; align-items: center; gap: 8px;
  }
  .usage-bar span { color: var(--text); }

  /* Drop zone */
  .drop-zone {
    background: var(--surface);
    border: 2px dashed var(--border);
    border-radius: var(--radius);
    padding: 48px 24px;
    text-align: center;
    cursor: pointer;
    transition: border-color .2s, background .2s;
    position: relative;
    margin-bottom: 24px;
  }
  .drop-zone.dragover {
    border-color: var(--accent);
    background: #1a2040;
  }
  .drop-icon { font-size: 40px; margin-bottom: 12px; display: block; }
  .drop-label { font-size: 16px; font-weight: 600; margin-bottom: 6px; }
  .drop-hint { font-size: 13px; color: var(--muted); }
  .drop-zone input[type=file] {
    position: absolute; inset: 0; opacity: 0; cursor: pointer; width: 100%; height: 100%;
  }

  /* Progress */
  #progress-area { display: none; margin-bottom: 24px; }
  .progress-label { font-size: 14px; color: var(--muted); margin-bottom: 10px; display: flex; align-items: center; gap: 8px; }
  .spinner {
    width: 16px; height: 16px; border: 2px solid var(--border);
    border-top-color: var(--accent); border-radius: 50%;
    animation: spin .8s linear infinite; flex-shrink: 0;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  .progress-bar-bg {
    background: var(--surface2); border-radius: 8px; height: 6px; overflow: hidden;
  }
  .progress-bar-fill {
    height: 100%; border-radius: 8px;
    background: linear-gradient(90deg, var(--accent), var(--accent2));
    transition: width .4s ease;
  }

  /* Error */
  #error-area {
    display: none; background: #2a1a1a; border: 1px solid #6b2b2b;
    border-radius: var(--radius); padding: 14px 18px;
    color: var(--red); font-size: 14px; margin-bottom: 24px;
  }

  /* Result */
  #result-area { display: none; }
  .result-header {
    display: flex; align-items: center; justify-content: space-between;
    flex-wrap: wrap; gap: 10px; margin-bottom: 16px;
  }
  .result-title { font-size: 15px; font-weight: 600; }
  .result-meta { font-size: 12px; color: var(--muted); }
  .btn-row { display: flex; gap: 8px; flex-wrap: wrap; }
  button {
    font-family: var(--font); font-size: 13px; font-weight: 500;
    padding: 8px 16px; border-radius: 8px; border: none; cursor: pointer;
    transition: opacity .15s, background .15s;
  }
  button:hover { opacity: .85; }
  .btn-primary { background: var(--accent); color: #fff; }
  .btn-secondary { background: var(--surface2); color: var(--text); border: 1px solid var(--border); }
  .btn-sm { padding: 6px 12px; font-size: 12px; }

  .transcript-box {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 20px;
    max-height: 520px;
    overflow-y: auto;
    font-family: var(--mono);
    font-size: 13.5px;
    line-height: 1.8;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .transcript-box .pause-line { color: var(--pause); font-style: italic; }

  /* History */
  .section-title {
    font-size: 13px; font-weight: 600; color: var(--muted);
    text-transform: uppercase; letter-spacing: .06em;
    margin: 36px 0 14px;
  }
  .history-list { display: flex; flex-direction: column; gap: 8px; }
  .history-item {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 16px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }
  .hi-name { font-size: 14px; font-weight: 500; word-break: break-all; }
  .hi-meta { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .hi-right { flex-shrink: 0; }

  /* Modal */
  .modal-overlay {
    display: none; position: fixed; inset: 0;
    background: rgba(0,0,0,.7); z-index: 100;
    align-items: center; justify-content: center; padding: 16px;
  }
  .modal-overlay.open { display: flex; }
  .modal {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    width: 100%; max-width: 760px; max-height: 85vh;
    display: flex; flex-direction: column;
  }
  .modal-header {
    padding: 16px 20px;
    border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between;
  }
  .modal-title { font-size: 15px; font-weight: 600; }
  .modal-body { padding: 20px; overflow-y: auto; flex: 1; }
  .modal-footer {
    padding: 14px 20px; border-top: 1px solid var(--border);
    display: flex; gap: 8px; flex-wrap: wrap;
  }
  .close-btn {
    background: none; border: none; color: var(--muted);
    font-size: 20px; cursor: pointer; padding: 0 4px; line-height: 1;
  }
  .close-btn:hover { color: var(--text); opacity: 1; }

  /* Scrollbar */
  ::-webkit-scrollbar { width: 6px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 3px; }
</style>
</head>
<body>
<div class="container">

  <header>
    <div class="logo">🎙 Транскрибатор</div>
    <div class="tagline">Локальное распознавание аудио и видео через Deepgram</div>
  </header>

  <div class="usage-bar" id="usage-bar">
    ⚡ Загрузка статистики…
  </div>

  <div class="drop-zone" id="drop-zone">
    <input type="file" id="file-input"
      accept=".mp3,.wav,.ogg,.m4a,.flac,.aac,.opus,.mp4,.mov,.mkv,.webm,.m4v,audio/*,video/*">
    <span class="drop-icon">📂</span>
    <div class="drop-label">Перетащите файл сюда или нажмите для выбора</div>
    <div class="drop-hint">mp3 · wav · ogg · m4a · flac · aac · opus · mp4 · mov · mkv · webm · m4v</div>
  </div>

  <div id="progress-area">
    <div class="progress-label">
      <div class="spinner"></div>
      <span id="progress-text">Распознаю речь…</span>
    </div>
    <div class="progress-bar-bg">
      <div class="progress-bar-fill" id="progress-fill" style="width:15%"></div>
    </div>
  </div>

  <div id="error-area"></div>

  <div id="result-area">
    <div class="result-header">
      <div>
        <div class="result-title" id="result-title"></div>
        <div class="result-meta" id="result-meta"></div>
      </div>
      <div class="btn-row">
        <button class="btn-primary" id="btn-copy">Копировать</button>
        <button class="btn-secondary" id="btn-download">Скачать .txt</button>
        <button class="btn-secondary" id="btn-words">По словам .txt</button>
      </div>
    </div>
    <div class="transcript-box" id="transcript-box"></div>
  </div>

  <div id="history-section" style="display:none">
    <div class="section-title">История распознаваний</div>
    <div class="history-list" id="history-list"></div>
  </div>

</div>

<!-- Модальное окно для истории -->
<div class="modal-overlay" id="modal-overlay">
  <div class="modal">
    <div class="modal-header">
      <div class="modal-title" id="modal-title">Просмотр</div>
      <button class="close-btn" id="modal-close">×</button>
    </div>
    <div class="modal-body">
      <div class="transcript-box" id="modal-transcript" style="max-height:55vh"></div>
    </div>
    <div class="modal-footer">
      <button class="btn-primary btn-sm" id="modal-copy">Копировать</button>
      <button class="btn-secondary btn-sm" id="modal-download">Скачать .txt</button>
      <button class="btn-secondary btn-sm" id="modal-words">По словам .txt</button>
      <button class="btn-secondary btn-sm" id="modal-close2">Закрыть</button>
    </div>
  </div>
</div>

<script>
let currentResult = null;
let modalResult  = null;

// ── Утилиты ────────────────────────────────────────────────────────────────
function fmtDuration(sec) {
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h}ч ${m}м ${s}с`;
  if (m > 0) return `${m}м ${s}с`;
  return `${s}с`;
}

function segmentsToText(segments) {
  return segments.map(s => s.text).join('\n');
}

function downloadText(filename, text) {
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  URL.revokeObjectURL(url);
}

// ── Статистика ─────────────────────────────────────────────────────────────
async function loadUsage() {
  try {
    const r = await fetch('/api/usage');
    const d = await r.json();
    const mins = (d.total_seconds / 60).toFixed(1);
    const cost = d.total_cost.toFixed(4);
    document.getElementById('usage-bar').innerHTML =
      `⚡ Использовано: <span>${mins} мин</span> &nbsp;·&nbsp; Потрачено: <span>$${cost}</span>`;
  } catch(e) {
    document.getElementById('usage-bar').innerHTML = '⚡ Статистика недоступна';
  }
}

// ── История ────────────────────────────────────────────────────────────────
async function loadHistory() {
  try {
    const r = await fetch('/api/history');
    const list = await r.json();
    if (!list.length) return;
    document.getElementById('history-section').style.display = 'block';
    const container = document.getElementById('history-list');
    container.innerHTML = '';
    list.forEach(item => {
      const div = document.createElement('div');
      div.className = 'history-item';
      div.innerHTML = `
        <div>
          <div class="hi-name">${item.original_name}</div>
          <div class="hi-meta">${item.date} &nbsp;·&nbsp; ${fmtDuration(item.duration)}</div>
        </div>
        <div class="hi-right">
          <button class="btn-secondary btn-sm" data-file="${item.file}">Открыть</button>
        </div>`;
      div.querySelector('button').addEventListener('click', () => openHistoryItem(item.file));
      container.appendChild(div);
    });
  } catch(e) {}
}

async function openHistoryItem(fname) {
  try {
    const r = await fetch('/api/history/' + encodeURIComponent(fname));
    const data = await r.json();
    modalResult = data;
    document.getElementById('modal-title').textContent = data.original_name;
    renderTranscriptInto(document.getElementById('modal-transcript'), data.segments);
    document.getElementById('modal-overlay').classList.add('open');
  } catch(e) { alert('Не удалось открыть файл'); }
}

document.getElementById('modal-close').addEventListener('click', closeModal);
document.getElementById('modal-close2').addEventListener('click', closeModal);
document.getElementById('modal-overlay').addEventListener('click', e => {
  if (e.target === document.getElementById('modal-overlay')) closeModal();
});
function closeModal() {
  document.getElementById('modal-overlay').classList.remove('open');
  modalResult = null;
}

document.getElementById('modal-copy').addEventListener('click', () => {
  if (!modalResult) return;
  copyText(segmentsToText(modalResult.segments), document.getElementById('modal-copy'));
});
document.getElementById('modal-download').addEventListener('click', () => {
  if (!modalResult) return;
  downloadText(modalResult.original_name + '.txt', segmentsToText(modalResult.segments));
});
document.getElementById('modal-words').addEventListener('click', () => {
  if (!modalResult) return;
  downloadText(modalResult.original_name + '_words.txt', modalResult.word_lines.join('\n'));
});

// ── Drag & Drop ────────────────────────────────────────────────────────────
const dropZone = document.getElementById('drop-zone');
const fileInput = document.getElementById('file-input');

dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('dragover'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('dragover');
  const f = e.dataTransfer.files[0];
  if (f) handleFile(f);
});
fileInput.addEventListener('change', () => {
  if (fileInput.files[0]) handleFile(fileInput.files[0]);
});

// ── Загрузка файла ─────────────────────────────────────────────────────────
async function handleFile(file) {
  showError('');
  showResult(false);
  showProgress(true, 'Загружаю файл…', 10);

  const formData = new FormData();
  formData.append('file', file);

  let prog = 10;
  const ticker = setInterval(() => {
    prog = Math.min(prog + 3, 85);
    document.getElementById('progress-fill').style.width = prog + '%';
    if (prog < 30) setProgressText('Загружаю файл…');
    else if (prog < 60) setProgressText('Отправляю в Deepgram…');
    else setProgressText('Распознаю речь…');
  }, 800);

  try {
    const resp = await fetch('/api/transcribe', { method: 'POST', body: formData });
    clearInterval(ticker);

    if (!resp.ok) {
      const err = await resp.json().catch(() => ({ error: 'Неизвестная ошибка сервера' }));
      showProgress(false);
      showError(err.error || `Ошибка сервера: ${resp.status}`);
      return;
    }

    showProgress(true, 'Готово!', 100);
    await new Promise(r => setTimeout(r, 400));
    showProgress(false);

    const data = await resp.json();
    currentResult = data;

    document.getElementById('result-title').textContent = data.original_name;
    document.getElementById('result-meta').textContent =
      `Длительность: ${fmtDuration(data.duration)}`;
    renderTranscriptInto(document.getElementById('transcript-box'), data.segments);
    showResult(true);

    await loadUsage();
    await loadHistory();
  } catch (e) {
    clearInterval(ticker);
    showProgress(false);
    showError('Нет соединения с сервером. Проверьте, что скрипт запущен.');
  }
}

// ── Рендер транскрипта ─────────────────────────────────────────────────────
function renderTranscriptInto(el, segments) {
  el.innerHTML = '';
  segments.forEach(seg => {
    const line = document.createElement('div');
    if (seg.type === 'pause') {
      line.className = 'pause-line';
    }
    line.textContent = seg.text;
    el.appendChild(line);
  });
}

// ── Кнопки ─────────────────────────────────────────────────────────────────
document.getElementById('btn-copy').addEventListener('click', () => {
  if (!currentResult) return;
  copyText(segmentsToText(currentResult.segments), document.getElementById('btn-copy'));
});

document.getElementById('btn-download').addEventListener('click', () => {
  if (!currentResult) return;
  downloadText(currentResult.original_name + '.txt', segmentsToText(currentResult.segments));
});

document.getElementById('btn-words').addEventListener('click', () => {
  if (!currentResult) return;
  downloadText(currentResult.original_name + '_words.txt', currentResult.word_lines.join('\n'));
});

function copyText(text, btn) {
  navigator.clipboard.writeText(text).then(() => {
    const orig = btn.textContent;
    btn.textContent = 'Скопировано ✓';
    setTimeout(() => btn.textContent = orig, 1500);
  }).catch(() => {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta);
    ta.select(); document.execCommand('copy'); document.body.removeChild(ta);
    const orig = btn.textContent;
    btn.textContent = 'Скопировано ✓';
    setTimeout(() => btn.textContent = orig, 1500);
  });
}

// ── Хелперы UI ─────────────────────────────────────────────────────────────
function showProgress(show, text='', pct=0) {
  document.getElementById('progress-area').style.display = show ? 'block' : 'none';
  if (text) setProgressText(text);
  if (pct) document.getElementById('progress-fill').style.width = pct + '%';
}
function setProgressText(t) { document.getElementById('progress-text').textContent = t; }
function showError(msg) {
  const el = document.getElementById('error-area');
  el.style.display = msg ? 'block' : 'none';
  el.textContent = msg;
}
function showResult(show) {
  document.getElementById('result-area').style.display = show ? 'block' : 'none';
}

// ── Инициализация ──────────────────────────────────────────────────────────
loadUsage();
loadHistory();
</script>
</body>
</html>
"""

# ─── HTTP-СЕРВЕР ──────────────────────────────────────────────────────────────
class Handler(http.server.BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        pass  # Тихий режим

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]

        if path == "/" or path == "/index.html":
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif path == "/api/usage":
            self.send_json(200, load_usage())

        elif path == "/api/history":
            self.send_json(200, load_history_list())

        elif path.startswith("/api/history/"):
            fname = urllib.parse.unquote(path[len("/api/history/"):])
            # Безопасность: только имя файла, без путей
            fname = os.path.basename(fname)
            try:
                data = load_history_item(fname)
                self.send_json(200, data)
            except Exception as e:
                self.send_json(404, {"error": str(e)})
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/api/transcribe":
            self.send_json(404, {"error": "Not found"})
            return

        content_type = self.headers.get("Content-Type", "")
        content_length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(content_length)

        # ── Парсинг multipart/form-data вручную ──────────────────────────────
        boundary = None
        for part in content_type.split(";"):
            part = part.strip()
            if part.startswith("boundary="):
                boundary = part[len("boundary="):].strip().encode()
                break

        if not boundary:
            self.send_json(400, {"error": "Неверный запрос: нет boundary"})
            return

        file_data, file_name = parse_multipart(raw_body, boundary)
        if not file_data:
            self.send_json(400, {"error": "Файл не получен"})
            return

        # ── Запрос к Deepgram ─────────────────────────────────────────────────
        api_key = get_api_key()
        params = urllib.parse.urlencode({
            "model": "nova-2",
            "language": "ru",
            "smart_format": "true",
            "punctuate": "true",
            "utterances": "true",
        })
        url = f"https://api.deepgram.com/v1/listen?{params}"

        req = urllib.request.Request(url, data=file_data, method="POST")
        req.add_header("Authorization", f"Token {api_key}")
        req.add_header("Content-Type", "audio/mpeg")   # Deepgram определит сам
        req.add_header("Content-Length", str(len(file_data)))

        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                resp_body = resp.read()
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if e.code == 401:
                self.send_json(401, {"error": "Неверный API-ключ Deepgram. Проверьте ключ в deepgram_key.txt."})
            elif e.code == 400:
                self.send_json(400, {"error": f"Deepgram не принял файл: {err_body[:300]}"})
            else:
                self.send_json(500, {"error": f"Deepgram ошибка {e.code}: {err_body[:300]}"})
            return
        except urllib.error.URLError as e:
            self.send_json(503, {"error": f"Нет соединения с Deepgram: {e.reason}"})
            return
        except Exception as e:
            self.send_json(500, {"error": f"Неожиданная ошибка: {e}"})
            return

        try:
            dg_json = json.loads(resp_body.decode("utf-8"))
        except Exception:
            self.send_json(500, {"error": "Не удалось разобрать ответ Deepgram"})
            return

        result, err = process_deepgram_response(dg_json, file_name)
        if err:
            self.send_json(422, {"error": err})
            return

        # ── Учёт расхода ─────────────────────────────────────────────────────
        add_usage(result["duration"])

        # ── Сохранение в историю ─────────────────────────────────────────────
        save_history(file_name, result)

        self.send_json(200, result)


def parse_multipart(body, boundary):
    """Минимальный парсер multipart/form-data для одного файла."""
    delim = b"--" + boundary
    parts = body.split(delim)
    for part in parts:
        if b"Content-Disposition" not in part:
            continue
        # Разделяем заголовки и тело
        if b"\r\n\r\n" in part:
            headers_raw, file_body = part.split(b"\r\n\r\n", 1)
        elif b"\n\n" in part:
            headers_raw, file_body = part.split(b"\n\n", 1)
        else:
            continue
        headers_str = headers_raw.decode("utf-8", errors="replace")
        if 'name="file"' not in headers_str and "filename=" not in headers_str:
            continue
        # Убираем завершающий CRLF
        if file_body.endswith(b"\r\n"):
            file_body = file_body[:-2]
        # Имя файла
        fname = "audio"
        for token in headers_str.split(";"):
            token = token.strip()
            if token.startswith("filename="):
                fname = token[9:].strip().strip('"')
        return file_body, fname
    return None, None


# ─── ЗАПУСК ───────────────────────────────────────────────────────────────────
def main():
    _ = get_api_key()   # Запросим ключ до старта сервера (если нужно)

    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://localhost:{PORT}"
    print(f"\n{'='*55}")
    print(f"  🎙  Транскрибатор запущен!")
    print(f"  Открываю браузер: {url}")
    print(f"  Для остановки нажмите Ctrl+C")
    print(f"{'='*55}\n")

    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Сервер остановлен.")


if __name__ == "__main__":
    main()
