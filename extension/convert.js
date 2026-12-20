// Settings live in chrome.storage; localStorage lets this page also run as a plain web page for testing.
const store = globalThis.chrome?.storage?.local;
const getSettings = async () =>
  store ? await store.get(['api', 'key']) : { api: localStorage.api, key: localStorage.key };
const saveSettings = async s => (store ? store.set(s) : Object.assign(localStorage, s));

const $ = id => document.getElementById(id);
const status = (msg, isError = false) => { $('status').textContent = msg; $('status').className = isError ? 'error' : ''; };

function download(name, blob) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 60_000);
}

async function convert(file) {
  const { api, key } = await getSettings();
  if (!api || !key) { $('settings').open = true; return status('Enter the API address and key under Settings first.', true); }

  const head = new Uint8Array(await file.slice(0, 4).arrayBuffer());
  const kind = String.fromCharCode(...head) === '%PDF' ? 'pdf' : String.fromCharCode(...head) === 'MThd' ? 'midi' : null;
  if (!kind) return status(`${file.name} is not a PDF or MIDI file.`, true);

  status(kind === 'pdf' ? `Reading the music in ${file.name}… this takes 1–3 minutes.` : `Converting ${file.name}…`);
  let res, body;
  try {
    res = await fetch(`${api.replace(/\/+$/, '')}/convert/${kind}?name=${encodeURIComponent(file.name)}`, {
      method: 'POST', headers: { Authorization: `Bearer ${key}` }, body: file,
    });
    body = await res.json();
  } catch (e) {
    return status(`Could not reach the API: ${e.message}`, true);
  }
  if (!res.ok) return status(`Conversion failed (${res.status}): ${body.error ?? 'unknown error'}`, true);

  download(`${body.name}.musicxml`, new Blob([body.musicxml], { type: 'application/vnd.recordare.musicxml+xml' }));
  if (body.midi) download(`${body.name}.mid`, new Blob([Uint8Array.from(atob(body.midi), c => c.charCodeAt(0))], { type: 'audio/midi' }));
  status(`Done: ${body.name}.musicxml${body.midi ? ` and ${body.name}.mid` : ''} downloaded.` +
         (body.warnings?.length ? `\nCheck these spots against the original:\n• ${body.warnings.join('\n• ')}` : ''));
}

(async () => {
  const s = await getSettings();
  $('api').value = s.api ?? ''; $('key').value = s.key ?? '';
  if (!s.api || !s.key) $('settings').open = true;
})();
$('save').onclick = async () => { await saveSettings({ api: $('api').value.trim(), key: $('key').value.trim() }); status('Settings saved.'); };
$('drop').onclick = () => $('file').click();
$('drop').onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } };
$('file').onchange = () => $('file').files[0] && convert($('file').files[0]);
$('drop').ondragover = e => { e.preventDefault(); $('drop').classList.add('over'); };
$('drop').ondragleave = () => $('drop').classList.remove('over');
$('drop').ondrop = e => { e.preventDefault(); $('drop').classList.remove('over'); if (e.dataTransfer.files[0]) convert(e.dataTransfer.files[0]); };
