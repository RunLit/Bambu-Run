// The frame of AI Tool: the menu on the left, and what the printers do now.
(() => {
    const root = document.documentElement;
    const tool = document.getElementById('tool');
    const open = document.getElementById('tool-open');

    document.getElementById('tool-collapse').addEventListener('click', () => {
        if (tool.classList.contains('is-open')) return showMenu(false);
        root.dataset.aiSide = root.dataset.aiSide === 'open' ? 'strip' : 'open';
        localStorage.setItem('bambu-run-ai-side', root.dataset.aiSide);
    });

    // On a phone the menu slides over the page
    const showMenu = isOpen => {
        tool.classList.toggle('is-open', isOpen);
        open.setAttribute('aria-expanded', String(isOpen));
    };
    open.addEventListener('click', () => showMenu(true));
    document.getElementById('tool-scrim').addEventListener('click', () => showMenu(false));
    document.addEventListener('keydown', event => { if (event.key === 'Escape') showMenu(false); });

    const back = document.getElementById('tool-back');
    setInterval(async () => {
        if (document.hidden) return;
        const response = await fetch(tool.dataset.statusUrl).catch(() => null);
        if (!response?.ok || response.redirected) return;
        const status = await response.json();
        back.querySelector('small').textContent = status.text;
        back.title = `Back to the dashboard. ${status.text}`;
        back.style.setProperty('--done', `${status.percent}%`);
        back.toggleAttribute('data-paused', status.is_paused);
    }, 60000);
})();
