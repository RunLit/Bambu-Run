/* Stock page: search, the Add Stock window, and saving without a full page reload. */
(function () {
    'use strict';

    const byId = id => document.getElementById(id);
    const openProducts = new Set();
    let busy = false;

    function showError(box, text) {
        box.textContent = text;
        box.hidden = !text;
    }

    function filterRows() {
        const words = byId('stock-search').value.toLowerCase().split(/\s+/).filter(Boolean);
        const type = byId('stock-type').value;
        document.querySelectorAll('[data-stock-row]').forEach(row => {
            const text = row.dataset.text.toLowerCase();
            row.hidden = (type && row.dataset.type !== type) || !words.every(word => text.includes(word));
            const toggle = row.querySelector('[data-stock-toggle]');
            if (!toggle) return;
            const isOpen = openProducts.has(row.dataset.stockRow);
            toggle.setAttribute('aria-expanded', isOpen);
            row.nextElementSibling.hidden = row.hidden || !isOpen;
        });
        document.querySelectorAll('[data-stock-group]').forEach(group => {
            group.hidden = !group.querySelector('[data-stock-row]:not([hidden])');
        });
    }

    /* Post a form, then swap in the updated parts of the page. Returns an error text, or '' when it worked. */
    async function send(form, submitter) {
        const data = new FormData(form);
        if (submitter && submitter.name) data.set(submitter.name, submitter.value);
        const response = await fetch(form.action, {method: 'POST', body: data});
        if (response.status === 400 && (response.headers.get('Content-Type') || '').includes('json')) {
            const errors = (await response.json()).errors;
            return Object.values(errors).flat().join(' ');
        }
        if (!response.ok) return 'That could not be saved. Reload the page and try again.';

        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        if (!page.querySelector('[data-stock-live]')) {
            window.location.href = response.url;  // logged out, or not allowed
            return '';
        }
        const showsChanges = Boolean(byId('stock-changes')?.open);
        document.querySelectorAll('[data-stock-live]').forEach(part => part.replaceWith(page.getElementById(part.id)));
        if (byId('stock-changes')) byId('stock-changes').open = showsChanges;
        const type = byId('stock-type'), chosen = type.value;
        type.replaceChildren(...page.getElementById('stock-type').children);
        type.value = chosen;
        if (type.selectedIndex < 0) type.value = '';
        filterRows();
        return '';
    }

    async function submit(form, submitter, errorBox) {
        if (busy) return false;
        busy = true;
        try {
            const error = await send(form, submitter);
            showError(errorBox, error);
            return !error;
        } catch (error) {
            showError(errorBox, 'Could not reach Bambu Run. Check the connection and try again.');
            return false;
        } finally {
            busy = false;
        }
    }

    document.addEventListener('submit', event => {
        if (!event.target.matches('[data-stock-form]')) return;
        event.preventDefault();
        submit(event.target, event.submitter, byId('stock-error'));
    });

    document.addEventListener('click', event => {
        const toggle = event.target.closest('[data-stock-toggle]');
        if (!toggle) return;
        const name = toggle.closest('[data-stock-row]').dataset.stockRow;
        if (!openProducts.delete(name)) openProducts.add(name);
        filterRows();
    });

    byId('stock-search').addEventListener('input', filterRows);
    byId('stock-type').addEventListener('input', filterRows);
    filterRows();

    const form = byId('stock-add-form');
    if (!form) return;  // read-only page

    const find = byId('stock-find-text'), list = byId('stock-options'), fields = byId('stock-new');
    let products = [], picked = null, creating = false;

    function optionButton(content, onClick) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'list-group-item list-group-item-action d-flex align-items-center gap-2';
        button.append(...content);
        button.addEventListener('click', onClick);
        return button;
    }

    function productButton(product) {
        const swatch = document.createElement('span');
        swatch.className = 'stock-swatch stock-swatch-sm';
        swatch.style.backgroundColor = product.hex;
        const count = document.createElement('small');
        count.className = 'ms-auto';
        count.textContent = product.sealed === null ? '' : `${product.sealed} sealed`;
        const button = optionButton([swatch, product.name, count], () => { picked = product; draw(); });
        button.classList.toggle('active', picked === product);
        button.setAttribute('aria-pressed', picked === product);
        return button;
    }

    function draw() {
        const text = find.value.trim(), words = text.toLowerCase().split(/\s+/).filter(Boolean);
        const scroll = list.scrollTop;
        byId('stock-find').hidden = creating;
        fields.hidden = fields.disabled = !creating;
        byId('stock-save').disabled = !creating && !picked;
        byId('stock-save').textContent = creating ? 'Create and add to stock' : 'Add to stock';

        const hits = products.filter(product => words.every(word => product.name.toLowerCase().includes(word)));
        const icon = document.createElement('i');
        icon.className = 'bi bi-plus-circle';
        const create = optionButton([icon, text ? `Create "${text}"` : 'Not listed? Create it'], () => startCreating(text));
        create.classList.add('stock-create');
        list.replaceChildren(...hits.map(productButton), create);
        list.scrollTop = scroll;
    }

    function startCreating(name) {
        creating = true;
        picked = null;
        form.elements.brand.value = form.dataset.defaultBrand;
        form.elements.type.value = '';
        form.elements.sub_type.value = '';
        form.elements.color_name.value = name;
        draw();
        form.elements[name ? 'type' : 'color_name'].focus();
    }

    function reset() {
        products = JSON.parse(byId('stock-products').textContent);
        picked = null;
        creating = false;
        form.reset();
        showError(byId('stock-add-error'), '');
        draw();
    }

    find.addEventListener('input', () => { picked = null; draw(); });
    find.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
    byId('stock-back').addEventListener('click', () => { creating = false; draw(); find.focus(); });
    byId('stock-add').addEventListener('show.coreui.modal', reset);
    byId('stock-add').addEventListener('shown.coreui.modal', () => find.focus());

    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (!creating && !picked) return;
        form.elements.filament_color.value = picked && picked.id !== null ? picked.id : '';
        if (picked && picked.id === null) {  // an opened spool that isn't in the catalogue yet
            fields.disabled = false;
            form.elements.brand.value = picked.brand;
            form.elements.type.value = picked.type;
            form.elements.sub_type.value = picked.sub_type;
            form.elements.color_name.value = picked.color_name;
            form.elements.color_hex.value = picked.hex;
        }
        const saved = await submit(form, null, byId('stock-add-error'));
        fields.disabled = !creating;
        if (saved) coreui.Modal.getInstance(byId('stock-add')).hide();
    });
})();
