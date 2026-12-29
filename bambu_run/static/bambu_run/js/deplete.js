/* Deplete asks in a window first. Its confirm button then submits the form of the spool that was pressed. */
document.addEventListener('show.coreui.modal', event => {
    'use strict';
    if (event.target.id !== 'deplete-dialog') return;
    const button = event.relatedTarget;
    document.getElementById('deplete-name').textContent = button.dataset.spool;
    document.getElementById('deplete-confirm').setAttribute('form', button.form.id);
});
document.addEventListener('shown.coreui.modal', event => {
    if (event.target.id === 'deplete-dialog') document.getElementById('deplete-confirm').focus();
});
