'use strict';
// 파일은 메모리로 복사하지 않고 브라우저 객체 URL로 재생한다.
const MAX_FILE_SIZE = 200 * 1024 * 1024;
const $ = (id) => document.getElementById(id);
let chosenFile = null;
let objectUrl = null;
let timer = null;
function showStage(stage) {
  ['upload-panel', 'loading-panel', 'result-panel'].forEach((id, i) => { $(id).hidden = i !== stage; });
  document.querySelectorAll('[data-step]').forEach((el, i) => {
    el.classList.toggle('active', i === stage);
    if (i === stage) el.setAttribute('aria-current', 'step'); else el.removeAttribute('aria-current');
  });
}
function showError(message) { $('error').textContent = message; $('error').hidden = false; }
function chooseFile(file) {
  if (!file) return;
  if (!/\.(wav|mp3|m4a)$/i.test(file.name)) { showError('WAV, MP3 또는 M4A 파일을 선택해 주세요.'); return; }
  if (file.size === 0 || file.size > MAX_FILE_SIZE) { showError('파일 크기는 0바이트 초과, 200MB 이하여야 합니다.'); return; }
  $('error').hidden = true;
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  chosenFile = file;
  objectUrl = URL.createObjectURL(file);
  $('player').src = objectUrl;
  $('filename').textContent = file.name;
  $('filesize').textContent = file.size < 1024 * 1024 ? `${(file.size / 1024).toFixed(1)} KB` : `${(file.size / 1024 / 1024).toFixed(1)} MB`;
  $('drop').hidden = true;
  $('selected').hidden = false;
  $('analyze').disabled = false;
  $('status').textContent = `${file.name} 파일을 선택했습니다.`;
}
$('drop').addEventListener('click', () => $('file').click());
$('change').addEventListener('click', () => { $('file').value = ''; $('file').click(); });
$('file').addEventListener('change', (event) => chooseFile(event.target.files[0]));
['dragenter','dragover'].forEach((event) => $('drop').addEventListener(event, (e) => { e.preventDefault(); $('drop').classList.add('drag'); }));
['dragleave','drop'].forEach((event) => $('drop').addEventListener(event, (e) => { e.preventDefault(); $('drop').classList.remove('drag'); }));
$('drop').addEventListener('drop', (event) => {
  if (event.dataTransfer.files.length !== 1) { showError('파일을 하나씩 올려 주세요.'); return; }
  chooseFile(event.dataTransfer.files[0]);
});
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => e.preventDefault());
$('player').addEventListener('error', () => {
  if (!chosenFile) return;
  $('analyze').disabled = true;
  showError('오디오를 재생할 수 없어요. 유효한 WAV, MP3 또는 M4A 파일을 선택해 주세요.');
});
$('analyze').addEventListener('click', () => {
  if (!chosenFile) return;
  $('player').pause();
  showStage(1);
  $('status').textContent = '데모 분석을 시작했습니다.';
  $('cancel').focus();
  timer = setTimeout(() => {
    timer = null;
    showStage(2);
    $('status').textContent = '데모 분석을 마쳤습니다. 실제 진단이 아닌 예시 결과입니다.';
    $('reset').focus();
  }, 3200);
});
$('cancel').addEventListener('click', () => { clearTimeout(timer); timer = null; showStage(0); $('analyze').focus(); $('status').textContent = '분석을 취소했습니다.'; });
$('reset').addEventListener('click', () => {
  clearTimeout(timer);
  timer = null;
  chosenFile = null;
  $('player').pause();
  $('player').removeAttribute('src');
  $('player').load();
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = null;
  $('file').value = '';
  $('selected').hidden = true;
  $('drop').hidden = false;
  $('error').hidden = true;
  $('analyze').disabled = true;
  showStage(0);
  $('drop').focus();
  $('status').textContent = '새 오디오 파일을 선택해 주세요.';
});
showStage(0);
