// Texts to copy, with the address this browser really uses.
(() => {
    const page = document.querySelector('[data-origin]');

    // Behind a proxy the server may not know that the outside address is https
    page.querySelectorAll('[data-copy-text]').forEach(element => {
        const texts = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        while (texts.nextNode()) texts.currentNode.data = texts.currentNode.data.replaceAll(page.dataset.origin, location.origin);
    });

    const isLocal = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
    page.querySelectorAll('[data-if-not-encrypted]').forEach(warning => {
        warning.hidden = location.protocol === 'https:' || isLocal;
    });

    page.addEventListener('click', async event => {
        const button = event.target.closest('[data-copy]');
        if (!button) return;
        const text = button.parentElement.querySelector('[data-copy-text]');
        getSelection().selectAllChildren(text);
        // The clipboard is only there on https and localhost
        if (navigator.clipboard) await navigator.clipboard.writeText(text.textContent);
        else document.execCommand('copy');
        button.innerHTML = '<i class="bi bi-check2"></i>';
        setTimeout(() => { button.innerHTML = '<i class="bi bi-copy"></i>'; }, 2000);
    });
})();
