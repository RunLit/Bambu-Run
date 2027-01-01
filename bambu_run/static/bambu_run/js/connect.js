// The connect page: shows the steps of one agent, and tells when it has connected.
(() => {
    const page = document.getElementById('connect');
    const steps = document.getElementById('connect-steps');
    const KEY = 'bambu-run-agent';

    page.querySelectorAll('[data-if-http]').forEach(part => { if (location.protocol === 'https:') part.remove(); });

    const pick = app => {
        page.querySelectorAll('[data-pick]').forEach(button => {
            button.setAttribute('aria-pressed', String(button.dataset.pick === app));
        });
        page.querySelectorAll('section[data-app]').forEach(setup => { setup.hidden = setup.dataset.app !== app; });
        const impossible = page.querySelector(`[data-not-possible="${app}"]`);
        page.querySelectorAll('[data-not-possible]').forEach(note => { note.hidden = note !== impossible; });
        steps.hidden = Boolean(impossible);
        page.querySelectorAll('input[name=app]').forEach(input => { input.value = app; });
        const name = page.querySelector('input[name=name]');
        if (name) {
            const isOther = app === 'other';
            name.closest('[data-only-other]').hidden = !isOther;
            name.required = isOther;
            name.value = isOther ? '' : page.querySelector(`[data-pick="${app}"]`).textContent;
        }
        localStorage.setItem(KEY, app);
    };

    document.getElementById('connect-apps').addEventListener('click', event => {
        const button = event.target.closest('[data-pick]');
        if (button) pick(button.dataset.pick);
    });
    const known = [...page.querySelectorAll('[data-pick]')].map(button => button.dataset.pick);
    pick([page.dataset.app, localStorage.getItem(KEY)].find(app => known.includes(app)) || known[0]);

    const wait = document.getElementById('connect-wait');
    if (!wait) return;
    const timer = setInterval(async () => {
        if (document.hidden) return;
        const response = await fetch(wait.dataset.url).catch(() => null);
        if (!response?.ok || !(await response.json()).is_used) return;
        clearInterval(timer);
        wait.textContent = 'Connected. Your agent can use Bambu Run now.';
        document.getElementById('connect-setup').classList.add('is-done');
        document.getElementById('connect-test').classList.add('is-done');
    }, 3000);
})();
