// The Settings page: show the address this browser really uses, and copy buttons.
(() => {
    const page = document.getElementById('bambu-settings');

    // Behind a proxy the server may not know that the outside address is https
    page.querySelectorAll('[data-copy-text]').forEach(input => {
        input.value = input.value.replaceAll(page.dataset.origin, location.origin);
    });

    const isLocal = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
    page.querySelectorAll('[data-if-not-encrypted]').forEach(warning => {
        warning.hidden = location.protocol === 'https:' || isLocal;
    });

    page.addEventListener('click', async event => {
        const button = event.target.closest('[data-copy]');
        if (!button) return;
        const input = button.parentElement.querySelector('[data-copy-text]');
        input.select();
        // The clipboard is only there on https and localhost
        if (navigator.clipboard) await navigator.clipboard.writeText(input.value);
        else document.execCommand('copy');
        button.innerHTML = '<i class="bi bi-check2"></i> Copied';
        setTimeout(() => { button.innerHTML = '<i class="bi bi-copy"></i> Copy'; }, 2000);
    });
})();
