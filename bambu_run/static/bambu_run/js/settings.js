// The Settings page: its tabs, and the look, which is saved in this browser.
(() => {
    const page = document.getElementById('bambu-settings');

    // ---------- tabs, with their name in the address ----------

    const tabs = [...page.querySelectorAll('[data-tab]')];
    const open = name => {
        const picked = tabs.find(tab => tab.dataset.tab === name) || tabs[0];
        tabs.forEach(tab => {
            const isPicked = tab === picked;
            tab.classList.toggle('active', isPicked);
            tab.setAttribute('aria-selected', String(isPicked));
            document.getElementById(`tab-${tab.dataset.tab}`).hidden = !isPicked;
        });
    };
    tabs.forEach(tab => tab.addEventListener('click', event => {
        event.preventDefault();
        history.replaceState(null, '', `#${tab.dataset.tab}`);
        open(tab.dataset.tab);
    }));
    window.addEventListener('hashchange', () => open(location.hash.slice(1)));
    open(location.hash.slice(1));

    // ---------- appearance ----------

    const offer = (name, value, save) => page.querySelectorAll(`input[name=${name}]`).forEach(input => {
        input.checked = input.value === value;
        input.addEventListener('change', () => save(input.value));
    });
    offer('layout', localStorage.getItem('bambu-run-ai-layout') || 'studio', value => {
        localStorage.setItem('bambu-run-ai-layout', value);
    });
    // A project with a look of its own doesn't have these themes
    if (window.bambuTheme) {
        document.getElementById('themes').hidden = false;
        offer('theme', window.bambuTheme.get(), window.bambuTheme.set);
        document.getElementById('themeToggle')?.addEventListener('click', () => {
            page.querySelectorAll('input[name=theme]').forEach(input => { input.checked = input.value === window.bambuTheme.get(); });
        });
    }
})();
