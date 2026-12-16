'use strict';

(() => {
  const config = window.CAR_DOCTOR_CONFIG;
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);
  const panel = document.getElementById('auth-panel');
  const card = document.getElementById('app-card');
  const form = document.getElementById('auth-form');
  const input = document.getElementById('demo-code');
  const submit = document.getElementById('sign-in');
  const signOut = document.getElementById('sign-out');
  const message = document.getElementById('auth-message');
  const prompt = '공유받은 시연 코드를 입력해 주세요.';
  let token = null;

  if (!config && local) {
    card.hidden = false;
    return;
  }
  panel.hidden = false;
  if (!config || !/^https:\/\/[a-z0-9]+\.execute-api\.us-east-1\.amazonaws\.com(?:\/[\w-]+)?$/.test(config.apiBase)) {
    form.hidden = true;
    message.textContent = '배포 설정을 확인해 주세요.';
    return;
  }

  function requireLogin(text) {
    token = null;
    input.value = '';
    card.hidden = true;
    panel.hidden = false;
    message.textContent = text;
    input.focus();
  }

  async function unlock(event) {
    event.preventDefault();
    if (submit.disabled) return;
    const code = input.value.trim();
    if (!/^[a-f0-9]{64}$/.test(code)) {
      message.textContent = '시연 코드 전체를 복사해 다시 입력해 주세요.';
      return;
    }
    submit.disabled = true;
    message.textContent = '시연 코드를 확인하고 있어요.';
    try {
      const response = await fetch(`${config.apiBase}/auth-check`, {
        headers: { Authorization: `Bearer ${code}` },
        redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(12000),
      });
      if (response.status === 401 || response.status === 403) {
        requireLogin('시연 코드가 올바르지 않거나 사용 기간이 지났어요.');
      } else if (response.ok) {
        token = code;
        input.value = '';
        panel.hidden = true;
        card.hidden = false;
        signOut.hidden = false;
        signOut.focus();
      } else {
        message.textContent = '시연 코드를 확인할 수 없어요. 잠시 후 다시 시도해 주세요.';
      }
    } catch (_) {
      message.textContent = '연결이 지연되고 있어요. 잠시 후 다시 시도해 주세요.';
    } finally {
      submit.disabled = false;
    }
  }

  window.carDoctorAuth = { apiBase: config.apiBase, getToken: () => token, requireLogin };
  form.addEventListener('submit', unlock);
  signOut.addEventListener('click', () => {
    requireLogin(prompt);
    window.location.reload();
  });
  message.textContent = prompt;
})();
