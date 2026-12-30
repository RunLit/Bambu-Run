// The chat page: sends a message, shows the answer while it comes in, and asks before something is added.
(() => {
    const { render, make } = window.bambuMarkdown;
    const log = document.getElementById('chat-log');
    const form = document.getElementById('chat-form');
    const start = document.getElementById('chat-start');
    const history = JSON.parse(document.getElementById('chat-history').textContent);

    document.getElementById('chat-list-toggle').addEventListener('click', event => {
        const isOpen = document.getElementById('chat-list').classList.toggle('is-open');
        event.currentTarget.setAttribute('aria-expanded', String(isOpen));
    });

    // ---------- showing ----------

    const steps = {};
    let bubble = null;

    /** Adds to the log, and stays at the end if the reader is there. */
    const show = element => {
        const isAtEnd = window.innerHeight + window.scrollY > document.body.scrollHeight - 150;
        if (element) log.append(element);
        if (isAtEnd) window.scrollTo({ top: document.body.scrollHeight });
    };

    const showUser = text => show(make('div', 'chat-user', text));

    const showText = text => {
        if (!bubble) { bubble = { text: '', element: make('div', 'chat-ai') }; show(bubble.element); }
        bubble.text += text;
        if (bubble.isDrawing) return;
        bubble.isDrawing = true;
        const drawn = bubble;
        requestAnimationFrame(() => {
            drawn.isDrawing = false;
            drawn.element.replaceChildren(render(drawn.text));
            show();
        });
    };

    /** "bambu_query_data" -> "Query data" */
    const name = call => {
        const words = call.name.split('_').slice(1).join(' ') || call.name;
        return words[0].toUpperCase() + words.slice(1);
    };
    const icon = name => make('i', `bi bi-${name}`);

    const showCalls = calls => {
        bubble = null;
        calls.forEach(call => {
            const summary = make('summary', '', icon('hourglass-split'), ` ${name(call)}`);
            const step = make('details', 'chat-step', summary, make('pre', '', JSON.stringify(call.arguments, null, 1)));
            steps[call.id] = { step, summary, call };
            show(step);
        });
    };

    const showResults = results => results.forEach(result => {
        const { step, summary, call } = steps[result.id] || {};
        if (!step) return;
        let answer = null;
        try { answer = JSON.parse(result.text); } catch { /* an error is plain text */ }
        summary.replaceChildren(icon(result.is_error ? 'exclamation-circle' : 'check2'), ` ${name(call)}`);
        if (result.is_error) summary.append(`: ${result.text}`);
        else if (answer && typeof answer.added === 'string') {
            summary.append(`: ${answer.added} `);
            if (typeof answer.page === 'string' && window.bambuMarkdown.isSafe(answer.page)) {
                const link = make('a', '', 'Show');
                link.href = answer.page;
                summary.append(link);
            }
        }
        step.append(make('pre', '', answer ? JSON.stringify(answer, null, 1) : result.text));
    });

    const showConfirm = calls => {
        const adds = calls.filter(call => call.is_add);
        const items = adds.map(call => {
            const values = Object.entries(call.arguments || {}).flatMap(([key, value]) => [
                make('dt', '', key.replaceAll('_', ' ')),
                make('dd', '', typeof value === 'object' ? JSON.stringify(value) : String(value))]);
            const box = make('input', 'form-check-input');
            Object.assign(box, { type: 'checkbox', checked: true, value: call.id, hidden: adds.length === 1 });
            const label = make('label', 'fw-semibold d-block mb-1', box, ` ${name(call)}`);
            return make('div', 'mb-3', label, make('dl', '', ...values));
        });
        const yes = make('button', 'btn btn-primary', 'Add');
        const no = make('button', 'btn btn-outline-secondary', 'Cancel');
        const card = make('div', 'card chat-confirm', make('div', 'card-body', ...items, make('div', 'd-flex gap-2', yes, no)));
        const decide = ids => {
            card.remove();
            showCalls(calls);
            send({ accept: ids });
        };
        yes.type = no.type = 'button';
        yes.addEventListener('click', () => decide([...card.querySelectorAll('input:checked')].map(box => box.value)));
        no.addEventListener('click', () => decide([]));
        bubble = null;
        show(card);
    };

    const showError = (text, canRetry = true) => {
        const alert = make('div', 'alert alert-danger mb-0 d-flex align-items-center gap-3', make('span', 'me-auto', text));
        if (canRetry) {
            const button = make('button', 'btn btn-sm btn-outline-danger', 'Try again');
            button.type = 'button';
            button.addEventListener('click', () => { alert.remove(); send({}); });
            alert.append(button);
        }
        show(alert);
    };

    // ---------- sending ----------

    let running = null;

    const handle = event => {
        if (event.type === 'chat') {
            form.action = event.answer_url;
            window.history.replaceState(null, '', event.url);
            document.getElementById('chat-title').textContent = event.title;
        }
        else if (event.type === 'text') showText(event.text);
        else if (event.type === 'calls') showCalls(event.calls);
        else if (event.type === 'results') showResults(event.results);
        else if (event.type === 'confirm') showConfirm(event.calls);
        else if (event.type === 'error') showError(event.text);
    };

    const readLines = async (response, use) => {
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let rest = '';
        for (;;) {
            const { done, value } = await reader.read();
            if (done) return;
            const lines = (rest + decoder.decode(value, { stream: true })).split('\n');
            rest = lines.pop();
            lines.forEach(line => use(JSON.parse(line)));
        }
    };

    const send = async ({ text = '', accept = [] }) => {
        const body = new FormData(form);
        body.set('text', text);
        accept.forEach(id => body.append('accept', id));
        const wait = make('div', 'chat-wait', make('span', 'spinner-border spinner-border-sm'), ' Thinking...');
        running = new AbortController();
        setBusy(true);
        bubble = null;
        show(wait);
        let isBroken = false;
        try {
            const response = await fetch(form.action, { method: 'POST', body, signal: running.signal });
            const isStream = (response.headers.get('Content-Type') || '').startsWith('application/x-ndjson');
            if (!response.ok || !isStream) {
                const problem = await response.json().catch(() => ({}));
                showError(problem.error || 'That didn\'t work. Load the page again, and log in if it asks.', false);
                return;
            }
            await readLines(response, event => {
                handle(event);
                if (event.type !== 'wait') log.append(wait);  // keep it last
            });
        } catch (error) {
            isBroken = true;
            showError(error.name === 'AbortError' ? 'Stopped.' : 'The connection was lost.');
        } finally {
            wait.remove();
            setBusy(false);
        }
        // A new chat gets its menu and its place in the list by loading it. Not while something waits for the user.
        const isNew = !document.getElementById('chat-rename');
        if (isNew && !isBroken && !log.querySelector('.chat-confirm, .alert')) window.location.reload();
    };

    const setBusy = isBusy => {
        form.querySelector('[type=submit]').disabled = isBusy;
        document.getElementById('chat-stop').hidden = !isBusy;
        if (!isBusy) form.elements.text.focus();
    };

    const say = text => {
        if (!text.trim() || running && !document.getElementById('chat-stop').hidden) return;
        start.hidden = true;
        // What waited for an answer is cancelled by saying something else
        log.querySelectorAll('.chat-confirm, .alert').forEach(element => element.remove());
        showUser(text.trim());
        window.scrollTo({ top: document.body.scrollHeight });
        form.elements.text.value = '';
        send({ text });
    };

    // ---------- start ----------

    history.messages.forEach(message => {
        bubble = null;
        if (message.role === 'user') showUser(message.text);
        else if (message.role === 'tool') showResults(message.results);
        else {
            if (message.text) log.append(make('div', 'chat-ai', render(message.text)));
            if (message !== history.messages.at(-1)) showCalls(message.calls);
        }
    });
    if (!form) return;
    if (history.waiting.some(call => call.is_add)) showConfirm(history.waiting);
    else if (history.waiting.length || history.messages.length && history.messages.at(-1).role !== 'assistant') {
        showError('This chat has no answer yet.');
    }
    window.scrollTo({ top: document.body.scrollHeight });

    const KEY = 'bambu-run-chat-service';
    const service = form.elements.service;
    const last = localStorage.getItem(KEY);
    if (!history.messages.length && [...service.options].some(option => option.value === last)) service.value = last;
    service.addEventListener('change', () => localStorage.setItem(KEY, service.value));

    form.addEventListener('submit', event => { event.preventDefault(); say(form.elements.text.value); });
    form.elements.text.addEventListener('keydown', event => {
        if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
        event.preventDefault();
        form.requestSubmit();
    });
    document.getElementById('chat-stop').addEventListener('click', () => running.abort());
    start.addEventListener('click', event => { if (event.target.matches('button')) say(event.target.textContent); });
})();
