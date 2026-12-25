(() => {
  const language = document.documentElement.lang;
  const link = document.getElementById('language-switch');
  const base = link.getAttribute('href');
  try { localStorage.setItem('daggerheart-srd-language', language); } catch {}
  function update() {
    const active = document.querySelector('#index-nav [aria-current="location"]');
    const fragment = location.hash.slice(1);
    const target = document.getElementById(fragment);
    link.href = base + (target && target.closest('#srd-document') ? location.hash : active?.hash || '');
  }
  link.addEventListener('focus', update);
  link.addEventListener('pointerdown', update);
  link.addEventListener('click', update);
  update();
})();
