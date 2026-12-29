/* A button that asks before it submits. Cancel sits where the button was, so a double click can't confirm by accident. */
document.addEventListener('click', event => {
    'use strict';
    const button = event.target.closest('[data-ask], [data-ask-cancel]');
    if (!button) return;
    const asking = button.matches('[data-ask]');
    const ask = button.form.querySelector('[data-ask]');
    const confirm = button.form.querySelector('[data-ask-confirm]');
    ask.hidden = asking;
    confirm.hidden = !asking;
    (asking ? confirm.querySelector('[data-ask-cancel]') : ask).focus();
});
