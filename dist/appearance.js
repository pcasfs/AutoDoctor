'use strict';
// 화면 폭이나 폰트가 바뀌어도 단계 표시 아래 선에서 흰색이 되도록 맞춘다.
(() => {
  const steps = document.querySelector('.steps');
  const intro = document.querySelector('.intro');
  function alignGradient() {
    const end = steps.getBoundingClientRect().bottom + window.scrollY;
    document.body.style.setProperty('--gradient-end', `${end}px`);
  }
  alignGradient();
  window.addEventListener('resize', alignGradient);
  if (document.fonts) document.fonts.ready.then(alignGradient);
  if (typeof ResizeObserver !== 'undefined') {
    const observer = new ResizeObserver(alignGradient);
    observer.observe(intro);
    observer.observe(steps);
  }
})();
