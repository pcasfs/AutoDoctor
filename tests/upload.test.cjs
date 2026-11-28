const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

// 실제 DOM 대신 이벤트와 화면 상태를 기록해 파일 선택 흐름을 검증한다.
function setup() {
  const elements = new Map();
  const get = (id) => {
    if (!elements.has(id)) elements.set(id, {
      hidden: false, disabled: true, events: {}, textContent: '',
      classList: { toggle() {}, add() {}, remove() {} },
      addEventListener(event, handler) { this.events[event] = handler; },
      setAttribute() {}, removeAttribute() {}, focus() {}, pause() {}, load() {},
    });
    return elements.get(id);
  };
  let complete;
  const context = {
    document: { getElementById: get, querySelectorAll: () => [] },
    window: { addEventListener() {} },
    URL: { createObjectURL: () => 'blob:test', revokeObjectURL() {} },
    setTimeout(handler) { complete = handler; return 1; },
    clearTimeout() { complete = undefined; },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../dist/app.js'), 'utf8'), context);
  return {
    get,
    select(name, size) { get('file').events.change({ target: { files: [{ name, size }] } }); },
    complete() { complete(); },
  };
}

test('60MB M4A를 선택하고 로딩 후 결과를 표시한다', () => {
  const app = setup();
  app.select('one-hour.m4a', 60 * 1024 * 1024);
  assert.equal(app.get('error').hidden, true);
  assert.equal(app.get('analyze').disabled, false);
  assert.equal(app.get('filesize').textContent, '60.0 MB');
  app.get('analyze').events.click();
  assert.equal(app.get('loading-panel').hidden, false);
  assert.equal(app.get('result-panel').hidden, true);
  app.complete();
  assert.equal(app.get('result-panel').hidden, false);
});

test('WAV, MP3, 대문자 M4A와 최대 200MB를 허용한다', () => {
  for (const name of ['record.wav', 'record.mp3', 'record.M4A']) {
    const app = setup();
    app.select(name, 200 * 1024 * 1024);
    assert.equal(app.get('analyze').disabled, false);
  }
});

test('200MB 초과, 빈 파일, 지원하지 않는 확장자를 거부한다', () => {
  for (const [name, size] of [['record.m4a', 200 * 1024 * 1024 + 1], ['empty.wav', 0], ['record.txt', 100]]) {
    const app = setup();
    app.select(name, size);
    assert.equal(app.get('error').hidden, false);
    assert.equal(app.get('analyze').disabled, true);
  }
});

test('재생 불가능한 오디오는 안내하고 분석을 막는다', () => {
  const app = setup();
  app.select('broken.m4a', 100);
  app.get('player').events.error();
  assert.equal(app.get('analyze').disabled, true);
  assert.match(app.get('error').textContent, /M4A/);
});
