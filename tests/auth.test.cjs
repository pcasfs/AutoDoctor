const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { runInNewContext } = require('node:vm');

const authScript = readFileSync(join(__dirname, '../dist/auth.js'), 'utf8');
const apiBase = 'https://example.execute-api.us-east-1.amazonaws.com';
const demoCode = 'a'.repeat(64);

function openPage(status) {
  const dom = new Map();
  const requests = [];
  let reloaded = false;
  const window = {
    CAR_DOCTOR_CONFIG: { apiBase },
    location: { hostname: 'test.example.com', reload() { reloaded = true; } },
  };
  const get = (id) => {
    if (!dom.has(id)) dom.set(id, {
      value: '', hidden: true, disabled: false, focus() {},
      addEventListener(event, handler) { this[event] = handler; },
    });
    return dom.get(id);
  };
  runInNewContext(authScript, {
    window, document: { getElementById: get }, AbortSignal,
    fetch: async (url, options) => {
      requests.push({ url, options });
      return { ok: status === 200, status };
    },
  });
  return { window, get, requests, reloaded: () => reloaded };
}

test('시연 코드 확인을 통과하면 업로드 화면이 열리고 시연 종료가 코드를 지운다', async () => {
  const app = openPage(200);
  assert.equal(app.get('app-card').hidden, true);
  app.get('demo-code').value = ` ${demoCode} `;
  await app.get('auth-form').submit({ preventDefault() {} });
  const [request] = app.requests;
  assert.equal(request.url, `${apiBase}/auth-check`);
  assert.equal(request.options.headers.Authorization, `Bearer ${demoCode}`);
  assert.equal(request.options.redirect, 'error');
  assert.equal(app.get('app-card').hidden, false);
  assert.equal(app.get('demo-code').value, '');
  assert.equal(app.window.carDoctorAuth.getToken(), demoCode);
  app.get('sign-out').click();
  assert.equal(app.window.carDoctorAuth.getToken(), null);
  assert.equal(app.reloaded(), true);
});

test('시연 코드가 거절되면 업로드 화면이 잠겨 있다', async () => {
  const app = openPage(403);
  app.get('demo-code').value = demoCode;
  await app.get('auth-form').submit({ preventDefault() {} });
  assert.equal(app.get('app-card').hidden, true);
  assert.equal(app.window.carDoctorAuth.getToken(), null);
  assert.match(app.get('auth-message').textContent, /올바르지 않거나/);
});
