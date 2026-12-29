/* Stock page: search, sort, unsaved changes to the counts, the Add Stock window, and saving without a full reload. */
(function () {
    'use strict';

    const byId = id => document.getElementById(id);
    const productRows = () => [...document.querySelectorAll('[data-stock-row]')];
    const collapsed = new Set();   // product keys
    const folded = new Set();      // materials
    const foldedHits = new Set();  // materials folded while searching: a new search shows all it finds
    const pending = new Map();     // product key -> boxes more or less, not saved yet
    const sort = {column: 'product', descending: false};
    let busy = false, onlyRunningOut = false;

    function showError(box, text) {
        box.textContent = text;
        box.hidden = !text;
        if (text) box.scrollIntoView({block: 'center'});
    }

    /* Draw one row with its unsaved change. The saved count may have dropped meanwhile, but never goes below zero. */
    function drawCount(row) {
        const key = row.dataset.stockRow, saved = Number(row.dataset.sealed);
        const change = Math.max(pending.get(key) || 0, -saved);
        if (change) pending.set(key, change); else pending.delete(key);

        const count = row.querySelector('[data-stock-sealed]'), less = row.querySelector('[data-stock-step="-1"]');
        count.textContent = saved + change;
        count.classList.toggle('stock-changed', change !== 0);
        count.classList.toggle('stock-zero', saved + change === 0 && !change);
        row.querySelector('[data-stock-total]').textContent = saved + change + Number(row.dataset.opened);
        if (less) less.disabled = saved + change === 0;
    }

    const searchWords = () => byId('stock-search').value.toLowerCase().split(/\s+/).filter(Boolean);
    const foldedNow = () => onlyRunningOut || searchWords().length || byId('stock-type').value ? foldedHits : folded;

    function isFound(row) {
        const text = row.dataset.text.toLowerCase(), type = byId('stock-type').value;
        if (onlyRunningOut && !('runningOut' in row.dataset)) return false;
        return (!type || row.dataset.type === type) && searchWords().every(word => text.includes(word));
    }

    function drawVisible(row) {
        row.hidden = !isFound(row) || foldedNow().has(row.dataset.material);
        const toggle = row.querySelector('[data-stock-toggle]');
        if (!toggle) return;
        const isOpen = !collapsed.has(row.dataset.stockRow);
        toggle.setAttribute('aria-expanded', isOpen);
        row.nextElementSibling.hidden = row.hidden || !isOpen;
    }

    /* Add up the products found under a heading, folded or not, with their unsaved changes. */
    function drawHeading(heading) {
        const rows = productRows().filter(row => row.dataset.material === heading.dataset.stockGroup && isFound(row));
        const sum = count => rows.reduce((total, row) => total + count(row), 0);
        const sealed = sum(row => Number(row.dataset.sealed) + (pending.get(row.dataset.stockRow) || 0));
        const opened = sum(row => Number(row.dataset.opened));
        const totals = {sealed, opened, total: sealed + opened};
        heading.querySelectorAll('[data-stock-sum]').forEach(cell => {
            cell.textContent = totals[cell.dataset.stockSum];
        });
        heading.hidden = !rows.length;
        heading.querySelector('[data-stock-fold]')
            .setAttribute('aria-expanded', !foldedNow().has(heading.dataset.stockGroup));
    }

    function draw() {
        productRows().forEach(row => {
            drawCount(row);
            drawVisible(row);
        });
        document.querySelectorAll('[data-stock-group]').forEach(drawHeading);
        document.querySelector('[data-stock-running-out]').setAttribute('aria-pressed', onlyRunningOut);
        const apply = byId('stock-apply-open');
        if (!apply) return;  // read-only page
        apply.disabled = !pending.size;
        apply.textContent = pending.size ? `Apply (${pending.size})` : 'Apply';
        byId('stock-cancel').hidden = !pending.size;
    }

    const compare = (a, b) => typeof a === 'number' ? a - b : a.localeCompare(b);

    /* What to sort some products by, one or a whole material: its name, or its saved counts added up. */
    function sortValue(rows, name) {
        const sum = field => rows.reduce((total, row) => total + Number(row.dataset[field]), 0);
        return {
            product: name, sealed: sum('sealed'), opened: sum('opened'), total: sum('sealed') + sum('opened'),
        }[sort.column];
    }

    /* Sort {name, rows} items by the chosen column. Equal ones go by name. */
    function sorted(items) {
        return items.map(item => ({...item, value: sortValue(item.rows, item.name)})).sort((a, b) =>
            (sort.descending ? -1 : 1) * compare(a.value, b.value) || compare(a.name, b.name));
    }

    /* Order the materials, then the products inside each. Unsaved changes don't count, so rows never jump away. */
    function sortRows() {
        const products = productRows(), body = byId('stock-rows');
        const spoolsOf = new Map(products.map(row => [row, row.nextElementSibling]));
        const materials = [...document.querySelectorAll('[data-stock-group]')].map(heading => {
            const name = heading.dataset.stockGroup;
            return {heading, name, rows: products.filter(row => row.dataset.material === name)};
        });
        sorted(materials).forEach(material => {
            body.append(material.heading);
            sorted(material.rows.map(row => ({name: row.dataset.sortProduct, rows: [row]}))).forEach(({rows: [row]}) => {
                body.append(row, ...(row.querySelector('[data-stock-toggle]') ? [spoolsOf.get(row)] : []));
            });
        });
        document.querySelectorAll('[data-stock-sort]').forEach(header => {
            const isSorted = header.dataset.stockSort === sort.column;
            const icon = !isSorted ? 'bi-chevron-expand opacity-50' : sort.descending ? 'bi-chevron-down' : 'bi-chevron-up';
            header.querySelector('i').className = `bi ${icon} small ms-1`;
            if (isSorted) header.setAttribute('aria-sort', sort.descending ? 'descending' : 'ascending');
            else header.removeAttribute('aria-sort');
        });
    }

    /* Put the updated parts of the page in place. Unsaved changes stay. */
    function swapIn(page) {
        const showsChanges = Boolean(byId('stock-changes')?.open);
        document.querySelectorAll('[data-stock-live]').forEach(part => part.replaceWith(page.getElementById(part.id)));
        if (byId('stock-changes')) byId('stock-changes').open = showsChanges;
        const type = byId('stock-type'), chosen = type.value;
        type.replaceChildren(...page.getElementById('stock-type').children);
        type.value = chosen;
        if (type.selectedIndex < 0) type.value = '';
        const keys = new Set(productRows().map(row => row.dataset.stockRow));
        [...pending.keys()].filter(key => !keys.has(key)).forEach(key => pending.delete(key));
        sortRows();
        draw();
    }

    const parse = async response => new DOMParser().parseFromString(await response.text(), 'text/html');

    /* Post a form, then swap in the updated parts of the page. Returns an error text, or '' when it worked. */
    async function send(form) {
        const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
        if (response.status === 400 && (response.headers.get('Content-Type') || '').includes('json')) {
            const errors = (await response.json()).errors;
            return Object.values(errors).flat().join(' ');
        }
        if (!response.ok) return 'That could not be saved. Reload the page and try again.';

        const page = await parse(response);
        if (!page.querySelector('[data-stock-live]')) {
            window.location.href = response.url;  // logged out, or not allowed
            return '';
        }
        if (form.id === 'stock-apply-form') pending.clear();
        swapIn(page);
        return '';
    }

    async function submit(form, errorBox) {
        if (busy) return false;
        busy = true;
        try {
            const error = await send(form);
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
        submit(event.target, byId('stock-error'));
    });

    document.addEventListener('click', event => {
        const step = event.target.closest('[data-stock-step]'), toggle = event.target.closest('[data-stock-toggle]');
        const header = event.target.closest('[data-stock-sort] button'), fold = event.target.closest('[data-stock-fold]');
        if (step) {
            const key = step.closest('[data-stock-row]').dataset.stockRow;
            pending.set(key, (pending.get(key) || 0) + Number(step.dataset.stockStep));
            draw();
        } else if (toggle) {
            const key = toggle.closest('[data-stock-row]').dataset.stockRow;
            if (!collapsed.delete(key)) collapsed.add(key);
            draw();
        } else if (event.target.closest('[data-stock-running-out]')) {
            onlyRunningOut = !onlyRunningOut;
            foldedHits.clear();
            draw();
        } else if (fold) {
            const material = fold.closest('[data-stock-group]').dataset.stockGroup, closed = foldedNow();
            if (!closed.delete(material)) closed.add(material);
            draw();
        } else if (header) {
            const column = header.parentElement.dataset.stockSort;
            sort.descending = column === sort.column && !sort.descending;
            sort.column = column;
            sortRows();
        }
    });

    byId('stock-expand').addEventListener('click', () => {
        [collapsed, folded, foldedHits].forEach(closed => closed.clear());
        draw();
    });
    byId('stock-collapse').addEventListener('click', () => {
        productRows().forEach(row => {
            collapsed.add(row.dataset.stockRow);
            folded.add(row.dataset.material);
            foldedHits.add(row.dataset.material);
        });
        draw();
    });
    ['stock-search', 'stock-type'].forEach(id => byId(id).addEventListener('input', () => {
        foldedHits.clear();
        draw();
    }));
    const pageHeader = document.querySelector('.header-sticky');
    if (pageHeader) document.querySelector('.stock-toolbar').style.top = `${pageHeader.offsetHeight}px`;
    sortRows();
    draw();

    const applyForm = byId('stock-apply-form');
    if (!applyForm) return;  // read-only page

    /* The Apply window: say what changes, and put the same changes in the form. */
    function describe(row) {
        const key = row.dataset.stockRow, saved = Number(row.dataset.sealed), change = pending.get(key);
        const item = document.createElement('li'), name = document.createElement('span');
        const counts = document.createElement('b'), input = document.createElement('input');
        item.className = 'd-flex justify-content-between gap-3 py-1';
        name.textContent = row.dataset.name;
        counts.className = 'text-nowrap';
        counts.textContent = `${saved} → ${saved + change}`;
        Object.assign(input, {type: 'hidden', name: key, value: change});
        item.append(name, counts, input);
        return item;
    }

    byId('stock-apply').addEventListener('show.coreui.modal', () => {
        const changed = productRows().filter(row => pending.has(row.dataset.stockRow));
        byId('stock-apply-list').replaceChildren(...changed.map(describe));
    });
    applyForm.addEventListener('submit', async event => {
        event.preventDefault();
        const saved = await submit(applyForm, byId('stock-error'));
        coreui.Modal.getInstance(byId('stock-apply')).hide();
        if (saved) return;
        try {
            const page = await parse(await fetch(window.location.href));
            if (page.querySelector('[data-stock-live]')) swapIn(page);  // show the counts as they are now
        } catch (error) { /* offline: the message is already on the page */ }
    });
    byId('stock-cancel').addEventListener('click', () => { pending.clear(); draw(); });
    window.addEventListener('beforeunload', event => {
        if (!pending.size) return;
        event.preventDefault();
        event.returnValue = true;  // older browsers
    });

    const form = byId('stock-add-form');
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
        const button = optionButton([swatch, product.name, count], () => { picked = product; drawPicker(); });
        button.classList.toggle('active', picked === product);
        button.setAttribute('aria-pressed', picked === product);
        return button;
    }

    function drawPicker() {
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
        drawPicker();
        form.elements[name ? 'type' : 'color_name'].focus();
    }

    function reset() {
        products = JSON.parse(byId('stock-products').textContent);
        picked = null;
        creating = false;
        form.reset();
        showError(byId('stock-add-error'), '');
        drawPicker();
    }

    find.addEventListener('input', () => { picked = null; drawPicker(); });
    find.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
    byId('stock-back').addEventListener('click', () => { creating = false; drawPicker(); find.focus(); });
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
        const saved = await submit(form, byId('stock-add-error'));
        fields.disabled = !creating;
        if (saved) coreui.Modal.getInstance(byId('stock-add')).hide();
    });
})();
